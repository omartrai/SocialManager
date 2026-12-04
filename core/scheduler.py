"""Background loop: publishes due posts and fires autopilot slots."""
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler

from . import config, db, pipeline

log = logging.getLogger("studio")
_sched = None
WINDOW_MIN = 45  # a slot still fires if the app was down for up to this many minutes


def accounts_by_ids(ids):
    cache = {a["id"]: a for a in db.get_setting("accounts_cache", []) or []}
    return [cache[i] for i in ids or [] if i in cache]


AUTONOMOUS_PLAN = {
    "enabled": True,
    "auto_approve": True,
    # ONE post a day (Morocco time), Reels first: a new account only gets reach from Reels.
    # 5 reels (pull-out map reveal, no AI credits needed) + 2 carousels (saves) a week.
    "slots": [
        {"days": [0], "time": "19:30", "format": "poster", "output": "reel"},
        {"days": [1], "time": "13:00", "format": "product", "output": "carousel"},
        {"days": [2], "time": "19:30", "format": "poster", "output": "reel"},
        {"days": [3], "time": "19:30", "format": "product", "output": "reel"},
        {"days": [4], "time": "13:00", "format": "poster", "output": "carousel"},
        {"days": [5], "time": "18:00", "format": "product", "output": "reel"},
        {"days": [6], "time": "20:00", "format": "poster", "output": "reel"},
    ],
}


def _reel_first_migration():
    """Replace the old plan (up to 3 static posts a day) with the 1-a-day reel-first plan, once.
    Keeps on/off, auto-approve, the profile and the channels of the existing slots."""
    if db.get_setting("reel_first_plan_v1"):
        return
    ap = db.get_setting("autopilot", {}) or {}
    old = ap.get("slots") or []
    if old:
        base = old[0]
        ap["slots"] = [{**sl, "profile_id": base.get("profile_id"), "accounts": base.get("accounts") or [],
                        "topic_hint": "", "voiceover": False} for sl in AUTONOMOUS_PLAN["slots"]]
        db.set_setting("autopilot", ap)
        db.set_setting("autopilot_previous_slots", old)  # kept so the old plan can be restored by hand
        log.info("autopilot: switched %d old slots to the reel-first plan", len(old))
    db.set_setting("reel_first_plan_v1", True)


def bootstrap():
    """One-time autonomy setup + channel sync. Safe to call on every start."""
    try:
        sync_channels()
    except Exception:  # noqa: BLE001
        log.exception("channel sync failed")
    if db.get_setting("autonomy_seeded"):
        if not db.get_setting("story_slot_migrated"):  # Saturday product reel -> story reel
            ap = db.get_setting("autopilot", {}) or {}
            for sl in ap.get("slots") or []:
                if sl.get("format") == "product" and sl.get("output") == "reel":
                    sl["output"] = "story"
            db.set_setting("autopilot", ap)
            db.set_setting("story_slot_migrated", True)
        _reel_first_migration()
        return
    noria = next((p for p in db.list_profiles() if p["name"].lower().startswith("noria")), None)
    if noria and not (db.get_setting("autopilot", {}) or {}).get("slots"):
        plan = {**AUTONOMOUS_PLAN, "slots": [{**s, "profile_id": noria["id"], "accounts": [], "topic_hint": "",
                                              "voiceover": False}
                                             for s in AUTONOMOUS_PLAN["slots"]]}
        db.set_setting("autopilot", plan)
        log.info("autonomous plan enabled for profile %s", noria["name"])
    db.set_setting("autonomy_seeded", True)
    db.set_setting("reel_first_plan_v1", True)


def sync_channels():
    """Refresh Postiz channels; give profiles without channels the ones whose name matches the profile."""
    from . import postiz

    if not config.POSTIZ_API_KEY:
        return
    acc = postiz.list_accounts()
    db.set_setting("accounts_cache", acc)
    for prof in db.list_profiles():
        if prof["accounts"]:
            continue
        key = osm_norm(prof["name"])
        mine = [a for a in acc if key and (key in osm_norm(a["name"]) or osm_norm(a["name"]) in key)]
        if mine:
            db.save_profile(prof["id"], accounts=mine)
            log.info("linked %s -> %s", prof["name"], [a["name"] for a in mine])


def osm_norm(s):
    from .osm import _norm

    return _norm(s)


def retry_failures():
    """Autopilot posts that failed get up to 2 more tries (regenerate or re-publish)."""
    for p in db.list_posts("failed", limit=30):
        if p["source"] != "autopilot":
            continue
        opts = p["options"] or {}
        tries = int(opts.get("retries", 0))
        if tries >= 2:
            continue
        opts["retries"] = tries + 1
        db.update_post(p["id"], options=opts)
        if (p["error"] or "").startswith("Publish failed") and p["media"]:
            db.update_post(p["id"], status="scheduled", scheduled_at=db.utcnow(), error=None)
            log.info("retry publish post %s (%s)", p["id"], tries + 1)
        elif not (p["error"] or "").startswith("Interrupted during publishing"):
            try:
                pipeline.regenerate(p["id"])
                log.info("retry generation post %s (%s)", p["id"], tries + 1)
            except ValueError:
                pass


def run_slot(idx, slot, ap, force=False):
    prof = db.get_profile(int(slot.get("profile_id") or 0)) or (db.list_profiles() or [None])[0]
    if not prof:
        raise ValueError("No profile")
    accounts = accounts_by_ids(slot.get("accounts")) or prof["accounts"]
    return pipeline.create(
        prof["id"], slot.get("format", "carousel"), topic="", accounts=accounts,
        options={"topic_hint": slot.get("topic_hint", ""), "carousel_style": slot.get("carousel_style", "mixed"),
                 "voiceover": slot.get("voiceover", True), "slot": idx,
                 "output": slot.get("output", "carousel"), "scenario": slot.get("scenario"),
                 "motion": slot.get("motion")},
        source="autopilot",
        auto_approve=(not force) and bool(ap.get("auto_approve")),  # "Run now" always lands in review
    )


def next_run():
    """Next autopilot slot as {at (UTC ISO), local, slot, format, output, profile} or None."""
    ap = db.autopilot()
    if not ap.get("enabled"):
        return None
    tz = ZoneInfo(config.TIMEZONE)
    now = datetime.now(tz)
    runs = db.get_setting("autopilot_runs", {}) or {}
    best = None
    for idx, slot in enumerate(ap.get("slots") or []):
        try:
            hh, mm = map(int, (slot.get("time") or "10:00").split(":"))
        except ValueError:
            continue
        key = f"{slot.get('profile_id')}:{slot.get('time')}:{slot.get('format')}:{idx}"
        for off in range(0, 8):
            day = now + timedelta(days=off)
            if day.weekday() not in (slot.get("days") or []):
                continue
            at = day.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if at < now and not (off == 0 and now <= at + timedelta(minutes=WINDOW_MIN)
                                 and runs.get(key) != now.strftime("%Y-%m-%d")):
                continue
            if best is None or at < best[0]:
                best = (at, idx, slot)
            break
    if not best:
        return None
    at, idx, slot = best
    prof = db.get_profile(int(slot.get("profile_id") or 0))
    return {"at": at.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ"), "local": at.strftime("%a %H:%M"),
            "slot": idx, "format": slot.get("format"), "output": slot.get("output", "carousel"),
            "profile": prof["name"] if prof else "", "auto_publish": bool(ap.get("auto_approve"))}


def tick():
    try:
        for pid in db.due_posts(db.utcnow()):
            pipeline.executor.submit(pipeline.publish, pid)

        ap = db.autopilot()
        if not ap.get("enabled"):
            return
        now = datetime.now(ZoneInfo(config.TIMEZONE))
        today = now.strftime("%Y-%m-%d")
        runs = db.get_setting("autopilot_runs", {}) or {}
        for idx, slot in enumerate(ap.get("slots") or []):
            if now.weekday() not in (slot.get("days") or []):
                continue
            try:
                hh, mm = map(int, (slot.get("time") or "10:00").split(":"))
            except ValueError:
                continue
            at = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            key = f"{slot.get('profile_id')}:{slot.get('time')}:{slot.get('format')}:{idx}"
            if at <= now <= at + timedelta(minutes=WINDOW_MIN) and runs.get(key) != today:
                runs[key] = today
                db.set_setting("autopilot_runs", runs)  # mark first so a crash can't double-post
                try:
                    pid = run_slot(idx, slot, ap)
                    log.info("autopilot slot %s fired -> post %s", idx, pid)
                except Exception:  # noqa: BLE001
                    log.exception("autopilot slot %s failed", idx)
    except Exception:  # noqa: BLE001
        log.exception("scheduler tick failed")


def start():
    global _sched
    if _sched:
        return
    _sched = BackgroundScheduler(timezone=config.TIMEZONE)
    _sched.add_job(tick, "interval", seconds=30, max_instances=1, coalesce=True, id="tick")
    _sched.add_job(retry_failures, "interval", minutes=20, max_instances=1, coalesce=True, id="retry")
    _sched.add_job(sync_channels, "interval", hours=6, max_instances=1, coalesce=True, id="sync")
    _sched.add_job(bootstrap, "date", run_date=datetime.now(ZoneInfo(config.TIMEZONE)) + timedelta(seconds=15), id="boot")
    _sched.start()
    log.info("scheduler started (tz=%s)", config.TIMEZONE)
