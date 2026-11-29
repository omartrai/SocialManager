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
# window (days before, days after) in which an event drives the content, per kind
WINDOWS = {"race": (60, 10), "love": (30, 1), "gift": (30, 1), "other": (21, 2)}


def kind_of(name, explicit=""):
    k = (explicit or "").strip().lower()
    if k in WINDOWS:
        return k
    n = (name or "").lower()
    if any(w in n for w in ("marathon", "semi", "trail", "run", "course", "10 km", "ultra")):
        return "race"
    if any(w in n for w in ("valentin", "valentine", "love", "amour", "mariage", "wedding")):
        return "love"
    if any(w in n for w in ("fête", "fete", "noël", "noel", "christmas", "aïd", "aid", "mother", "father", "mères", "pères")):
        return "gift"
    return "other"


def today():
    return datetime.now(ZoneInfo(config.TIMEZONE)).date()


def parse_date(s, kind="other"):
    """Exact date, or a yearly date without a year ('14 février') -> its next occurrence."""
    s = (s or "").strip().lower()
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return date(int(m[1]), int(m[2]), int(m[3])), False
    m = re.search(r"(\d{1,2})\s*(?:er)?\s+([a-zéû]+)\.?\s+(\d{4})", s)
    if m and m[2] in MONTHS:
        return date(int(m[3]), MONTHS[m[2]], int(m[1])), False
    m = re.fullmatch(r"(\d{1,2})\s*(?:er)?\s+([a-zéû]+)\.?(?:\s*\(.*\))?", s)
    if m and m[2] in MONTHS:
        t = today()
        after = WINDOWS.get(kind, WINDOWS["other"])[1]
        d = date(t.year, MONTHS[m[2]], int(m[1]))
        if (t - d).days > after:
            d = date(t.year + 1, d.month, d.day)
        return d, True
    return None, False


def parse(lines):
    out = []
    for line in lines or []:
        parts = [p.strip() for p in str(line).split("|")]
        if not parts or not parts[0]:
            continue
        parts += [""] * (6 - len(parts))
        kind = kind_of(parts[0], parts[5])
        d, yearly = parse_date(parts[2], kind)
        out.append({"name": parts[0], "city": parts[1], "when": parts[2], "date": d, "yearly": yearly,
                    "distances": parts[3], "url": parts[4], "kind": kind})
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
        when = e["when"] + (f" ({e['date'].strftime('%d/%m/%Y')}, every year)" if e.get("yearly") else "")
        if e["date"]:
            d = (e["date"] - t).days
            when += f" (in {d} days)" if d >= 0 else f" ({-d} days ago)"
        else:
            when += " (exact date not confirmed: never state a precise date)"
        rows.append(f"- [{e['kind']}] {e['name']} — {e['city'] or 'all cities'} — {when} — {e['distances']}")
    return "\n".join(rows)


def active(brand):
    """The event currently driving content (60 days before .. 10 days after), nearest first, or None."""
    t = today()
    best = None
    for e in parse(brand.get("events")):
        if not e["date"]:
            continue
        d = (e["date"] - t).days
        before, after = WINDOWS.get(e["kind"], WINDOWS["other"])
        rank = (d < 0, abs(d))  # upcoming events beat ones that just happened
        if -after <= d <= before and (best is None or rank < (best["days"] < 0, abs(best["days"]))):
            best = {**e, "days": d}
    return best


def angle(e):
    d = e["days"]
    if e["kind"] in ("love", "gift", "other"):
        return _occasion_angle(e, d)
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


def _occasion_angle(e, d):
    love = e["kind"] == "love"
    if d > 14:
        phase = (f"{d} days before: gift inspiration, the story behind a personalised poster "
                 "(where you met, the night sky of a special date), order early so it arrives on time")
    elif d > 3:
        phase = f"{d} days to go: countdown, gift ideas, remind people to order now so it is delivered in time"
    elif d >= 1:
        phase = (f"last {d} day(s): last-minute but meaningful, a digital preview or gift card idea; do not promise "
                 "a delivery date")
    elif d == 0:
        phase = "the day itself: emotion, the reveal moment, celebrate couples" if love else "the day itself: celebration and gratitude"
    else:
        phase = "just after: share your gift, thank you, the poster now on the wall"
    who = "couples (where you met, your first date, your wedding night sky)" if love else "family and friends"
    return (f"Tie this post to {e['name']} ({e['when']}). Audience: people looking for a meaningful gift for {who}. "
            f"Angle: {phase}. Never invent delivery deadlines, prices or discounts that are not given here.")
