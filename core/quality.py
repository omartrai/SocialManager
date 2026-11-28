"""Caption and hook quality gate for autonomous posting, built on the vendored instagram-agent-skill
tools (core/igkit, MIT): humanize -> cap hashtags at 5 -> lint the 125-char feed window -> one LLM
rewrite if something actionable fails -> keep the better version. Reel hooks: 3 candidates from the
26 hook formulas, scored, best one wins."""
import json
import random
import re
import statistics
from pathlib import Path

from .igkit import caption as _cap
from .igkit import hookscore as _hook
from .igkit import humanize as _hum

_DIR = Path(__file__).resolve().parent / "igkit"
LEX = _hum.load_lexicon(str(_DIR / "slop.json"))
HOOKS = json.loads((_DIR / "hooks.json").read_text())["hooks"]
HASHTAG_LIMIT = _cap.HASHTAG_LIMIT  # 5 per post since 18 Dec 2025
FILLER = _cap.FILLER_TAGS
# WARNs worth one rewrite. ONE ASK / HOOK IS CONCRETE use English patterns, so they stay informational.
ACTIONABLE = {"LENGTH", "FIRST LINE", "TAG PLACEMENT", "EMOJI", "LINKS", "HASHTAGS"}

CAPTION_RULES = """Instagram caption rules (2026):
- The first line is the hook and must land within 125 characters: concrete (a place, a name, a number, a date),
  no greeting, never starts with a hashtag, a mention or an emoji.
- Then 2-5 short paragraphs separated by a blank line. Plain, human, specific. No em dashes.
- Exactly ONE call to action.
- Weave in 2-3 search phrases people would actually type (e.g. "poster personnalisé Marrakech") as normal words.
- Hashtags: at most 5 specific topic tags (never #viral, #fyp, #explore, #instagood). Put them only in "hashtags"."""


def english(lang):
    return (lang or "en").strip().lower().startswith("en")


def humanize(text, lang="en"):
    """Invisible characters + typography always; the slop lexicon only for English text."""
    if english(lang):
        out, report = _hum.humanize(text or "", LEX)
        n = sum(h["count"] for k in ("invisible", "typographic", "lexical") for h in report[k])
        return out.strip(), n
    # other languages: keep their punctuation spacing (e.g. French "2025 :"), only strip machine artefacts
    t, urls = _hum.protect_urls(text or "")
    t, inv = _hum.pass_invisible(t, LEX)
    t, typo = _hum.pass_typographic(t, LEX)
    return _hum.restore_urls(t, urls).strip(), sum(h["count"] for h in inv + typo)


def clean_tags(tags, brand_tags=()):
    out, seen = [], set()
    for t in list(brand_tags or [])[:2] + list(tags or []):  # 1-2 brand tags first, then topic tags
        t = "#" + re.sub(r"[^\w]", "", str(t).lstrip("#"), flags=re.U)
        if len(t) > 1 and t.lower() not in seen and t.lower() not in FILLER:
            seen.add(t.lower())
            out.append(t)
    return out[:HASHTAG_LIMIT]


def lint(caption):
    a = _cap.analyse(caption)
    return {"verdict": a["verdict"], "visible": a["visible"], "characters": a["characters"],
            "checks": a["checks"]}


def _problems(report):
    return [c for c in report["checks"] if c["status"] == "FAIL" or
            (c["status"] == "WARN" and c["check"] in ACTIONABLE)]


def _rank(report):
    return (sum(c["status"] == "FAIL" for c in report["checks"]), len(_problems(report)),
            sum(c["status"] == "WARN" for c in report["checks"]))


def finalize_caption(body, tags, brand, rewrite=None):
    """Returns (caption, check). rewrite(body, problems_text) -> new body, or None to skip."""
    lang = brand.get("language", "English")
    body, fixes = humanize(body, lang)
    tags = clean_tags(tags, brand.get("hashtags"))
    build = lambda b: b.strip() + (f"\n\n{' '.join(tags)}" if tags else "")  # noqa: E731
    cap = build(body)
    rep = lint(cap)
    rewritten = False
    probs = _problems(rep)
    if probs and rewrite:
        try:
            new_body = rewrite(body, "\n".join(f"- {p['check']}: {p['detail']}" for p in probs))
            if new_body:
                new_body, _ = humanize(new_body, lang)
                rep2 = lint(build(new_body))
                if _rank(rep2) < _rank(rep):
                    cap, rep, rewritten = build(new_body), rep2, True
        except Exception:  # noqa: BLE001
            pass
    rep.update(rewritten=rewritten, humanized=fixes, hashtags=len(tags))
    return cap, rep


# ---------------------------------------------------------------- reel hooks
def formula_brief(k=4):
    picks = random.sample(HOOKS, k)
    return "\n".join(f'- {h["name"]}: "{h["template"]}" (e.g. "{h["example"]}", on screen: "{h["on_screen"]}")'
                     for h in picks)


def hook_instruction():
    return ("Reel hooks: also return \"hooks\": a list of 3 candidates, each {\"spoken\": first line said in under "
            "2 seconds, \"on_screen\": the on-screen text, 6 words max}. Use a different formula for each, from:\n"
            + formula_brief() + "\nAdapt them to the brand and language; be concrete (a place, a number, a name).")


def score_hook(text, lang="en"):
    text = (text or "").strip()
    if not text:
        return 0.0
    if english(lang):
        return float(_hook.run(text)[1])
    # language-neutral subset: length, concrete markers, front-loading, dealbreakers
    w = re.findall(r"\w+", text, flags=re.U)
    n = len(w)
    length = 100.0 if 3 <= n <= 9 else max(0.0, 100 - abs(n - 6) * 14)
    concrete = sum(bool(re.match(r"\d", x)) for x in w) + sum(x[:1].isupper() for x in w[1:])
    spec = 15.0 if not concrete else min(100.0, 45 + concrete * 30)
    flags = sum(bool(p.search(text)) for p in (re.compile(r"^#|\s#\w"), _hook.EMOJI_RE,
                                                re.compile(r"(?i)^\s*(salut|bonjour|coucou|hey|hello|salam)\b")))
    s = [length, spec]
    return max(0.0, statistics.mean(s) * 0.6 + min(s) * 0.4 - flags * 15)


def best_hook(cands, lang="en"):
    """cands: list of {spoken, on_screen} or strings. Returns (best_dict, scored_list)."""
    norm = []
    for c in cands or []:
        if isinstance(c, str):
            c = {"spoken": c, "on_screen": c}
        if isinstance(c, dict) and (c.get("on_screen") or c.get("spoken")):
            c = {"spoken": c.get("spoken") or c.get("on_screen"), "on_screen": c.get("on_screen") or c.get("spoken")}
            c["score"] = round((score_hook(c["spoken"], lang) + score_hook(c["on_screen"], lang)) / 2, 1)
            norm.append(c)
    norm.sort(key=lambda c: -c["score"])
    return (norm[0] if norm else None), norm
