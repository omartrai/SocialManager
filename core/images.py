import base64
import io
import random
import time
from urllib.parse import quote

import requests
from PIL import Image, ImageOps

from . import config


class ImageError(Exception):
    pass


def _aspect(w, h):
    from math import gcd

    g = gcd(w, h)
    return f"{w // g}:{h // g}"


def _pollinations(prompt, w, h, seed):
    url = (
        f"https://image.pollinations.ai/prompt/{quote(prompt[:1500])}"
        f"?width={w}&height={h}&seed={seed}&nologo=true&private=true&model={config.POLLINATIONS_MODEL}"
    )
    headers = {"Authorization": f"Bearer {config.POLLINATIONS_TOKEN}"} if config.POLLINATIONS_TOKEN else {}
    r = requests.get(url, headers=headers, timeout=180)
    if r.status_code != 200 or not r.headers.get("content-type", "").startswith("image"):
        raise ImageError(f"pollinations {r.status_code}: {r.text[:200]}")
    return Image.open(io.BytesIO(r.content))


def _fal_status(r):
    try:
        from . import notify

        notify.fal_response(r.status_code, r.text[:500])
    except Exception:  # noqa: BLE001
        pass


def _fal(prompt, w, h, seed):
    if not config.FAL_KEY:
        raise ImageError("FAL_KEY not set")
    r = requests.post(
        f"https://fal.run/{config.FAL_MODEL}",
        headers={"Authorization": f"Key {config.FAL_KEY}", "Content-Type": "application/json"},
        json={"prompt": prompt, "image_size": {"width": w, "height": h}, "num_images": 1, "seed": seed,
              "enable_safety_checker": True},
        timeout=180,
    )
    _fal_status(r)
    if r.status_code >= 400:
        raise ImageError(f"fal {r.status_code}: {r.text[:300]}")
    url = r.json()["images"][0]["url"]
    return Image.open(io.BytesIO(requests.get(url, timeout=120).content))


def _openrouter(prompt, w, h, seed):
    """OpenRouter unified Image API (POST /images); falls back to chat-completions for older models."""
    if not config.OPENROUTER_API_KEY:
        raise ImageError("OPENROUTER_API_KEY not set")
    ar = _aspect(w, h)
    ar = {"108:135": "4:5", "9:16": "9:16", "4:5": "4:5", "3:4": "3:4", "1:1": "1:1", "16:9": "16:9"}.get(ar, "4:5" if h > w else "1:1")
    hdr = {"Authorization": f"Bearer {config.OPENROUTER_API_KEY}", "Content-Type": "application/json"}
    r = requests.post("https://openrouter.ai/api/v1/images", headers=hdr, timeout=240,
                      json={"model": config.OPENROUTER_IMAGE_MODEL, "prompt": prompt, "aspect_ratio": ar})
    if r.status_code < 400:
        item = (r.json().get("data") or [{}])[0]
        if item.get("b64_json"):
            return Image.open(io.BytesIO(base64.b64decode(item["b64_json"])))
        if item.get("url"):
            return Image.open(io.BytesIO(requests.get(item["url"], timeout=120).content))
    first_err = f"{r.status_code}: {r.text[:200]}"
    r = requests.post("https://openrouter.ai/api/v1/chat/completions", headers=hdr, timeout=240, json={
        "model": config.OPENROUTER_IMAGE_MODEL,
        "messages": [{"role": "user", "content": f"Generate an image ({ar} vertical). {prompt}"}],
        "modalities": ["image", "text"], "image_config": {"aspect_ratio": ar}})
    if r.status_code >= 400:
        raise ImageError(f"openrouter images {first_err} | chat {r.status_code}: {r.text[:200]}")
    imgs = r.json()["choices"][0]["message"].get("images") or []
    if not imgs:
        raise ImageError("openrouter returned no image")
    url = imgs[0]["image_url"]["url"]
    if url.startswith("data:"):
        return Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1])))
    return Image.open(io.BytesIO(requests.get(url, timeout=120).content))


def _data_uri(img, max_side=1536):
    im = img.convert("RGB")
    im.thumbnail((max_side, max_side), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=93)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def edit_with_reference(prompt, refs, aspect="4:5"):
    """Stage real product images (PIL list) in a new scene with fal's image-edit model (Nano Banana 2 edit).
    Returns a PIL image. Raises ImageError."""
    if not config.FAL_KEY:
        raise ImageError("FAL_KEY not set")
    r = requests.post(
        f"https://fal.run/{config.FAL_EDIT_MODEL}",
        headers={"Authorization": f"Key {config.FAL_KEY}", "Content-Type": "application/json"},
        json={"prompt": prompt, "image_urls": [_data_uri(x) for x in refs], "aspect_ratio": aspect,
              "output_format": "png", "num_images": 1, "resolution": "1K"},
        timeout=300,
    )
    _fal_status(r)
    if r.status_code >= 400:
        raise ImageError(f"fal edit {r.status_code}: {r.text[:300]}")
    imgs = r.json().get("images") or []
    if not imgs:
        raise ImageError("fal edit returned no image")
    url = imgs[0]["url"]
    if url.startswith("data:"):
        return Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1]))).convert("RGB")
    return Image.open(io.BytesIO(requests.get(url, timeout=120).content)).convert("RGB")


def animate(img, prompt, out_path, duration="5"):
    """fal image-to-video (Kling by default) through the queue API. Writes an mp4, returns its path. Raises ImageError."""
    if not config.FAL_KEY:
        raise ImageError("FAL_KEY not set")
    h = {"Authorization": f"Key {config.FAL_KEY}", "Content-Type": "application/json"}
    body = {"prompt": prompt, "image_url": _data_uri(img, 1280), "duration": duration,
            "negative_prompt": "blur, distortion, warped text, morphing poster, low quality"}
    r = requests.post(f"https://queue.fal.run/{config.FAL_VIDEO_MODEL}", headers=h, json=body, timeout=60)
    if r.status_code == 422 and "start_image_url" in r.text:
        body["start_image_url"] = body.pop("image_url")
        r = requests.post(f"https://queue.fal.run/{config.FAL_VIDEO_MODEL}", headers=h, json=body, timeout=60)
    _fal_status(r)
    if r.status_code >= 400:
        raise ImageError(f"fal video submit {r.status_code}: {r.text[:300]}")
    job = r.json()
    status_url, result_url = job.get("status_url"), job.get("response_url")
    deadline = time.time() + 600
    while time.time() < deadline:
        st = requests.get(status_url, headers=h, timeout=30).json()
        if st.get("status") == "COMPLETED":
            break
        if st.get("status") in ("FAILED", "ERROR"):
            raise ImageError(f"fal video failed: {str(st)[:300]}")
        time.sleep(6)
    else:
        raise ImageError("fal video timed out")
    res = requests.get(result_url, headers=h, timeout=60).json()
    url = (res.get("video") or {}).get("url")
    if not url:
        raise ImageError(f"fal video returned no file: {str(res)[:200]}")
    with open(out_path, "wb") as f:
        f.write(requests.get(url, timeout=300).content)
    return out_path


PROVIDERS = {"pollinations": _pollinations, "fal": _fal, "openrouter": _openrouter}


def gradient(w, h, c1, c2):
    top = Image.new("RGB", (w, h), c1)
    bottom = Image.new("RGB", (w, h), c2)
    mask = Image.linear_gradient("L").resize((w, h))
    return Image.composite(bottom, top, mask)


def generate(prompt, w, h, brand, seed=None, refs=None):
    """Returns (PIL.Image RGB exactly w x h, warning|None). Never raises: falls back to a brand gradient.
    refs: optional product images used as style/brand inspiration (fal image-edit model)."""
    seed = seed or random.randint(1, 10_000_000)
    full = prompt  # style suffix is added by the caller from the profile's prompt template
    err = None
    if refs and config.FAL_KEY:
        ar = _aspect(w, h)
        ar = {"108:135": "4:5", "4:5": "4:5", "9:16": "9:16", "3:4": "3:4", "1:1": "1:1"}.get(ar, "4:5" if h > w else "1:1")
        inspired = (f"The reference images are {brand['name']} products (personalised map, star-map and race posters). "
                    "Use them only as inspiration for the visual identity: colour palette, minimal editorial typography, "
                    "fine map line-work, framing and overall premium feel. Do not copy them. Create this new image: "
                    f"{prompt}. Photorealistic unless the description says otherwise, no watermarks."
                    " No website, URL, '.com', shop name or signature anywhere in the image.")
        try:
            img = edit_with_reference(inspired, refs, ar)
            return ImageOps.fit(img.convert("RGB"), (w, h), Image.LANCZOS), None
        except Exception as e:  # noqa: BLE001
            err = f"fal inspired: {e}"
    provider = config.IMAGE_PROVIDER
    fn = PROVIDERS.get(provider)
    if fn:
        for attempt in range(2):
            try:
                img = fn(full, w, h, seed + attempt)
                return ImageOps.fit(img.convert("RGB"), (w, h), Image.LANCZOS), None
            except Exception as e:  # noqa: BLE001
                err = f"{provider}: {e}"
                time.sleep(3)
    c = brand["colors"]
    warn = f"Last error: {err[:200]}" if err else None
    bg = ImageOps.colorize(Image.new("L", (1, 1), 0), c["bg"], c["bg"]).getpixel((0, 0))
    ac = ImageOps.colorize(Image.new("L", (1, 1), 0), c["accent"], c["accent"]).getpixel((0, 0))
    mid = tuple(int(b * 0.65 + a * 0.35) for b, a in zip(bg, ac))
    return gradient(w, h, bg, mid), warn
