"""Generate content (editable prompts -> LLM -> images -> rendered media) and publish via Postiz."""
import json
import logging
import re
import shutil
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

from . import config, db, images, llm, postiz, render, video

log = logging.getLogger("studio")
executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="gen")
REQUIRED = {"image": ("hook", "caption"), "carousel": ("slides", "caption"), "video": ("scenes", "caption"),
            "poster": ("caption",), "product": ("caption",)}


# ---------------------------------------------------------------- prompt templating
def fill(template, vars_):
    """Replace {{var}} placeholders; unknown placeholders are left as-is so typos are visible."""
    return re.sub(r"\{\{\s*(\w+)\s*\}\}", lambda m: str(vars_.get(m.group(1), m.group(0))), template or "")


def prompt_vars(profile, fmt, topic, count):
    b = profile["brand"]
    now = datetime.now(ZoneInfo(config.TIMEZONE))
    v = {
        "name": b["name"], "handle": b.get("handle", ""), "niche": b.get("niche") or "infer from the description",
        "description": b.get("description") or "-", "audience": b.get("audience") or "-", "tone": b.get("tone", ""),
        "language": b.get("language", "English"), "pillars": ", ".join(b.get("pillars") or []), "cta": b.get("cta", ""),
        "topic": topic or "", "count": count, "format": fmt, "date": now.strftime("%Y-%m-%d"),
        "weekday": now.strftime("%A"), "image_style": b.get("image_style", ""), "avoid": b.get("avoid", ""),
        "recent_topics": json.dumps(db.recent_topics(profile["id"]), ensure_ascii=False),
    }
    from . import maprender, posters

    v["places"] = ", ".join(b.get("places") or [])
    v["products"] = "\n".join(f"{p['id']}: {p['name']} — {p['description']}" for p in db.list_products()) or "(empty)"
    routes = db.list_routes()
    v["routes"] = "; ".join(f"{r['name']} ({r['kind']})" for r in routes) or "(none yet - choose a city)"
    v["themes"] = ", ".join(maprender.THEMES)
    v["layouts"] = ", ".join(posters.LAYOUTS)
    v["scenes"] = ", ".join(posters.SCENES)
    pr = profile["prompts_effective"]
    v["topic_line"] = fill(pr["topic_given"] if topic else pr["topic_new"], v)
    return v


def build_messages(profile, fmt, topic, count, prompts=None, extra=""):
    pr = {**profile["prompts_effective"], **{k: x for k, x in (prompts or {}).items() if x and x.strip()}}
    prof = {**profile, "prompts_effective": pr}
    v = prompt_vars(prof, fmt, topic, count)
    system = fill(pr["system"], v)
    user = fill(pr[fmt], v) + (f"\n\n{extra}" if extra else "") + f"\n\nReturn ONLY this JSON (keep the keys exactly):\n{config.SCHEMAS[fmt]}"
    return [{"role": "system", "content": system}, {"role": "user", "content": user}], pr, v


def _count(fmt, opts):
    if fmt in ("image", "poster", "product"):
        return 1
    n = int(opts.get("slides") or 7) if fmt == "carousel" else int(opts.get("scenes") or 5)
    return max(3, min(n, 10))


def test_prompt(profile, fmt, topic="", prompts=None, opts=None):
    """Dry run: returns rendered prompts and the model's JSON, no images/media."""
    msgs, pr, v = build_messages(profile, fmt, topic, _count(fmt, opts or {}), prompts)
    out = llm.chat_json(msgs, required_keys=REQUIRED[fmt])
    for key in ("slides", "scenes"):
        for s in out.get(key) or []:
            if isinstance(s, dict) and s.get("image_prompt"):
                s["image_prompt_full"] = f"{s['image_prompt']}. {fill(pr['image_suffix'], v)}"
    if out.get("image_prompt"):
        out["image_prompt_full"] = f"{out['image_prompt']}. {fill(pr['image_suffix'], v)}"
    return {"messages": msgs, "output": out}


def _hashtags(b, tags):
    out, seen = [], set()
    for t in list(tags or []) + list(b.get("hashtags") or []):
        t = "#" + re.sub(r"[^\w]", "", str(t).lstrip("#"), flags=re.U)
        if len(t) > 1 and t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out[:12]


# ---------------------------------------------------------------- jobs
def create(profile_id, fmt, topic="", accounts=None, options=None, source="manual", auto_approve=False, scheduled_at=None):
    if fmt not in config.FORMATS:
        raise ValueError(f"format must be one of {config.FORMATS}")
    prof = db.get_profile(profile_id)
    if not prof:
        raise ValueError("Unknown profile")
    if accounts is None:
        accounts = prof["accounts"]
    options = dict(options or {})
    options["auto_approve"] = bool(auto_approve)
    pid = db.insert_post(profile_id=profile_id, format=fmt, topic=topic or "", status="generating", source=source,
                         accounts=accounts, options=options, scheduled_at=scheduled_at)
    executor.submit(_safe_generate, pid)
    return pid


def regenerate(pid):
    p = db.get_post(pid)
    if not p or p["status"] in ("generating", "publishing", "published"):
        raise ValueError("Post cannot be regenerated in its current state")
    db.update_post(pid, status="generating", error=None, warnings=[])
    executor.submit(_safe_generate, pid)


def _safe_generate(pid):
    try:
        _generate(pid)
    except Exception as e:  # noqa: BLE001
        log.error("generate %s failed: %s", pid, traceback.format_exc())
        db.update_post(pid, status="failed", error=f"Generation failed: {e}")


def _generate(pid):
    p = db.get_post(pid)
    prof = db.get_profile(p["profile_id"])
    if not prof:
        raise ValueError("Profile was deleted")
    b = prof["brand"]
    fmt, opts = p["format"], p["options"] or {}
    n = _count(fmt, opts)
    topic = (opts.get("topic_hint") or p["topic"] or "").strip()
    extra = _poster_constraints(opts) if fmt == "poster" else _product_constraints(opts) if fmt == "product" else ""
    msgs, pr, v = build_messages(prof, fmt, topic, n, extra=extra)
    content = llm.chat_json(msgs, required_keys=REQUIRED[fmt])
    suffix = fill(pr["image_suffix"], v)

    out_dir = config.MEDIA_DIR / f"post_{pid}"
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    warnings, media, alts = [], [], []
    fails = {"n": 0, "last": ""}

    def img(prompt, w, h):
        im, warn = images.generate(f"{prompt or content.get('topic', b['name'])}. {suffix}", w, h, b)
        if warn:
            fails["n"] += 1
            fails["last"] = warn
        return im

    if fmt == "image":
        photo = img(content.get("image_prompt"), render.POST_W, render.POST_H)
        render.cover_slide(photo, content["hook"], content.get("subtext"), b).save(out_dir / "01.jpg", quality=93)
        media, alts = ["01.jpg"], [content["hook"]]

    elif fmt == "carousel":
        slides = [s for s in content["slides"] if isinstance(s, dict)][:10]
        if len(slides) < 2:
            raise ValueError("Model returned too few slides")
        style = opts.get("carousel_style", "mixed")  # mixed | photo | text
        total = len(slides)
        for i, s in enumerate(slides, start=1):
            if i == 1:
                photo = img(s.get("image_prompt"), render.POST_W, render.POST_H) if style != "text" else \
                    images.gradient(render.POST_W, render.POST_H, render.rgb(b["colors"]["bg"]), (0, 0, 0))
                im = render.cover_slide(photo, s.get("title", ""), s.get("body", ""), b, total)
            elif i == total:
                im = render.cta_slide(s.get("title", b.get("cta", "")), s.get("body", ""), b, i, total)
            else:
                photo = img(s.get("image_prompt"), render.POST_W, render.POST_H) if style == "photo" else None
                im = render.text_slide(s.get("title", ""), s.get("body", ""), b, i, total, photo)
            im.save(out_dir / f"{i:02d}.jpg", quality=93)
            media.append(f"{i:02d}.jpg")
            alts.append(f"{s.get('title', '')}. {s.get('body', '')}")
        content["slides"] = slides

    elif fmt == "poster":
        media, alts, pw = _make_poster_media(prof, content, opts, out_dir)
        warnings += pw

    elif fmt == "product":
        media, alts, pw = _make_product_media(prof, content, opts, out_dir)
        warnings += pw

    else:
        scenes = [s for s in content["scenes"] if isinstance(s, dict)][:10]
        if not scenes:
            raise ValueError("Model returned no scenes")
        for s in scenes:
            s["image"] = img(s.get("image_prompt"), render.VID_W, render.VID_H)
        music = video.pick_music(config.MUSIC_DIR) if b.get("music") else None
        _, vw = video.build(scenes, b, out_dir / "video.mp4", voiceover=opts.get("voiceover", True),
                            music_path=music, title=content.get("title"))
        warnings += vw
        cover = scenes[0]["image"].convert("RGBA")
        cover.alpha_composite(render.video_overlay(scenes[0].get("text", ""), b, True, content.get("title")))
        cover.convert("RGB").save(out_dir / "cover.jpg", quality=90)
        for s in scenes:
            s.pop("image", None)
        content["scenes"] = scenes
        media = ["video.mp4"]

    if fails["n"]:
        warnings.insert(0, f"{fails['n']} image(s) fell back to a brand gradient. {fails['last'][:220]}")
    tags = _hashtags(b, content.get("hashtags"))
    caption = (content.get("caption") or "").strip()
    if tags:
        caption = f"{caption}\n\n{' '.join(tags)}"
    content["alts"] = alts

    status, sched = "draft", p.get("scheduled_at")
    if opts.get("auto_approve") and p["accounts"]:
        status, sched = "scheduled", sched or db.utcnow()
    db.update_post(pid, status=status, content=content, caption=caption, media=media,
                   topic=(content.get("topic") or topic or "")[:120], warnings=warnings, scheduled_at=sched, error=None)
    log.info("post %s generated (%s)", pid, status)


# ---------------------------------------------------------------- product library posts
FRAMES = {"oak": "light oak wood", "black": "thin matte black", "white": "white wood", "walnut": "dark walnut wood"}


def _product_constraints(opts):
    if opts.get("product_id"):
        p = db.get_product(int(opts["product_id"]))
        if p:
            return f"Constraints: product_id must be {p['id']} ({p['name']})."
    least = sorted(db.list_products(), key=lambda p: p["uses"])[:3]
    return ("Prefer one of the least-posted products: " + ", ".join(f"{p['id']} ({p['name']})" for p in least)) if least else ""


def _scene_prompt(scene, frame):
    return (f"Photorealistic lifestyle interior photograph. Show the poster from the reference image framed in a "
            f"{FRAMES.get(frame, FRAMES['oak'])} frame with a thin white mat: {scene}. "
            "Keep the poster artwork EXACTLY as in the reference: same layout, map, colours, shapes and every word "
            "of text, undistorted, sharp and fully visible, the frame seen straight-on or at a slight angle. "
            "Natural daylight, soft shadows, realistic scale, editorial home-decor photography, no extra text or logos.")


def _make_product_media(prof, content, opts, out_dir):
    import random as _r

    from PIL import Image

    from . import posters

    b = prof["brand"]
    warnings = []
    prods = db.list_products()
    if not prods:
        raise ValueError("The product library is empty. Add your poster images in Setup → Products.")
    pid = int(opts.get("product_id") or 0) or int(content.get("product_id") or 0)
    prod = db.get_product(pid) or min(prods, key=lambda p: (p["uses"], _r.random()))
    img = Image.open(config.PRODUCTS_DIR / prod["file"]).convert("RGB")
    db.use_product(prod["id"])
    content["product_id"], content["product"] = prod["id"], prod["name"]
    content["topic"] = content.get("topic") or prod["name"]
    frame = content.get("frame") if content.get("frame") in FRAMES else _r.choice(list(FRAMES))
    scenes = [s for s in (content.get("scenes") or []) if isinstance(s, str) and s.strip()]
    scenes = (scenes + ["a bright Moroccan riad living room with tadelakt walls and zellige floor, leaning on a sideboard",
                        "a calm modern bedroom, hanging above the bed, morning light"])[:2]
    output = opts.get("output") or "carousel"
    mode = opts.get("mode") or ("ai_scene" if config.FAL_KEY else "exact")
    size = (1080, 1920) if output == "reel" else (1080, 1350)
    aspect = "9:16" if output == "reel" else "4:5"

    shots = []
    for i, sc in enumerate(scenes[: (1 if output == "single" else 2)]):
        shot = None
        if mode == "ai_scene":
            try:
                shot = images.edit_with_reference(_scene_prompt(sc, frame), [img], aspect)
                from PIL import ImageOps

                shot = ImageOps.fit(shot, size, Image.LANCZOS)
            except Exception as e:  # noqa: BLE001
                warnings.append(f"AI scene failed, used an exact mockup instead ({str(e)[:160]})")
                mode = "exact"
        if shot is None:
            room = None
            if config.IMAGE_PROVIDER != "none":
                room, warn = images.generate(posters.ai_room_prompt(), size[0], size[1], b)
                if warn:
                    room = None
            shot = posters.mockup(img, _r.choice(["sunlit", "tiles", "gallery", "concrete"]), size=size,
                                  poster_h_frac=0.5 if output == "reel" else 0.6, background=room)
        shots.append(shot)
    content["mode"] = mode

    if output == "reel":
        sc = [{"image": shots[0]}, {"image": posters.flat(img, size=size)}]
        if len(shots) > 1:
            sc.append({"image": shots[1]})
        texts = [t for t in (content.get("reel_texts") or []) if isinstance(t, str)] + ["", "", ""]
        for s_, t in zip(sc, texts):
            s_["text"], s_["narration"], s_["text_y"], s_["no_handle"] = t, t, 300, True
        music = video.pick_music(config.MUSIC_DIR) if b.get("music") else None
        _, vw = video.build(sc, b, out_dir / "video.mp4", voiceover=bool(opts.get("voiceover")), music_path=music)
        shots[0].save(out_dir / "cover.jpg", quality=90)
        return ["video.mp4"], [], warnings + vw

    media, alts = [], []
    for i, shot in enumerate(shots, start=1):
        shot.save(out_dir / f"{i:02d}.jpg", quality=93)
        media.append(f"{i:02d}.jpg")
        alts.append(f"{prod['name']} by {b['name']}, framed in a home")
    if output == "carousel":
        n = len(media)
        posters.flat(img).save(out_dir / f"{n + 1:02d}.jpg", quality=93)
        render.cta_slide(content.get("cta_title") or "Crée le tien", b.get("cta", ""), b, n + 2, n + 2) \
            .save(out_dir / f"{n + 2:02d}.jpg", quality=93)
        media += [f"{n + 1:02d}.jpg", f"{n + 2:02d}.jpg"]
        alts += [prod["name"], b.get("cta", "")]
    return media, alts, warnings


# ---------------------------------------------------------------- map posters
def _poster_constraints(opts):
    rules = []
    if opts.get("subject") == "city" or opts.get("place"):
        rules.append("subject_type must be city" + (f" and place must be {opts['place']}" if opts.get("place") else ""))
    if opts.get("subject") == "route" or opts.get("route_id"):
        r = db.get_route(int(opts["route_id"])) if opts.get("route_id") else None
        rules.append("subject_type must be route" + (f" and route must be {r['name']}" if r else ""))
    for k in ("theme", "layout", "scene"):
        if opts.get(k) and opts[k] != "auto":
            rules.append(f"{k} must be {opts[k]}")
    return ("Constraints: " + "; ".join(rules) + ".") if rules else ""


def _pick_route(content, opts):
    routes = db.list_routes()
    if opts.get("route_id"):
        return db.get_route(int(opts["route_id"]))
    want = (content.get("route") or "").strip().lower()
    for r in routes:
        if want and (r["name"].lower() == want or want in r["name"].lower() or r["name"].lower() in want):
            return db.get_route(r["id"])
    return db.get_route(routes[0]["id"]) if routes else None


def _make_poster_media(prof, content, opts, out_dir):
    import random as _r

    from . import maprender, osm, posters

    b = prof["brand"]
    warnings = []
    kind = (opts.get("subject") if opts.get("subject") in ("city", "route") else None) or \
        ("route" if str(content.get("subject_type", "")).lower().startswith("route") else "city")
    route = _pick_route(content, opts) if kind == "route" else None
    if kind == "route" and not route:
        warnings.append("No route in the library yet, so this is a city poster. Add marathons/trails in Setup.")
        kind = "city"
    if kind == "route":
        lat = sum(p[0] for p in route["points"]) / len(route["points"])
        lon = sum(p[1] for p in route["points"]) / len(route["points"])
        subject = {"kind": "route", "lat": lat, "lon": lon, "country": "Morocco",
                   "title": route["name"],
                   "tagline": content.get("tagline"), "signature": b["name"],
                   "route": {"name": route["name"], "points": route["points"], "distance_km": route["distance_km"],
                             "gain_m": route["gain_m"], "time": route.get("time") or "", "date": route.get("date") or ""}}
        content["topic"] = content.get("topic") or route["name"]
    else:
        place = osm.find_place(opts.get("place") or content.get("place") or _r.choice(b.get("places") or ["Casablanca"]))
        subject = {"kind": "city", **place, "title": place["name"], "signature": b["name"]}
        content["topic"] = content.get("topic") or f"{place['name']} map"

    th = opts.get("theme") if opts.get("theme") not in (None, "", "auto") else content.get("theme")
    if th not in maprender.THEMES:
        th = _r.choice(["carrara", "sage", "ocean", "navy_ink", "sandstone", "terracotta", "midnight_blue", "noir"] if kind == "city"
                       else ["race_white", "race_grey", "topo_cream", "race_stone"])
    lay = opts.get("layout") if opts.get("layout") not in (None, "", "auto") else content.get("layout")
    allowed = posters.ROUTE_LAYOUTS if kind == "route" else posters.CITY_LAYOUTS
    if lay not in allowed:
        lay = _r.choice(allowed)
    scene = opts.get("scene") if opts.get("scene") not in (None, "", "auto") else content.get("scene")
    if scene not in posters.SCENES:
        scene = _r.choice(list(posters.SCENES))

    src = posters.MapSource(subject)
    poster, lay = posters.make_poster(src, subject, th, lay, family=b.get("font") or "montserrat")
    poster.save(out_dir / "poster.png", optimize=True)
    content.update(theme=th, layout=lay, scene=scene, subject_type=kind)
    output = opts.get("output") or "carousel"
    title = subject["title"]
    room = None
    if scene == "ai_room" and config.IMAGE_PROVIDER != "none":
        size = (1080, 1920) if output == "reel" else (1080, 1350)
        room, warn = images.generate(posters.ai_room_prompt(), size[0], size[1], b)
        if warn:
            warnings.append("AI room photo failed, used a drawn room instead. " + warn[:200])
            room = None
    alts = []

    if output == "reel":
        sc = [
            {"image": posters.mockup(poster, scene, size=(1080, 1920), poster_h_frac=0.5, background=room)},
            {"image": posters.flat(poster, size=(1080, 1920))},
            {"image": posters.detail(poster, size=(1080, 1920), zoom=0.36)},
        ]
        texts = [t for t in (content.get("reel_texts") or []) if isinstance(t, str)] + ["", "", ""]
        for s_, t in zip(sc, texts):
            s_["text"], s_["narration"], s_["text_y"], s_["no_handle"] = t, t, 300, True
        music = video.pick_music(config.MUSIC_DIR) if b.get("music") else None
        _, vw = video.build(sc, b, out_dir / "video.mp4", voiceover=bool(opts.get("voiceover")), music_path=music, title=None)
        warnings += vw
        sc[0]["image"].save(out_dir / "cover.jpg", quality=90)
        return ["video.mp4"], [], warnings

    mock = posters.mockup(poster, scene, background=room)
    mock.save(out_dir / "01.jpg", quality=93)
    media, alts = ["01.jpg"], [f"{title} map poster by {b['name']}, framed on a wall"]
    if output == "carousel":
        posters.flat(poster).save(out_dir / "02.jpg", quality=93)
        posters.detail(poster).save(out_dir / "03.jpg", quality=93)
        render.cta_slide(content.get("cta_title") or "Your place. Your poster.", b.get("cta", ""), b, 4, 4) \
            .save(out_dir / "04.jpg", quality=93)
        media += ["02.jpg", "03.jpg", "04.jpg"]
        alts += [f"{title} poster", f"{title} map detail", b.get("cta", "")]
    return media, alts, warnings


# ---------------------------------------------------------------- publishing
def publish(pid):
    if not db.claim_post(pid, "scheduled", "publishing"):
        return
    p = db.get_post(pid)
    try:
        if not p["accounts"]:
            raise ValueError("No accounts selected")
        d = config.MEDIA_DIR / f"post_{pid}"
        uploaded = [postiz.upload(d / m, f"studio_{pid}_{m}") for m in p["media"]]
        c = p["content"] or {}
        title = c.get("title") or c.get("hook") or ((c.get("slides") or [{}])[0].get("title")) or p["topic"]
        res = postiz.create_post(p["caption"], uploaded, p["accounts"], p["format"], title=title)
        warnings = (p["warnings"] or []) + [f"Skipped: {s}" for s in res["skipped"]]
        db.update_post(pid, status="published", published_at=db.utcnow(), result=res, external_id=res["id"],
                       warnings=warnings, error=None)
    except Exception as e:  # noqa: BLE001
        log.error("publish %s failed: %s", pid, traceback.format_exc())
        db.update_post(pid, status="failed", error=f"Publish failed: {e}")
