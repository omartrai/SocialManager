"""Race / event calendar for a brand. Lines: 'Name | City | Date | Distances | URL' (date: '31 janvier 2027',
'2027-01-31', or vague like 'Avril / Mai' -> no countdown). Makes posts timely around upcoming races."""
import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

from . import config

MONTHS = {"janvier": 1, "fevrier": 2, "février": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6, "juillet": 7,
          "aout": 8, "août": 8, "septembre": 9, "octobre": 10, "novembre": 11, "decembre": 12, "décembre": 12,
          "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7, "august": 8,
          "september": 9, "october": 10, "november": 11, "december": 12}
BEFORE_DAYS, AFTER_DAYS = 60, 10  # window in which an event drives the content


def today():
    return datetime.now(ZoneInfo(config.TIMEZONE)).date()


def parse_date(s):
    s = (s or "").strip().lower()
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return date(int(m[1]), int(m[2]), int(m[3]))
    m = re.search(r"(\d{1,2})\s*(?:er)?\s+([a-zéû]+)\.?\s+(\d{4})", s)
    if m and m[2] in MONTHS:
        return date(int(m[3]), MONTHS[m[2]], int(m[1]))
    return None


def parse(lines):
    out = []
    for line in lines or []:
        parts = [p.strip() for p in str(line).split("|")]
        if not parts or not parts[0]:
            continue
        parts += [""] * (5 - len(parts))
        out.append({"name": parts[0], "city": parts[1], "when": parts[2], "date": parse_date(parts[2]),
                    "distances": parts[3], "url": parts[4]})
    return out


def describe(brand):
    """Text for the {{events}} prompt variable, soonest dated events first."""
    t = today()
    evs = parse(brand.get("events"))
    if not evs:
        return "(none)"
    def key(e):
        return (0, (e["date"] - t).days) if e["date"] and e["date"] >= t else (1, 9999)
    rows = []
    for e in sorted(evs, key=key):
        when = e["when"]
        if e["date"]:
            d = (e["date"] - t).days
            when += f" (in {d} days)" if d >= 0 else f" ({-d} days ago)"
        else:
            when += " (exact date not confirmed: never state a precise date)"
        rows.append(f"- {e['name']} — {e['city']} — {when} — {e['distances']}")
    return "\n".join(rows)


def active(brand):
    """The event currently driving content (60 days before .. 10 days after), nearest first, or None."""
    t = today()
    best = None
    for e in parse(brand.get("events")):
        if not e["date"]:
            continue
        d = (e["date"] - t).days
        if -AFTER_DAYS <= d <= BEFORE_DAYS and (best is None or abs(d) < abs(best["days"])):
            best = {**e, "days": d}
    return best


def angle(e):
    d = e["days"]
    if d > 30:
        phase = f"{d} days before the race: inspiration and training motivation, the finisher poster as a goal"
    elif d > 7:
        phase = f"{d} days to go: countdown, the race route, order the poster as a gift for a runner"
    elif d >= 0:
        phase = f"race week ({d} days to go): excitement, good-luck messages, the finisher keepsake"
    else:
        phase = f"{-d} days after the race: congratulations to finishers, frame your race (route, time, bib)"
    return (f"Tie this post to the {e['name']} in {e['city']} ({e['when']}; {e['distances']}). Angle: {phase}. "
            "Only use the date and distances given here; never invent results or times.")
