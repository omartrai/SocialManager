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


def run_slot(idx, slot, ap, force=False):
    prof = db.get_profile(int(slot.get("profile_id") or 0)) or (db.list_profiles() or [None])[0]
    if not prof:
        raise ValueError("No profile")
    accounts = accounts_by_ids(slot.get("accounts")) or prof["accounts"]
    return pipeline.create(
        prof["id"], slot.get("format", "carousel"), topic="", accounts=accounts,
        options={"topic_hint": slot.get("topic_hint", ""), "carousel_style": slot.get("carousel_style", "mixed"),
                 "voiceover": slot.get("voiceover", True), "slot": idx,
                 "output": slot.get("output", "carousel")},
        source="autopilot",
        auto_approve=(not force) and bool(ap.get("auto_approve")),  # "Run now" always lands in review
    )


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
    _sched.start()
    log.info("scheduler started (tz=%s)", config.TIMEZONE)
