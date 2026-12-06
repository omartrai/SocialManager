import hmac
import logging
import os
import shutil
from functools import wraps

from flask import Flask, abort, jsonify, redirect, render_template, request, send_from_directory, session, url_for
from werkzeug.utils import secure_filename

from core import config, db, growth, llm, maprender, notify, osm, pipeline, postiz, posters, scheduler

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

app = Flask(__name__)
app.secret_key = config.SECRET_KEY
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax", MAX_CONTENT_LENGTH=200 * 1024 * 1024)

db.init()
growth.init()
app.register_blueprint(growth.bp)
if os.getenv("DISABLE_SCHEDULER") != "1":
    scheduler.start()


def login_required(fn):
    @wraps(fn)
    def wrapper(*a, **kw):
        if config.APP_PASSWORD and not session.get("ok"):
            if request.path.startswith("/api/"):
                return jsonify(error="unauthorized"), 401
            return redirect(url_for("login"))
        return fn(*a, **kw)

    return wrapper


def body():
    return request.get_json(silent=True) or {}


@app.errorhandler(413)
def request_too_large(_error):
    limit_mb = app.config["MAX_CONTENT_LENGTH"] // (1024 * 1024)
    return jsonify(error=f"Upload too large. The total request must be {limit_mb} MB or less. Try uploading fewer or smaller images."), 413


@app.get("/health")
def health():
    return {"ok": True}


@app.route("/login", methods=["GET", "POST"])
def login():
    if not config.APP_PASSWORD:
        return redirect("/")
    error = None
    if request.method == "POST":
        if hmac.compare_digest(request.form.get("password", ""), config.APP_PASSWORD):
            session["ok"] = True
            session.permanent = True
            return redirect("/")
        error = "Wrong password"
    return render_template("login.html", error=error, app_name=config.APP_NAME)


@app.get("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.get("/")
@login_required
def index():
    return render_template("index.html", app_name=config.APP_NAME)


@app.get("/media/<path:fname>")
@login_required
def media(fname):
    return send_from_directory(config.MEDIA_DIR, fname)


# ---------------------------------------------------------------- state
@app.get("/api/state")
@login_required
def state():
    return jsonify(
        profiles=db.list_profiles(),
        autopilot=db.autopilot(),
        autopilot_next=scheduler.next_run(),
        alerts=notify.active(),
        notify_channels={"ntfy": bool(os.environ.get("NTFY_TOPIC")), "telegram": bool(os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"))},
        accounts=db.get_setting("accounts_cache", []),
        music=sorted(p.name for p in config.MUSIC_DIR.glob("*") if p.is_file()),
        prompt_defaults=config.DEFAULT_PROMPTS,
        prompt_vars=config.PROMPT_VARS,
        routes=db.list_routes(),
        products=db.list_products(),
        mockups=db.list_mockups(),
        poster_options={"themes": {k: v["name"] for k, v in maprender.THEMES.items()},
                        "layouts": posters.LAYOUTS, "scenes": posters.SCENES},
        schemas=config.SCHEMAS,
        config={
            "app_name": config.APP_NAME, "llm": bool(config.LLM_API_KEY), "llm_model": config.LLM_MODEL,
            "llm_key": config.mask(config.LLM_API_KEY), "postiz_key": config.mask(config.POSTIZ_API_KEY),
            "image_provider": config.IMAGE_PROVIDER, "postiz": bool(config.POSTIZ_API_KEY),
            "fal": bool(config.FAL_KEY), "fal_edit_model": config.FAL_EDIT_MODEL,
            "postiz_url": config.POSTIZ_BASE_URL, "timezone": config.TIMEZONE, "password": bool(config.APP_PASSWORD),
        },
    )


@app.post("/api/notify-test")
@login_required
def notify_test():
    notify.send("test", "Social Manager test", "Notifications work. You'll get an alert like this when fal.ai credits run out.", every_h=0)
    notify.clear("test")
    return jsonify(ok=True)


@app.post("/api/alerts/<key>/dismiss")
@login_required
def alert_dismiss(key):
    notify.clear(key)
    return jsonify(ok=True)


@app.get("/api/check-llm")
@login_required
def check_llm():
    """Verifies the text-AI key without generating anything (OpenRouter: GET /key)."""
    import requests
    try:
        r = requests.get(f"{config.LLM_BASE_URL}/key", headers={"Authorization": f"Bearer {config.LLM_API_KEY}"}, timeout=20)
        return jsonify(ok=r.status_code == 200, status=r.status_code, key=config.mask(config.LLM_API_KEY), body=r.text[:300])
    except Exception as e:  # noqa: BLE001
        return jsonify(ok=False, error=str(e), key=config.mask(config.LLM_API_KEY))


@app.get("/api/accounts")
@login_required
def accounts():
    try:
        acc = postiz.list_accounts()
    except postiz.PostizError as e:
        return jsonify(error=str(e)), 400
    db.set_setting("accounts_cache", acc)
    return jsonify(accounts=acc)


# ---------------------------------------------------------------- profiles
@app.post("/api/profiles")
@login_required
def new_profile():
    d = body()
    src = db.get_profile(d["copy_from"]) if d.get("copy_from") else None
    name = d.get("name") or (f"{src['name']} copy" if src else "New profile")
    brand = dict(src["brand"]) if src else None
    if brand:
        brand["name"] = name
    pid = db.save_profile(None, name=name, brand=brand, prompts=src["prompts"] if src else {},
                          accounts=[] if src else [])
    return jsonify(profile=db.get_profile(pid))


@app.put("/api/profiles/<int:pid>")
@login_required
def save_profile(pid):
    if not db.get_profile(pid):
        abort(404)
    d = body()
    accounts = scheduler.accounts_by_ids(d["account_ids"]) if "account_ids" in d else None
    brand = d.get("brand")
    name = d.get("name") or (brand or {}).get("name")
    db.save_profile(pid, name=name, brand=brand, prompts=d.get("prompts"), accounts=accounts)
    return jsonify(profile=db.get_profile(pid))


@app.delete("/api/profiles/<int:pid>")
@login_required
def delete_profile(pid):
    if len(db.list_profiles()) <= 1:
        return jsonify(error="Keep at least one profile"), 400
    db.delete_profile(pid)
    return jsonify(ok=True)


@app.post("/api/profiles/<int:pid>/test")
@login_required
def test_prompt(pid):
    prof = db.get_profile(pid) or abort(404)
    d = body()
    try:
        return jsonify(pipeline.test_prompt(prof, d.get("format", "carousel"), (d.get("topic") or "").strip(),
                                            prompts=d.get("prompts"), opts=d.get("options")))
    except (llm.LLMError, ValueError) as e:
        return jsonify(error=str(e)), 400


# ---------------------------------------------------------------- product library
@app.get("/products/<path:fname>")
@login_required
def product_file(fname):
    return send_from_directory(config.PRODUCTS_DIR, fname)


@app.post("/api/products")
@login_required
def upload_products():
    import uuid

    from PIL import Image

    files = request.files.getlist("files")
    if not files:
        return jsonify(error="Choose at least one image"), 400
    added, rejected = [], []
    for f in files:
        try:
            im = Image.open(f.stream)
            im.load()
            image_format = (im.format or "").upper()
            if image_format not in ("PNG", "JPEG", "WEBP"):
                rejected.append(f.filename or "Unknown file")
                continue
            # Keep PNG artwork losslessly, including its alpha channel. Never flatten it to JPEG.
            if image_format == "PNG":
                fn = f"{uuid.uuid4().hex[:12]}.png"
                im.save(config.PRODUCTS_DIR / fn, format="PNG", optimize=True)
            else:
                fn = f"{uuid.uuid4().hex[:12]}.jpg"
                im.convert("RGB").save(config.PRODUCTS_DIR / fn, format="JPEG", quality=95)
        except Exception:  # noqa: BLE001
            rejected.append(f.filename or "Invalid image")
            continue
        name = request.form.get("name") if len(files) == 1 and request.form.get("name") else \
            (f.filename or "Product").rsplit(".", 1)[0].replace("_", " ").replace("-", " ")
        added.append(db.add_product(name, request.form.get("kind", "city"), request.form.get("description", ""), fn))
    return jsonify(ids=added, rejected=rejected)


@app.get("/mockups/<path:fname>")
@login_required
def mockup_file(fname):
    return send_from_directory(config.MOCKUPS_DIR, fname)

@app.get("/mockup-previews/<path:fname>")
@login_required
def mockup_preview(fname):
    return send_from_directory(config.MOCKUPS_DIR, fname)


@app.post("/api/mockups")
@login_required
def upload_mockups():
    import uuid
    from PIL import Image
    from core import psd_mockups
    files = request.files.getlist("files")
    if not files:
        return jsonify(error="Choose at least one mockup image"), 400
    added, rejected = [], []
    for f in files:
        original = f.filename or "Mockup"
        stem = original.rsplit(".", 1)[0].replace("_", " ").replace("-", " ")
        token = uuid.uuid4().hex[:12]
        suffix = original.rsplit(".", 1)[-1].lower() if "." in original else ""
        try:
            if suffix == "psd":
                fn, preview = token + ".psd", token + "_preview.jpg"
                target = config.MOCKUPS_DIR / fn
                f.save(target)
                layers = psd_mockups.inspect_psd(target)
                names = {layer["name"].casefold() for layer in layers}
                if not {"background", "design"}.issubset(names):
                    target.unlink(missing_ok=True)
                    rejected.append(original + " (needs Background and Design layers)")
                    continue
                psd_mockups.create_psd_preview(target, config.MOCKUPS_DIR / preview)
                added.append(db.add_mockup(stem, fn, preview=preview, kind="psd"))
                continue
            im = Image.open(f.stream)
            im.load()
            image_format = (im.format or "").upper()
            if image_format not in ("PNG", "JPEG", "WEBP"):
                rejected.append(original)
                continue
            ext = "png" if image_format == "PNG" else "jpg"
            fn = token + "." + ext
            if ext == "png":
                im.save(config.MOCKUPS_DIR / fn, format="PNG", optimize=True)
            else:
                im.convert("RGB").save(config.MOCKUPS_DIR / fn, format="JPEG", quality=92)
        except Exception as exc:  # noqa: BLE001
            rejected.append(original + " (" + str(exc)[:100] + ")")
            continue
        added.append(db.add_mockup(stem, fn, kind="image"))
    return jsonify(ids=added, rejected=rejected)

@app.delete("/api/mockups/<int:mid>")
@login_required
def remove_mockup(mid):
    m = next((x for x in db.list_mockups() if x["id"] == mid), None)
    if m:
        db.delete_mockup(mid)
        (config.MOCKUPS_DIR / m["file"]).unlink(missing_ok=True)
        if m.get("preview"):
            (config.MOCKUPS_DIR / m["preview"]).unlink(missing_ok=True)
    return jsonify(ok=True)

@app.patch("/api/products/<int:pid>")
@login_required
def edit_product(pid):
    db.update_product(pid, **body())
    return jsonify(ok=True)


@app.delete("/api/products/<int:pid>")
@login_required
def delete_product(pid):
    p = db.get_product(pid)
    if p:
        db.delete_product(pid)
        (config.PRODUCTS_DIR / p["file"]).unlink(missing_ok=True)
    return jsonify(ok=True)


# ---------------------------------------------------------------- routes library (marathons, trails)
def _save_route(name, pts, kind, date, time_, source):
    try:
        pts = osm.add_elevation(pts)
    except Exception:  # noqa: BLE001
        pass
    dist, gain = osm.route_stats(pts)
    if kind == "marathon" and 40 < dist < 44.5:
        dist = 42.195
    rid = db.add_route(name=name, kind=kind, date=date, time=time_, city="", points=pts, distance_km=dist,
                       gain_m=gain, source=source)
    return jsonify(route={k: v for k, v in db.get_route(rid).items() if k != "points"})


@app.get("/api/routes")
@login_required
def routes():
    return jsonify(routes=db.list_routes())


@app.post("/api/routes")
@login_required
def upload_route():
    f = request.files.get("file")
    if not f:
        return jsonify(error="Choose a .gpx file"), 400
    try:
        pts = osm.parse_gpx(f.read().decode("utf-8", "ignore"))
    except Exception as e:  # noqa: BLE001
        return jsonify(error=f"Could not read GPX: {e}"), 400
    if len(pts) > 5000:
        step = len(pts) // 5000 + 1
        pts = pts[::step] + [pts[-1]]
    name = request.form.get("name") or (f.filename or "Route").rsplit(".", 1)[0]
    return _save_route(name, pts, request.form.get("kind", "marathon"), request.form.get("date", ""),
                       request.form.get("time", ""), "gpx")


@app.get("/api/routes/search")
@login_required
def search_routes():
    q = (request.args.get("q") or "").strip()
    if len(q) < 3:
        return jsonify(results=[])
    try:
        return jsonify(results=osm.search_routes(q))
    except osm.OSMError as e:
        return jsonify(error=str(e)), 400


@app.post("/api/routes/osm")
@login_required
def import_osm_route():
    d = body()
    try:
        name, pts = osm.fetch_relation(int(d["id"]))
    except (osm.OSMError, KeyError, ValueError) as e:
        return jsonify(error=str(e)), 400
    return _save_route(d.get("name") or name, pts, d.get("kind", "trail"), d.get("date", ""), d.get("time", ""),
                       f"osm:{d['id']}")


@app.patch("/api/routes/<int:rid>")
@login_required
def edit_route(rid):
    db.update_route(rid, **body())
    return jsonify(ok=True)


@app.delete("/api/routes/<int:rid>")
@login_required
def delete_route(rid):
    db.delete_route(rid)
    return jsonify(ok=True)


# ---------------------------------------------------------------- autopilot
@app.put("/api/autopilot")
@login_required
def save_autopilot():
    db.set_setting("autopilot", body())
    return jsonify(autopilot=db.autopilot())


@app.post("/api/autopilot/run/<int:idx>")
@login_required
def run_slot(idx):
    ap = db.autopilot()
    slots = ap.get("slots") or []
    if idx >= len(slots):
        abort(404)
    return jsonify(id=scheduler.run_slot(idx, slots[idx], ap, force=True))


# ---------------------------------------------------------------- music
@app.post("/api/music")
@login_required
def upload_music():
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify(error="no file"), 400
    name = secure_filename(f.filename)
    if not name.lower().endswith((".mp3", ".m4a", ".wav", ".aac", ".ogg")):
        return jsonify(error="audio files only"), 400
    f.save(config.MUSIC_DIR / name)
    return jsonify(ok=True)


@app.delete("/api/music/<name>")
@login_required
def delete_music(name):
    p = config.MUSIC_DIR / secure_filename(name)
    if p.exists():
        p.unlink()
    return jsonify(ok=True)


# ---------------------------------------------------------------- posts
@app.get("/api/posts")
@login_required
def posts():
    return jsonify(posts=db.list_posts(request.args.get("status"), request.args.get("profile", type=int)))


@app.post("/api/posts")
@login_required
def new_post():
    d = body()
    count = max(1, min(int(d.get("count") or 1), 10))
    ids = []
    try:
        for _ in range(count):
            ids.append(pipeline.create(
                int(d.get("profile_id") or 0), d.get("format", "carousel"), topic=(d.get("topic") or "").strip(),
                accounts=scheduler.accounts_by_ids(d.get("accounts")) if "accounts" in d else None,
                options=d.get("options") or {}, auto_approve=bool(d.get("auto_approve")),
                scheduled_at=d.get("scheduled_at") or None,
            ))
    except ValueError as e:
        return jsonify(error=str(e)), 400
    return jsonify(ids=ids)


@app.get("/api/posts/<int:pid>")
@login_required
def get_post(pid):
    p = db.get_post(pid)
    return jsonify(post=p) if p else (jsonify(error="not found"), 404)


@app.patch("/api/posts/<int:pid>")
@login_required
def edit_post(pid):
    p = db.get_post(pid) or abort(404)
    d = body()
    fields = {}
    if "caption" in d:
        fields["caption"] = d["caption"]
    if "accounts" in d:
        fields["accounts"] = scheduler.accounts_by_ids(d["accounts"])
    if "scheduled_at" in d and p["status"] in ("draft", "scheduled", "failed"):
        fields["scheduled_at"] = d["scheduled_at"] or None
    if fields:
        db.update_post(pid, **fields)
    return jsonify(post=db.get_post(pid))


@app.post("/api/posts/<int:pid>/approve")
@login_required
def approve(pid):
    p = db.get_post(pid) or abort(404)
    if p["status"] not in ("draft", "failed", "scheduled") or not p["media"]:
        return jsonify(error=f"cannot approve a {p['status']} post"), 400
    d = body()
    if "accounts" in d:
        db.update_post(pid, accounts=scheduler.accounts_by_ids(d["accounts"]))
    if not db.get_post(pid)["accounts"]:
        return jsonify(error="Select at least one account first"), 400
    db.update_post(pid, status="scheduled", scheduled_at=d.get("scheduled_at") or db.utcnow(), error=None)
    return jsonify(post=db.get_post(pid))


@app.post("/api/posts/<int:pid>/unschedule")
@login_required
def unschedule(pid):
    db.claim_post(pid, "scheduled", "draft")
    return jsonify(post=db.get_post(pid))


@app.post("/api/posts/<int:pid>/regenerate")
@login_required
def regen(pid):
    try:
        pipeline.regenerate(pid)
    except ValueError as e:
        return jsonify(error=str(e)), 400
    return jsonify(ok=True)


@app.post("/api/posts/delete")
@login_required
def delete_many():
    done, busy = [], []
    for pid in body().get("ids") or []:
        p = db.get_post(int(pid))
        if not p:
            continue
        if p["status"] in ("generating", "publishing"):
            busy.append(p["id"])
            continue
        db.delete_post(p["id"])
        shutil.rmtree(config.MEDIA_DIR / f"post_{p['id']}", ignore_errors=True)
        done.append(p["id"])
    return jsonify(deleted=done, busy=busy)


@app.delete("/api/posts/<int:pid>")
@login_required
def delete(pid):
    p = db.get_post(pid)
    if p and p["status"] in ("generating", "publishing"):
        return jsonify(error="busy, try again in a moment"), 400
    db.delete_post(pid)
    shutil.rmtree(config.MEDIA_DIR / f"post_{pid}", ignore_errors=True)
    return jsonify(ok=True)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 8080)), debug=False)
