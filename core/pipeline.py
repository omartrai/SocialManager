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
REQUIRED = {"image": ("hook", "caption"), "carousel": ("slides", "caption"), "video": ("scenes", "caption")}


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
    pr = profile["prompts_effective"]
    v["topic_line"] = fill(pr["topic_given"] if topic else pr["topic_new"], v)
    return v


def build_messages(profile, fmt, topic, count, prompts=None):
    pr = {**profile["prompts_effective"], **{k: x for k, x in (prompts or {}).items() if x and x.strip()}}
    prof = {**profile, "prompts_effective": pr}
    v = prompt_vars(prof, fmt, topic, count)
    system = fill(pr["system"], v)
    user = fill(pr[fmt], v) + f"\n\nReturn ONLY this JSON (keep the keys exactly):\n{config.SCHEMAS[fmt]}"
    return [{"role": "system", "content": system}, {"role": "user", "content": user}], pr, v


def _count(fmt, opts):
    n = int(opts.get("slides") or 7) if fmt == "carousel" else int(opts.get("scenes") or 5) if fmt == "video" else 1
    return max(1, min(n, 10)) if fmt == "image" else max(3, min(n, 10))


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
    msgs, pr, v = build_messages(prof, fmt, topic, n)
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
