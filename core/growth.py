"""Instagram organic-growth planner and first-party performance log.

Postiz currently exposes publishing in this app, not Instagram Insights. Metrics here
are therefore explicitly user-entered until an Insights-capable provider is configured.
"""
import json
import sqlite3
from datetime import date, timedelta
from flask import Blueprint, jsonify, render_template, request
from .config import DB_PATH, TIMEZONE
from zoneinfo import ZoneInfo

bp = Blueprint("growth", __name__)

PILLARS = [
    {"key":"discovery","name":"Discovery & shareability","share":40,"formats":["video","carousel"],
     "goal":"Earn shares and reach people who do not follow the account"},
    {"key":"search","name":"Instagram search","share":30,"formats":["carousel","image"],
     "goal":"Answer a specific search intent with clear keywords"},
    {"key":"emotion","name":"Moroccan stories & identity","share":20,"formats":["video","carousel"],
     "goal":"Create recognition, nostalgia and conversation"},
    {"key":"product","name":"Product proof","share":10,"formats":["product","poster"],
     "goal":"Show real products and how they fit into people's lives"},
]
KEYWORD_CLUSTERS = [
    {"name":"City map posters","intent":"commercial","terms":["poster carte Casablanca","carte de ville personnalisée Maroc","plan de ville Maroc","city map poster Morocco","poster plan Marrakech"]},
    {"name":"Personalised gifts","intent":"commercial","terms":["cadeau personnalisé Maroc","idée cadeau couple Maroc","cadeau crémaillère Maroc","cadeau anniversaire personnalisé","cadeau souvenir Maroc"]},
    {"name":"Moroccan places & identity","intent":"discovery","terms":["villes du Maroc","beaux endroits Maroc","Casablanca souvenirs","Marrakech lieux emblématiques","ville natale Maroc"]},
    {"name":"Running & race memories","intent":"community","terms":["poster parcours marathon","poster marathon Marrakech","cadeau coureur Maroc","carte parcours running","souvenir marathon"]},
    {"name":"Home decor","intent":"commercial","terms":["déco murale Maroc","poster mural Maroc","décoration salon Maroc","affiche minimaliste Maroc","wall art Morocco"]},
    {"name":"Love & meaningful places","intent":"emotional","terms":["carte cœur personnalisée","lieu de rencontre couple","cadeau Saint Valentin Maroc","carte étoilée personnalisée","poster couple Maroc"]},
]
WEEK_IDEAS = [
    ("discovery","video","3 détails de Casablanca que seuls les Casablancais reconnaissent","Casablanca, ville, lieux emblématiques","Share this with someone from Casa"),
    ("search","carousel","Comment choisir un poster carte de ville personnalisé ?","poster carte de ville, carte personnalisée Maroc","Save this guide"),
    ("discovery","video","Devine la ville marocaine à partir de sa silhouette","villes du Maroc, géographie","Send it to a friend"),
    ("emotion","carousel","La ville où tout a commencé : pourquoi certains lieux restent avec nous","souvenir, ville natale, Maroc","Tell us your city"),
    ("discovery","video","Un itinéraire de course qui mérite de rester au mur","parcours marathon, running Maroc","Share with a runner"),
    ("product","product","Un vrai aperçu d'un poster Noria dans un intérieur marocain","poster mural Maroc, décoration","Discover the design"),
    ("search","carousel","5 idées de cadeaux personnalisés fabriqués autour d'un lieu","cadeau personnalisé Maroc","Save for your next gift"),
]

def _db():
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    return c

def init():
    with _db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS growth_metrics (
          id INTEGER PRIMARY KEY AUTOINCREMENT, profile_id INTEGER NOT NULL, post_id INTEGER,
          post_date TEXT NOT NULL, topic TEXT NOT NULL DEFAULT '', format TEXT NOT NULL DEFAULT '',
          reach INTEGER NOT NULL DEFAULT 0, impressions INTEGER NOT NULL DEFAULT 0,
          likes INTEGER NOT NULL DEFAULT 0, comments INTEGER NOT NULL DEFAULT 0,
          saves INTEGER NOT NULL DEFAULT 0, shares INTEGER NOT NULL DEFAULT 0,
          profile_visits INTEGER NOT NULL DEFAULT 0, follows INTEGER NOT NULL DEFAULT 0,
          link_clicks INTEGER NOT NULL DEFAULT 0, notes TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_growth_profile_date ON growth_metrics(profile_id, post_date);
        """)

def weekly_plan(profile_id):
    today = date.today()
    monday = today - timedelta(days=today.weekday())
    plan = []
    for i, (pillar, fmt, topic, keywords, cta) in enumerate(WEEK_IDEAS):
        plan.append({"day": (monday + timedelta(days=i)).isoformat(), "weekday": (monday + timedelta(days=i)).strftime("%A"),
                     "pillar":pillar,"format":fmt,"topic":topic,"keywords":keywords,"cta":cta,
                     "objective":"non_follower_reach" if pillar=="discovery" else "search_discovery" if pillar=="search" else "community"})
    return {"week_start":monday.isoformat(),"profile_id":profile_id,"mix":{"discovery":43,"search":29,"emotion":14,"product":14},"items":plan}

def dashboard(profile_id):
    with _db() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM growth_metrics WHERE profile_id=? ORDER BY post_date DESC,id DESC LIMIT 100",(profile_id,))]
    totals = {k:sum(int(r.get(k) or 0) for r in rows) for k in ("reach","impressions","likes","comments","saves","shares","profile_visits","follows","link_clicks")}
    reach = totals["reach"]
    totals["share_rate"] = round(totals["shares"]/reach*100,2) if reach else 0
    totals["save_rate"] = round(totals["saves"]/reach*100,2) if reach else 0
    totals["follow_rate"] = round(totals["follows"]/reach*100,2) if reach else 0
    return {"metrics":rows,"totals":totals,"count":len(rows),"source":"manual","notice":"Instagram Insights are not connected through the current Postiz adapter. Enter results from Instagram Insights; no values are estimated."}

@bp.get("/growth")
def page():
    from flask import session, redirect, url_for
    from .config import APP_PASSWORD
    if APP_PASSWORD and not session.get("ok"): return redirect(url_for("login"))
    return render_template("growth.html")

@bp.get("/api/growth")
def get_growth():
    from flask import session
    from .config import APP_PASSWORD
    from . import db as appdb
    if APP_PASSWORD and not session.get("ok"): return jsonify(error="unauthorized"),401
    pid=request.args.get("profile",type=int)
    profiles=appdb.list_profiles()
    if not pid: pid=profiles[0]["id"] if profiles else 0
    return jsonify(plan=weekly_plan(pid),dashboard=dashboard(pid),pillars=PILLARS,keywords=KEYWORD_CLUSTERS,profiles=[{"id":p["id"],"name":p["name"]} for p in profiles])

@bp.post("/api/growth/metrics")
def save_metrics():
    from flask import session
    from .config import APP_PASSWORD
    if APP_PASSWORD and not session.get("ok"): return jsonify(error="unauthorized"),401
    d=request.get_json(silent=True) or {}
    required=("profile_id","post_date","topic")
    if any(not d.get(k) for k in required): return jsonify(error="profile_id, post_date and topic are required"),400
    numeric=("reach","impressions","likes","comments","saves","shares","profile_visits","follows","link_clicks")
    vals=[]
    for k in numeric:
        try: v=int(d.get(k) or 0)
        except (TypeError,ValueError): return jsonify(error=f"{k} must be a whole number"),400
        if v<0: return jsonify(error=f"{k} cannot be negative"),400
        vals.append(v)
    try: date.fromisoformat(d["post_date"])
    except ValueError: return jsonify(error="post_date must be YYYY-MM-DD"),400
    with _db() as c:
        c.execute("""INSERT INTO growth_metrics(profile_id,post_id,post_date,topic,format,reach,impressions,likes,comments,saves,shares,profile_visits,follows,link_clicks,notes)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",(int(d["profile_id"]),d.get("post_id") or None,d["post_date"],str(d["topic"])[:240],str(d.get("format") or "")[:30],*vals,str(d.get("notes") or "")[:1000]))
    return jsonify(ok=True)

@bp.delete("/api/growth/metrics/<int:mid>")
def delete_metrics(mid):
    from flask import session
    from .config import APP_PASSWORD
    if APP_PASSWORD and not session.get("ok"): return jsonify(error="unauthorized"),401
    with _db() as c: c.execute("DELETE FROM growth_metrics WHERE id=?",(mid,))
    return jsonify(ok=True)


def suggest_topic(profile, fmt=None):
    """Return a reach-first brief compatible with the scheduled content format."""
    today = date.today().weekday()
    if fmt == "poster":
        pillar, topic, keywords, cta = ("search", "Pourquoi une carte de ville marocaine est un souvenir qui a du sens",
                                       "poster carte de ville, carte personnalisée Maroc, ville natale", "Tell us which city feels like home")
    elif fmt == "product":
        pillar, topic, keywords, cta = ("product", "Mettre en scène un vrai poster de la collection dans un intérieur marocain",
                                        "poster mural Maroc, décoration murale, cadeau personnalisé", "Discover the real design")
    else:
        pillar, _, topic, keywords, cta = WEEK_IDEAS[today]
    return f"{topic}. Strategic pillar: {pillar}. Naturally include relevant search phrases where they fit: {keywords}. Prioritise a strong first-second hook and a reason to share with a non-follower. CTA intent: {cta}. Do not keyword-stuff."
