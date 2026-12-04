"""Postiz publishing (open-source, self-hosted or cloud). Public API docs: https://docs.postiz.com/public-api"""
import mimetypes
import re
from datetime import datetime, timezone
from pathlib import Path

import requests

from . import config


class PostizError(Exception):
    pass


# Postiz provider identifier -> normalized platform name used in the UI
NORMALIZE = {"instagram-standalone": "instagram", "linkedin-page": "linkedin", "x": "twitter"}


def _h(json_=True):
    if not config.POSTIZ_API_KEY:
        raise PostizError("POSTIZ_API_KEY is not set")
    h = {"Authorization": config.POSTIZ_API_KEY}  # no "Bearer" prefix
    if json_:
        h["Content-Type"] = "application/json"
    return h


def _check(r, what):
    if r.status_code >= 400:
        raise PostizError(f"{what} failed ({r.status_code}): {r.text[:600]}")
    try:
        return r.json()
    except ValueError:
        return {}


def list_accounts():
    data = _check(requests.get(f"{config.POSTIZ_BASE_URL}/integrations", headers=_h(), timeout=30), "List integrations")
    out = []
    for a in data if isinstance(data, list) else data.get("integrations", []):
        if a.get("disabled"):
            continue
        ident = (a.get("identifier") or a.get("providerIdentifier") or "").lower()
        out.append({
            "id": a["id"],
            "provider": ident,
            "platform": NORMALIZE.get(ident, ident),
            "name": a.get("profile") or a.get("name") or a["id"],
            "active": True,
        })
    return out


def upload(path, name=None):
    path = Path(path)
    name = name or path.name
    ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    with open(path, "rb") as f:
        r = requests.post(f"{config.POSTIZ_BASE_URL}/upload", headers=_h(json_=False),
                          files={"file": (name, f, ctype)}, timeout=600)
    d = _check(r, "Upload")
    if not d.get("path"):
        raise PostizError(f"Upload returned no path: {str(d)[:300]}")
    return {"id": d.get("id"), "path": d["path"]}, ("video" if ctype.startswith("video") else "image")


def _strip_tags(s):
    return re.sub(r"\s+", " ", re.sub(r"(#\w+|https?://\S+)", "", s or "")).strip()


def _short(caption, limit=280):
    """X/Bluesky-sized version: first paragraph + first hashtags that fit."""
    tags = re.findall(r"#\w+", caption)
    body = _strip_tags(caption.split("\n\n")[0])
    out = body[: limit - 1] + "…" if len(body) > limit else body
    for t in tags[:3]:
        if len(out) + len(t) + 1 <= limit:
            out += " " + t
    return out


def _settings(acc, is_video, title, post_type="post"):
    ident = acc.get("provider") or acc["platform"]
    if ident in ("instagram", "instagram-standalone"):
        return {"__type": ident, "post_type": post_type if post_type in ("post", "story") else "post",
                "collaborators": []}
    if ident == "tiktok":
        s = {
            "__type": "tiktok",
            "privacy_level": config.TIKTOK_PRIVACY,
            "comment": True,
            "brand_content_toggle": False,
            "brand_organic_toggle": False,
            "video_made_with_ai": config.TIKTOK_AI_LABEL,
            "content_posting_method": config.TIKTOK_POSTING_METHOD,
            "duet": is_video,
            "stitch": is_video,
            "autoAddMusic": "no" if is_video else "yes",
        }
        return s
    if ident == "youtube":
        return {"__type": "youtube", "title": (title or "")[:100], "type": "public",
                "selfDeclaredMadeForKids": "no", "tags": []}
    return {"__type": ident}


def create_post(caption, media, accounts, fmt, title="", alt_texts=None, post_type="post"):
    """media: list of ({id,path}, type). Sends to Postiz for immediate publishing."""
    is_video = fmt == "video"
    images = [m for m, _ in media]
    posts, skipped = [], []
    for a in accounts:
        ident = a.get("provider") or a["platform"]
        if ident == "youtube" and not is_video:
            skipped.append(f"{a.get('name', ident)} (YouTube needs video)")
            continue
        if ident == "pinterest":
            skipped.append(f"{a.get('name', ident)} (Pinterest needs a board - not configured)")
            continue
        content = caption
        if ident in ("x", "bluesky"):
            content = _short(caption, 280 if ident == "x" else 300)
        media_for = images[:4] if ident in ("x", "bluesky") else images
        posts.append({
            "integration": {"id": a["id"]},
            "value": [{"content": content, "image": media_for}],
            "settings": _settings(a, is_video, title or _strip_tags(caption)[:90], post_type),
        })
    if not posts:
        raise PostizError("No compatible channels selected. " + "; ".join(skipped))

    body = {
        "type": "now",
        "date": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "shortLink": False,
        "tags": [],
        "posts": posts,
    }
    r = requests.post(f"{config.POSTIZ_BASE_URL}/posts", headers=_h(), json=body, timeout=120)
    data = _check(r, "Create post")
    ids = [x.get("postId") for x in data if isinstance(x, dict)] if isinstance(data, list) else []
    return {"http": r.status_code, "id": ",".join(i for i in ids if i) or None, "status": "queued",
            "skipped": skipped, "warnings": [], "raw": data, "publisher": "postiz"}
