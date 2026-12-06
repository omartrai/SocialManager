"""Generate content (editable prompts -> LLM -> images -> rendered media) and publish via Postiz."""
import json
import logging
import re
import shutil
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

from . import config, db, images, llm, postiz, quality, render, video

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

    from . import events as _events

    v["places"] = ", ".join(b.get("places") or [])
    v["peaks"] = ", ".join(pk["name"] for pk in parse_peaks(b)) or "(none)"
    v["trails"] = "; ".join(b.get("trails") or []) or "(none)"
    v["events"] = _events.describe(b)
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


def _make_story(ref, prof, content, opts, out_dir):
    """4-shot story reel around one poster image (product file or rendered map poster)."""
    from . import posters, stories, psd_mockups

    b = prof["brand"]
    key = opts.get("_scenario") or fresh("scenario", [k for k in stories.SCENARIOS if k != "summit"])
    sc = stories.SCENARIOS[key]
    motion = opts.get("motion") or "first"  # none | first | all
    texts = [t for t in (content.get("story_texts") or []) if isinstance(t, str)] + [""] * 4
    warnings, scenes, prev = [], [], None
    custom_mockups = db.list_mockups()
    selected_mockup_id = int(opts.get("mockup_id") or 0)
    selected_mockup = next((m for m in custom_mockups if m["id"] == selected_mockup_id), None)
    import random as _r
    from PIL import Image, ImageOps
    for i, (shot, move) in enumerate(sc["shots"]):
        img = None
        if custom_mockups:
            mock = selected_mockup or min(custom_mockups, key=lambda m: (m["uses"], _r.random()))
            if mock.get("kind") == "psd" or str(mock["file"]).lower().endswith(".psd"):
                rendered = out_dir / f"story_mockup_{i}.png"
                psd_mockups.render_psd_mockup(config.MOCKUPS_DIR / mock["file"], ref, rendered)
                with Image.open(rendered) as result:
                    img = ImageOps.fit(result.convert("RGB"), (1080, 1920), Image.Resampling.LANCZOS)
            else:
                with Image.open(config.MOCKUPS_DIR / mock["file"]) as bg:
                    img = posters.mockup(ref, "gallery", size=(1080, 1920), poster_h_frac=0.5, background=bg.copy())
            db.use_mockup(mock["id"])
        else:
            try:
                refs = [ref] + ([prev] if prev is not None else [])
                img = images.edit_with_reference(stories.shot_prompt(shot, b["name"]), refs, "9:16")
                img = ImageOps.fit(img, (1080, 1920), Image.LANCZOS)
                prev = img
            except Exception as e:  # noqa: BLE001
                if not warnings:
                    warnings.append(f"AI story shot failed, used a mockup instead ({str(e)[:150]})")
                img = posters.mockup(ref, ["sunlit", "tiles", "gallery", "concrete"][i % 4], size=(1080, 1920),
                                     poster_h_frac=0.5)
        scene = {"image": img, "text": texts[i], "narration": texts[i], "no_handle": True}
        if not custom_mockups and (motion == "all" or (motion == "first" and i == 0)):
            try:
                scene["clip"] = images.animate(img, f"{move}. Keep the framed poster's artwork unchanged.",
                                               out_dir / f"clip{i}.mp4")
            except Exception as e:  # noqa: BLE001
                warnings.append(f"Motion clip {i + 1} failed, used a slow zoom instead ({str(e)[:120]})")
        scenes.append(scene)
    title = (content.get("hook_scores") or [{}])[0].get("on_screen") if content.get("hook_scores") else None
    music = video.pick_music(config.MUSIC_DIR) if b.get("music") else None
    _, vw = video.build(scenes, b, out_dir / "video.mp4", voiceover=bool(opts.get("voiceover")), music_path=music,
                        title=title)
    scenes[0]["image"].save(out_dir / "cover.jpg", quality=90)
    for f in out_dir.glob("clip*.mp4"):
        f.unlink(missing_ok=True)
    content.update(scenario=key, scenario_label=sc["label"])
    content["topic"] = f"{sc['label']} · {content.get('topic') or ''}".strip(" ·")
    if not music and not opts.get("voiceover"):
        warnings.append("No music in the library, so this reel is silent. Add tracks in Setup → Music library.")
    return ["video.mp4"], [], warnings + vw


def _inspiration_refs(b, k=2):
    """2 product designs (rotated) that every AI image of this brand takes its look from."""
    if not b.get("inspire_from_products", True) or not config.FAL_KEY:
        return None
    from PIL import Image

    prods = db.list_products()
    if not prods:
        return None
    ids = []
    for _ in range(min(k, len(prods))):
        pid = fresh("inspiration", [p["id"] for p in prods if p["id"] not in ids], avoid=max(1, len(prods) // 2))
        if pid:
            ids.append(pid)
    out = []
    for pid in ids:
        p = db.get_product(pid)
        try:
            out.append(Image.open(config.PRODUCTS_DIR / p["file"]).convert("RGB"))
        except Exception:  # noqa: BLE001
            pass
    return out or None


def _rewrite_caption(body, problems, b):
    out = llm.chat([
        {"role": "system", "content": "You edit Instagram captions. Reply with the caption text only."},
        {"role": "user", "content": f"Rewrite this caption in {b.get('language', 'English')} for {b['name']}, refer to the shop only by its exact full name Noria Prints, never Noria alone, keeping its "
                                    f"meaning, facts and call to action ({b.get('cta', '')}).\nFix these problems:\n{problems}"
                                    f"\n\n{quality.CAPTION_RULES}\nDo NOT add hashtags.\n\nCaption:\n{body}"},
    ], temperature=0.5, max_tokens=900)
    return out.strip().strip('"').strip()



def _ground_caption(caption, fmt, content, brand):
    """Rewrite caption against resolved visual facts so copy cannot invent details absent from the artwork."""
    if not caption:
        return caption
    facts = {"format": fmt, "topic": content.get("topic")}
    if fmt == "product":
        product = db.get_product(int(content.get("product_id") or 0)) or {}
        facts.update({
            "selected_product_name": product.get("name") or content.get("product"),
            "selected_product_description": product.get("description") or "",
            "visual_scenes": content.get("visual_scenes") or [],
            "artwork_rule": "The uploaded artwork is shown unchanged. It was not personalised or redesigned.",
            "forbidden_claims": "Do not invent or claim cities, couple names, dates, races, routes, star maps, colours or text not explicitly in the product name/description.",
        })
    elif fmt == "poster":
        facts.update({k: content.get(k) for k in ("subject_type", "place", "peak", "route", "title", "theme", "layout") if content.get(k)})
        facts["visual_rule"] = "The poster is a generated map/topographic/race design for the resolved subject above. Do not introduce a different place or event."
    elif fmt == "image":
        facts.update({"headline": content.get("hook"), "supporting_text": content.get("subtext"),
                      "intended_image_description": content.get("image_prompt")})
    elif fmt == "carousel":
        facts["slides"] = [{"title": s.get("title"), "body": s.get("body"), "image_description": s.get("image_prompt")}
                           for s in (content.get("slides") or []) if isinstance(s, dict)]
    elif fmt == "video":
        facts["scenes"] = [{"on_screen": s.get("text"), "narration": s.get("narration"),
                            "intended_image_description": s.get("image_prompt")}
                           for s in (content.get("scenes") or []) if isinstance(s, dict)]
    prompt = (
        f"Rewrite this {fmt} social caption for {brand.get('name', 'the brand')} in {brand.get('language', 'English')}. "
        "Make every factual statement directly supported by the visual facts below. The caption must match what the viewer sees. "
        "Do not invent or infer cities, people, dates, events, map features, product features, statistics or props. "
        "If a detail is uncertain, omit it. Keep a natural specific hook, 2-4 short paragraphs, and exactly one clear CTA. "
        "Preserve the brand's tone. Return caption text only, no hashtags.\n\n"
        f"Confirmed visual facts (JSON):\n{json.dumps(facts, ensure_ascii=False)}\n\n"
        f"Existing caption:\n{caption}\n\n"
        f"Required CTA (use once, naturally): {brand.get('cta', '')}"
    )
    try:
        return llm.chat([
            {"role": "system", "content": "You are a careful social-media copy editor. Never add facts not present in the supplied context. Output caption text only."},
            {"role": "user", "content": prompt},
        ], temperature=0.2, max_tokens=700).strip().strip('"').strip() or caption
    except Exception as exc:  # noqa: BLE001
        log.warning("caption visual-alignment pass skipped: %s", exc)
        return caption



def _standard_catalog_caption(fmt, content, brand):
    """Stable category-led captions for city maps, star maps and race-route posters."""
    french = (brand.get("language") or "fr").lower().startswith("fr")
    if fmt == "poster":
        kind = str(content.get("subject_type") or "").lower()
        if kind == "route":
            subject = content.get("route") or content.get("title") or ""
            return (f"Chaque kilomètre raconte une histoire{f' : {subject}' if subject else ''}.\n\nUne affiche inspirée des parcours qui comptent, pour garder un défi, une course ou un souvenir près de soi.\n\nCréez votre affiche sur noriaprints.com." if french else f"Every kilometre tells a story{f': {subject}' if subject else ''}.\n\nA route-inspired print to keep a challenge, race or special memory close.\n\nCreate your poster at noriaprints.com.")
        if kind == "peak":
            subject = content.get("peak") or content.get("title") or ""
            return (f"La beauté des reliefs, à afficher chez soi{f' : {subject}' if subject else ''}.\n\nUne affiche topographique pour les amoureux de montagne, de nature et de grands espaces.\n\nCréez votre affiche sur noriaprints.com." if french else f"Bring the beauty of the mountains to your wall{f': {subject}' if subject else ''}.\n\nA topographic print for lovers of nature, mountains and open spaces.\n\nCreate your poster at noriaprints.com.")
        place = content.get("place") or content.get("title") or ""
        return (f"Une ville, mille souvenirs{f' : {place}' if place else ''}.\n\nUne affiche carte pour célébrer un lieu qui compte et apporter une touche personnelle à votre décoration.\n\nCréez votre affiche sur noriaprints.com." if french else f"One city, a thousand memories{f': {place}' if place else ''}.\n\nA map print celebrating a place that means something to you, made for your walls.\n\nCreate your poster at noriaprints.com.")
    if fmt == "product":
        product = db.get_product(int(content.get("product_id") or 0)) or {}
        identity = " ".join(str(product.get(k) or "") for k in ("name", "description")).lower()
        night_sky = any(x in identity for x in ("night sky", "star map", "ciel étoilé", "carte du ciel", "carte étoilée", "constellation"))
        if night_sky:
            return ("Un instant précieux, écrit dans les étoiles.\n\nUne affiche du ciel étoilé pour célébrer une date, une rencontre ou un souvenir qui vous est cher.\n\nDécouvrez les affiches Noria Prints sur noriaprints.com." if french else "A special moment, written in the stars.\n\nA star-map print to celebrate a meaningful date, a meeting or a memory.\n\nDiscover Noria Prints at noriaprints.com.")
        return ("Une affiche qui donne du caractère à votre intérieur.\n\nDécouvrez nos créations murales et trouvez le design qui raconte quelque chose pour vous.\n\nDécouvrez la collection sur noriaprints.com." if french else "A print that brings character to your space.\n\nExplore our wall art and find a design that means something to you.\n\nDiscover the collection at noriaprints.com.")
    return None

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
    extra = _poster_constraints(opts, b) if fmt == "poster" else _product_constraints(opts, b) if fmt == "product" else ""
    wants_reel = fmt == "video" or opts.get("output") in ("reel", "story")
    if wants_reel:
        extra = (extra + "\n\n" if extra else "") + quality.hook_instruction()
    if opts.get("output") == "story" and fmt in ("product", "poster"):
        from . import stories

        if opts.get("scenario") in stories.SCENARIOS:
            key = opts["scenario"]
        elif opts.get("subject") == "peak":
            key = fresh("scenario_peak", ["summit", "summit", "home", "gift"], avoid=1)
        else:
            key = fresh("scenario", [k for k in stories.SCENARIOS if k != "summit"])
        opts["_scenario"] = key
        extra += "\n\n" + stories.story_instruction(key)
    msgs, pr, v = build_messages(prof, fmt, topic, n, extra=extra)
    content = llm.chat_json(msgs, required_keys=REQUIRED[fmt])
    if wants_reel:
        best, scored = quality.best_hook(content.get("hooks"), b.get("language"))
        content["hook_scores"] = scored
        if best:
            if fmt == "video":
                content["title"] = best["on_screen"]
                if content.get("scenes") and isinstance(content["scenes"][0], dict):
                    content["scenes"][0]["narration"] = best["spoken"]
            else:
                rt = [t for t in (content.get("reel_texts") or []) if isinstance(t, str)]
                content["reel_texts"] = [best["on_screen"]] + rt[1:]
    suffix = fill(pr["image_suffix"], v)

    out_dir = config.MEDIA_DIR / f"post_{pid}"
    shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True)
    warnings, media, alts = [], [], []
    fails = {"n": 0, "last": ""}

    refs = _inspiration_refs(b) if fmt in ("image", "carousel", "video") else None

    def img(prompt, w, h):
        im, warn = images.generate(f"{prompt or content.get('topic', b['name'])}. {suffix}", w, h, b, refs=refs)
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
                cta_title = "Créez votre affiche" if str(b.get("language", "fr")).lower().startswith("fr") else "Create your poster"
                im = render.cta_slide(cta_title, b.get("cta", "Découvrez la collection sur noriaprints.com"), b, i, total)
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
    grounded_caption = _ground_caption((content.get("caption") or "").strip(), fmt, content, b)
    standard_caption = _standard_catalog_caption(fmt, content, b)
    if standard_caption:
        grounded_caption = standard_caption
    caption, check = quality.finalize_caption(
        grounded_caption, content.get("hashtags"), b,
        rewrite=lambda body, problems: _rewrite_caption(body, problems, b))
    content["caption_check"] = check
    if check["verdict"] == "FIX":
        warnings.append("Caption check still fails after a rewrite: " +
                        "; ".join(c["detail"] for c in check["checks"] if c["status"] == "FAIL"))
    content["alts"] = alts

    status, sched = "draft", p.get("scheduled_at")
    if opts.get("auto_approve") and p["accounts"]:
        status, sched = "scheduled", sched or db.utcnow()
    db.update_post(pid, status=status, content=content, caption=caption, media=media,
                   topic=(content.get("topic") or topic or "")[:120], warnings=warnings, scheduled_at=sched, error=None)
    log.info("post %s generated (%s)", pid, status)


# ---------------------------------------------------------------- variety
import threading

_pick_lock = threading.Lock()


def fresh(key, options, avoid=None, remember=True):
    """Random choice that skips the most recent picks for this key (no repeats across posts)."""
    with _pick_lock:
        return _fresh(key, options, avoid, remember)


def _fresh(key, options, avoid, remember):
    import random as _r

    options = [o for o in options if o]
    if not options:
        return None
    avoid = avoid if avoid is not None else max(1, min(len(options) - 1, 8))
    recent = db.recent_picks(key)[-avoid:]
    pool = [o for o in options if o not in recent] or options
    pick = _r.choice(pool)
    if remember:
        db.push_pick(key, pick)
    return pick


PALETTES = [
    "deep navy and warm gold", "terracotta and cream", "sage green and off-white", "black and white",
    "ocean blue and sand", "charcoal and bright orange", "blush pink and burgundy", "emerald and ivory",
    "Majorelle blue and white", "ochre and dark brown", "slate grey and coral", "midnight blue and silver",
]
ROOMS = [
    "in a Moroccan riad living room with tadelakt walls, zellige floor and a brass lantern, leaning on a cedar sideboard",
    "hanging above the bed in a calm bedroom with linen bedding and morning light",
    "in a bright modern Casablanca apartment with a velvet sofa and a large window",
    "on the wall of a minimalist home office with a wooden desk, a laptop and a plant",
    "leaning on a console in an entrance hallway with a woven basket and keys",
    "being unwrapped as a gift on a dining table with kraft paper and a ribbon",
    "in a runner's room next to a finisher medal hanging from a shelf and running shoes on the floor",
    "on the wall of a cosy café corner with a mint tea glass on the table",
    "above a sofa in a Scandinavian living room with sunlight and leaf shadows",
    "on an easel in a bright design studio with rolled paper and pencils",
    "on a gallery wall next to two smaller frames in a modern loft",
    "in a terracotta-toned Marrakech-style salon with poufs and a Berber rug",
]
FRAMES_LIST = ["oak", "black", "white", "walnut"]


# ---------------------------------------------------------------- product library posts
FRAMES = {"oak": "light oak wood", "black": "thin matte black", "white": "white wood", "walnut": "dark walnut wood"}


def _events_angle(ev):
    from . import events as _events

    return _events.angle(ev).rstrip(".")


def _race_focus(brand, opts):
    """When a race or occasion is near, every other auto post is about it (manual choices win)."""
    from . import events as _events

    ev = _events.active(brand or {})
    if not ev or opts.get("product_id") or opts.get("place") or opts.get("route_id"):
        return None
    if fresh("race_focus", ["race", "other"], avoid=1) == "race":
        opts["_event"] = ev["name"]
        return ev
    return None


DEFAULT_ROTATION = ["city", "sky", "couple", "race"]


def next_kind(brand, prods, allowed=()):
    """Product types take turns: city map -> star map -> couple -> race -> city map ...
    (order editable in Brand > 'Product rotation'). During an occasion only its types are used."""
    have = {x["kind"] for x in prods}
    order = [k.strip().lower() for k in ((brand or {}).get("rotation") or DEFAULT_ROTATION) if k.strip()]
    order = [k for k in order if k in have] or sorted(have)
    if allowed:
        order = [k for k in order if k in allowed] or order
    if not order:
        return None
    last = (db.recent_picks("product_kind") or [None])[-1]
    full = [k for k in ((brand or {}).get("rotation") or DEFAULT_ROTATION)]
    # first type in the rotation that comes after the last posted one
    if last in full:
        i = full.index(last)
        after = full[i + 1:] + full[:i + 1]
        kind = next((k for k in after if k in order), order[0])
    else:
        kind = order[0]
    db.push_pick("product_kind", kind)
    return kind


def _product_constraints(opts, brand=None):
    from . import events as _events

    prods = db.list_products()
    ev = _race_focus(brand, opts)
    if opts.get("product_id"):
        p = db.get_product(int(opts["product_id"]))
    else:
        kinds = {"race": ("race",), "love": ("couple", "sky"), "gift": ("couple", "sky", "city")}.get(ev["kind"], ()) if ev else ()
        kind = next_kind(brand, prods, kinds)
        pool = [x["id"] for x in prods if x["kind"] == kind]
        pid = fresh("product", pool or [x["id"] for x in prods])
        p = db.get_product(pid) if pid else None
    places = (brand or {}).get("places") or ["Casablanca", "Rabat", "Fès", "Tanger", "Agadir", "Essaouira"]
    if ev and opts.get("output") == "story" and not opts.get("scenario"):
        opts["scenario"] = {"race": "runner", "love": "love", "gift": "gift"}.get(ev["kind"], "gift")
    opts["_pick"] = {
        "product_id": p["id"] if p else None,
        "city": opts.get("city") or (ev["city"] if ev and ev.get("city") and ev["city"] not in ("—", "-") else fresh("city", places)),
        "palette": fresh("palette", PALETTES),
        "rooms": [fresh("room", ROOMS), fresh("room", ROOMS)],
        "frame": fresh("frame", FRAMES_LIST, avoid=2),
        "lang": fresh("poster_lang", ["fr", "en", "ar_sub", "ar_title"], avoid=2),
        "typo": fresh("poster_typo", TYPOGRAPHY, avoid=2),
    }
    pk = opts["_pick"]
    rules = [f"product_id must be {p['id']} ({p['name']})" if p else "",
             "use the selected uploaded artwork exactly as it is; do not invent or claim a personalised replacement design",
             f"scene 1 is a room setting for the existing poster: {pk['rooms'][0]}",
             f"scene 2 is a different room setting for the existing poster: {pk['rooms'][1]}",
             f"frame style is {pk['frame']}",
             "caption facts must be limited to the selected product name and description; no invented cities, names, dates, routes or artwork details"]
    out = "Constraints: " + "; ".join(r for r in rules if r) + "."
    return out + ("\n" + _events.angle(ev) if ev else "")


def _scene_prompt(scene, frame):
    return (f"Photorealistic lifestyle interior photograph. Show the poster from the reference image framed in a "
            f"{FRAMES.get(frame, FRAMES['oak'])} frame with a thin white mat: {scene}. "
            "Keep the poster artwork EXACTLY as in the reference: same layout, map, colours, shapes and every word "
            "of text, undistorted, sharp and fully visible, the frame seen straight-on or at a slight angle. "
            "Natural daylight, soft shadows, realistic scale, editorial home-decor photography, no extra text or logos, no website, URL or \'.com\' anywhere.")


KIND_PERSONALISE = {
    "city": "Personalise it for {city}: the map shows {city}'s real streets, coastline and terrain (not the reference city). ",
    "sky": "Personalise it for {city}: the poster is a star map showing the night sky (constellations, stars, "
           "maybe the moon) as seen above {city} on the special date - not a street map. ",
    "couple": "Personalise it for {city}: keep the reference's couple concept (map and/or star map of the place and "
              "night where they met), showing {city}. ",
    "race": "Personalise it for {city}: the poster shows the race route through {city}'s streets as a bold line, "
            "like the reference. ",
}
TYPOGRAPHY = [
    "an elegant high-contrast serif (like Playfair Display) for the title, with a refined thin sans-serif for details",
    "a classic Garamond-style serif in widely spaced capitals, with small refined serif details",
    "a light geometric sans-serif in very widely spaced capitals (like Josefin Sans / Montserrat Light)",
    "a graceful Roman inscription serif (like Marcellus / Trajan) in spaced capitals",
    "a modern soft serif (like Fraunces) for the title and a clean sans-serif for details, plus one line in a delicate handwritten script",
]
POSTER_LANG_TEXT = {
    "fr": "All poster text is in French (country written 'Maroc').",
    "en": "All poster text is in English (country written 'Morocco').",
    "ar_sub": "Bilingual poster: the title in Latin letters, with the place name also written in Arabic script "
              "('{ar}') on its own line in an elegant Arabic font (Naskh or Kufi style), correctly joined right-to-left.",
    "ar_title": "Arabic poster: the main title is the place name in Arabic script ('{ar}'), beautifully set in an elegant "
                "Arabic calligraphic font (Thuluth / Naskh style), correctly joined right-to-left, with the Latin name "
                "small underneath.",
}


def _variant_prompt(prod, scene, frame, city, palette, variant, brand, lang="fr", typo=None):
    from . import i18n

    texts = [t for t in [variant.get("title"), variant.get("subtitle"), variant.get("date"), variant.get("details")]
             if t and isinstance(t, str)]
    ar = i18n.arabic(city) if city else None
    if lang.startswith("ar") and not ar:
        lang = "fr"
    if ar and lang.startswith("ar"):
        texts.append(ar)
    quoted = "; ".join(f'"{t}"' for t in texts)
    return (
        f"The reference image is a {prod['kind']} poster design by {brand['name']} ({prod['name']}). "
        "Create a photorealistic lifestyle photograph of a NEW poster made with this exact design template: same layout, "
        "composition, proportions, line weights and level of detail as the reference. "
        + KIND_PERSONALISE.get(prod["kind"], KIND_PERSONALISE["city"]).format(city=city)
        + f"Use a {palette} colour palette. "
        + (f"The ONLY text printed on the poster is: {quoted}. Spell every word exactly as written. " if quoted else "")
        + POSTER_LANG_TEXT.get(lang, "").format(ar=ar or "") + " "
        + f"Typography: {typo or TYPOGRAPHY[0]}, beautifully kerned, premium print quality. "
        "IMPORTANT: no website, URL, domain name, shop name, brand name, signature, logo or watermark anywhere on the "
        "poster or in the photo (nothing at the top of the poster, no '.com'). "
        f"The poster is framed in a {FRAMES.get(frame, FRAMES['oak'])} frame with a thin white mat, {scene}. "
        "Natural daylight, soft realistic shadows, true-to-scale, sharp poster fully visible, editorial home-decor "
        "photography."
    )


def _make_product_media(prof, content, opts, out_dir):
    import random as _r

    from PIL import Image, ImageOps

    from . import posters

    b = prof["brand"]
    warnings = []
    prods = db.list_products()
    if not prods:
        raise ValueError("The product library is empty. Add your poster images in Setup → Products.")
    pk = opts.get("_pick") or {}
    pid = int(opts.get("product_id") or 0) or int(pk.get("product_id") or 0) or int(content.get("product_id") or 0)
    prod = db.get_product(pid) or min(prods, key=lambda p: (p["uses"], _r.random()))
    db.push_pick("product", prod["id"])
    source = Image.open(config.PRODUCTS_DIR / prod["file"])
    img = source.convert("RGBA" if "A" in source.getbands() else "RGB")
    db.use_product(prod["id"])
    content["product_id"], content["product"] = prod["id"], prod["name"]
    content["topic"] = content.get("topic") or prod["name"]
    frame = pk.get("frame") or (content.get("frame") if content.get("frame") in FRAMES else _r.choice(list(FRAMES)))
    rooms = pk.get("rooms") or [fresh("room", ROOMS), fresh("room", ROOMS)]
    llm_scenes = [s for s in (content.get("scenes") or []) if isinstance(s, str) and s.strip()]
    scenes = [llm_scenes[i] if i < len(llm_scenes) else rooms[i] for i in range(2)]
    content["visual_scenes"] = scenes
    output = opts.get("output") or "carousel"
    if output == "story":
        return _make_story(img, prof, content, opts, out_dir)
    # The uploaded artwork is the source of truth. AI creates an empty room only;
    # the original poster is composited into that room afterwards by Pillow.
    mode = opts.get("mode") or ("ai_scene" if config.IMAGE_PROVIDER != "none" else "exact")
    if mode not in ("ai_scene", "exact"):
        mode = "ai_scene" if config.IMAGE_PROVIDER != "none" else "exact"
    content.update(frame=frame, rooms=rooms)
    size = (1080, 1920) if output == "reel" else (1080, 1350)

    shots = []
    custom_mockups = db.list_mockups()
    selected_mockup_id = int(opts.get("mockup_id") or 0)
    selected_mockup = next((m for m in custom_mockups if m["id"] == selected_mockup_id), None)
    for i, sc in enumerate(scenes[: (1 if output == "single" else 2)]):
        room = None
        if custom_mockups:
            mock = selected_mockup or min(custom_mockups, key=lambda m: (m["uses"], _r.random()))
            if mock.get("kind") == "psd" or str(mock["file"]).lower().endswith(".psd"):
                from . import psd_mockups
                rendered = out_dir / f"product_mockup_{i}.png"
                psd_mockups.render_psd_mockup(config.MOCKUPS_DIR / mock["file"], img, rendered)
                with Image.open(rendered) as result:
                    shot = ImageOps.fit(result.convert("RGB"), size, Image.Resampling.LANCZOS)
                shots.append(shot)
                db.use_mockup(mock["id"])
                continue
            with Image.open(config.MOCKUPS_DIR / mock["file"]) as bg:
                room = bg.copy()
            db.use_mockup(mock["id"])
        elif mode == "ai_scene" and config.IMAGE_PROVIDER != "none":
            try:
                room, warn = images.generate(posters.ai_room_prompt(scene=sc), size[0], size[1], b)
                if warn:
                    warnings.append(f"AI room generation warning: {str(warn)[:140]}")
                    room = None
            except Exception as e:  # noqa: BLE001
                warnings.append(f"AI room failed; used a built-in room instead ({str(e)[:140]})")
                room = None
        shot = posters.mockup(
            img, _r.choice(["sunlit", "tiles", "gallery", "concrete"]), size=size,
            poster_h_frac=0.5 if output == "reel" else 0.6, background=room,
        )
        shots.append(shot)
    content["mode"] = mode

    if output == "reel":
        sc = [{"image": shots[0]}]
        if mode != "ai_variant":
            sc.append({"image": posters.flat(img, size=size)})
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
        if mode != "ai_variant":  # the flat file shows the template's own city; skip it for personalised variants
            posters.flat(img).save(out_dir / f"{n + 1:02d}.jpg", quality=93)
            media.append(f"{n + 1:02d}.jpg")
            alts.append(prod["name"])
            n += 1
        cta_title = "Créez votre affiche" if str(b.get("language", "fr")).lower().startswith("fr") else "Create your poster"
        render.cta_slide(cta_title, b.get("cta", "Découvrez la collection sur noriaprints.com"), b, n + 1, n + 1) \
            .save(out_dir / f"{n + 1:02d}.jpg", quality=93)
        media.append(f"{n + 1:02d}.jpg")
        alts.append(b.get("cta", ""))
    return media, alts, warnings


# ---------------------------------------------------------------- map posters
def parse_peaks(brand):
    """Brand 'peaks' lines: Name | elevation | range | Nominatim query or 'lat,lon'."""
    out = []
    for line in (brand or {}).get("peaks") or []:
        f = [x.strip() for x in str(line).split("|")] + ["", "", "", ""]
        if not f[0]:
            continue
        pk = {"name": f[0], "elevation": f[1], "range": f[2], "query": f[3] or f[0]}
        m = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)", f[3])
        if m:
            pk["lat"], pk["lon"] = float(m[1]), float(m[2])
        out.append(pk)
    return out


TOPO_THEMES = ["topo_cream", "sage", "emerald", "sandstone", "terracotta", "noir", "navy_ink", "carrara", "midnight_blue"]


def _poster_constraints(opts, brand=None):
    from . import maprender, posters

    rules = []
    peaks = parse_peaks(brand)
    if opts.get("subject") in (None, "", "auto") and not opts.get("place") and not opts.get("route_id") and peaks:
        # about 1 post in 3 is a mountain topo poster
        if fresh("poster_subject", ["city", "city", "peak"], avoid=1) == "peak":
            opts["subject"] = "peak"
    if opts.get("subject") == "peak":
        names = [pk["name"] for pk in peaks] or ["Toubkal"]
        if not opts.get("peak"):
            opts["peak"] = fresh("peak", names)
        if opts.get("theme") in (None, "", "auto"):
            opts["theme"] = fresh("theme", [t for t in TOPO_THEMES if t in maprender.THEMES] or list(maprender.THEMES))
        if opts.get("layout") in (None, "", "auto"):
            opts["layout"] = fresh("layout", list(posters.PEAK_LAYOUTS))
        if opts.get("scene") in (None, "", "auto"):
            opts["scene"] = fresh("mock_scene", list(posters.SCENES))
        rules.append(f"subject_type must be peak and peak must be {opts['peak']}")
        for k in ("theme", "layout", "scene"):
            rules.append(f"{k} must be {opts[k]}")
        return "Constraints: " + "; ".join(rules) + "."
    ev = _race_focus(brand, opts) if opts.get("subject") != "route" else None
    if ev:
        if ev.get("city") and ev["city"] not in ("—", "-"):
            opts["place"] = ev["city"]
        if ev["kind"] == "love" and opts.get("layout") in (None, "", "auto"):
            opts["layout"] = "heart"
        rules.append(_events_angle(ev))
    if opts.get("subject") != "route" and not opts.get("place") and not opts.get("route_id"):
        opts["place"] = fresh("city", (brand or {}).get("places") or list(posters.osm.MOROCCO))
    if opts.get("theme") in (None, "", "auto"):
        opts["theme"] = fresh("theme", list(maprender.THEMES))
    if opts.get("layout") in (None, "", "auto"):
        opts["layout"] = fresh("layout", list(posters.CITY_LAYOUTS if opts.get("subject") != "route" else posters.ROUTE_LAYOUTS))
    if opts.get("scene") in (None, "", "auto"):
        opts["scene"] = fresh("mock_scene", list(posters.SCENES))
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
    st = str(content.get("subject_type", "")).lower()
    kind = (opts.get("subject") if opts.get("subject") in ("city", "route", "peak") else None) or \
        ("route" if st.startswith("route") else "peak" if st.startswith(("peak", "mountain")) else "city")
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
        content["route"] = route["name"]
        content["title"] = route["name"]
        content["topic"] = content.get("topic") or route["name"]
    elif kind == "peak":
        peaks = parse_peaks(b) or [{"name": "Toubkal", "elevation": "4 167 m", "range": "Haut-Atlas", "query": "Toubkal"}]
        want = (opts.get("peak") or content.get("peak") or "").strip().lower()
        pk = next((x for x in peaks if want and (x["name"].lower() == want or want in x["name"].lower())), None) or _r.choice(peaks)
        if "lat" in pk:
            loc = {"lat": pk["lat"], "lon": pk["lon"]}
        else:
            loc = osm.find_peak(pk["name"], pk["query"])
        region = " · ".join(x for x in (pk["elevation"], pk["range"]) if x)
        subject = {"kind": "peak", "lat": loc["lat"], "lon": loc["lon"], "radius_km": 3.5, "country": "Morocco",
                   "name": pk["name"], "title": pk["name"], "region": region, "signature": b["name"],
                   "tagline": content.get("tagline")}
        content["peak"] = pk["name"]
        content["topic"] = content.get("topic") or f"{pk['name']} topo map"
    else:
        place = osm.find_place(opts.get("place") or content.get("place") or _r.choice(b.get("places") or ["Casablanca"]))
        subject = {"kind": "city", **place, "title": place["name"], "signature": b["name"],
                   "tagline": content.get("tagline")}
        content["place"] = place["name"]
        content["title"] = place["name"]
        content["topic"] = content.get("topic") or f"{place['name']} map"

    th = opts.get("theme") if opts.get("theme") not in (None, "", "auto") else content.get("theme")
    if th not in maprender.THEMES:
        th = _r.choice(["carrara", "sage", "ocean", "navy_ink", "sandstone", "terracotta", "midnight_blue", "noir"] if kind == "city"
                       else [t for t in TOPO_THEMES if t in maprender.THEMES] if kind == "peak"
                       else ["race_white", "race_grey", "topo_cream", "race_stone"])
    lay = opts.get("layout") if opts.get("layout") not in (None, "", "auto") else content.get("layout")
    allowed = posters.ROUTE_LAYOUTS if kind == "route" else posters.PEAK_LAYOUTS if kind == "peak" else posters.CITY_LAYOUTS
    if lay not in allowed:
        lay = _r.choice(allowed)
    scene = opts.get("scene") if opts.get("scene") not in (None, "", "auto") else content.get("scene")
    if scene not in posters.SCENES:
        scene = _r.choice(list(posters.SCENES))

    from . import i18n
    from .render import POSTER_FONTS

    subject["lang"] = opts.get("lang") if opts.get("lang") in i18n.LANGS else fresh("poster_lang", i18n.LANGS, avoid=2)
    fam = opts.get("font") if opts.get("font") in POSTER_FONTS else fresh("poster_font", POSTER_FONTS, avoid=3)
    src = posters.MapSource(subject)
    poster, lay = posters.make_poster(src, subject, th, lay, family=fam)
    content.update(poster_lang=subject["lang"], poster_font=fam)
    poster.save(out_dir / "poster.png", optimize=True)
    content.update(theme=th, layout=lay, scene=scene, subject_type=kind)
    output = opts.get("output") or "carousel"
    if output == "story":
        return _make_story(poster, prof, content, opts, out_dir)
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
        cta_title = "Créez votre affiche" if str(b.get("language", "fr")).lower().startswith("fr") else "Create your poster"
        render.cta_slide(cta_title, b.get("cta", "Découvrez la collection sur noriaprints.com"), b, 4, 4) \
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
