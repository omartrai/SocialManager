"""Alerts: in-app banner + optional phone push (ntfy.sh) and/or Telegram.
Env: NTFY_TOPIC (free, install the ntfy app and subscribe to the topic), TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID."""
import logging
import os
import time

import requests

from . import db

log = logging.getLogger("studio")
FAL_OUT_WORDS = ("exhausted balance", "insufficient", "balance", "credit", "locked", "payment required", "billing")


def _cfg(k):
    return (os.environ.get(k) or "").strip().strip('"').strip("'")


def send(key, title, message, every_h=12):
    """Notifies at most once per `every_h` hours for the same key. Always records an in-app alert."""
    alerts = db.get_setting("alerts", {}) or {}
    last = (alerts.get(key) or {}).get("at", 0)
    alerts[key] = {"title": title, "message": message, "at": time.time() if time.time() - last > every_h * 3600 else last}
    db.set_setting("alerts", alerts)
    if time.time() - last < every_h * 3600:
        return
    topic = _cfg("NTFY_TOPIC")
    if topic:
        try:
            requests.post(f"{_cfg('NTFY_URL') or 'https://ntfy.sh'}/{topic}", data=message.encode(), timeout=15,
                          headers={"Title": title.encode("ascii", "ignore").decode(), "Priority": "high", "Tags": "warning"})
        except Exception as e:  # noqa: BLE001
            log.warning("ntfy failed: %s", e)
    tok, chat = _cfg("TELEGRAM_BOT_TOKEN"), _cfg("TELEGRAM_CHAT_ID")
    if tok and chat:
        try:
            requests.post(f"https://api.telegram.org/bot{tok}/sendMessage", timeout=15,
                          json={"chat_id": chat, "text": f"⚠️ {title}\n{message}"})
        except Exception as e:  # noqa: BLE001
            log.warning("telegram failed: %s", e)
    log.warning("ALERT %s: %s", title, message)


def clear(key):
    alerts = db.get_setting("alerts", {}) or {}
    if alerts.pop(key, None):
        db.set_setting("alerts", alerts)


def active():
    return [dict(v, key=k) for k, v in (db.get_setting("alerts", {}) or {}).items()]


def fal_response(status, text):
    """Called after every fal.ai request."""
    low = (text or "").lower()
    if status in (401, 402, 403) and (status == 402 or any(w in low for w in FAL_OUT_WORDS)):
        send("fal_credits", "fal.ai credits are finished",
             "fal.ai refused a request (no balance left). Social Manager falls back to your exact product photos "
             "and free image models until you top up at https://fal.ai/dashboard/billing")
    elif status < 400:
        clear("fal_credits")
