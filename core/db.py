import json
import sqlite3
from datetime import datetime, timezone

from .config import DB_PATH, DEFAULT_AUTOPILOT, DEFAULT_BRAND, DEFAULT_PROMPTS

JSON_COLS = ("content", "media", "accounts", "options", "result", "warnings")
PROFILE_JSON = ("brand", "prompts", "accounts")


def utcnow():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def conn():
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    return c


def init():
    with conn() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE IF NOT EXISTS profiles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT, brand TEXT DEFAULT '{}', prompts TEXT DEFAULT '{}', accounts TEXT DEFAULT '[]',
                created_at TEXT, updated_at TEXT
            );
            CREATE TABLE IF NOT EXISTS posts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id INTEGER,
                created_at TEXT, updated_at TEXT,
                format TEXT, topic TEXT, status TEXT, source TEXT DEFAULT 'manual',
                content TEXT, caption TEXT, media TEXT DEFAULT '[]',
                accounts TEXT DEFAULT '[]', options TEXT DEFAULT '{}',
                scheduled_at TEXT, published_at TEXT,
                external_id TEXT, result TEXT, error TEXT, warnings TEXT DEFAULT '[]'
            );
            CREATE TABLE IF NOT EXISTS routes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT, kind TEXT, date TEXT, time TEXT, city TEXT,
                points TEXT, distance_km REAL, gain_m INTEGER, source TEXT, created_at TEXT
            );
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT, kind TEXT, description TEXT, file TEXT, uses INTEGER DEFAULT 0, created_at TEXT
            );
            CREATE TABLE IF NOT EXISTS mockups (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, file TEXT, uses INTEGER DEFAULT 0, created_at TEXT, preview TEXT, kind TEXT DEFAULT 'image');
            CREATE INDEX IF NOT EXISTS idx_posts_status ON posts(status, scheduled_at);
            """
        )
        cols = {r[1] for r in c.execute("PRAGMA table_info(mockups)").fetchall()}
        if "preview" not in cols:
            c.execute("ALTER TABLE mockups ADD COLUMN preview TEXT")
        if "kind" not in cols:
            c.execute("ALTER TABLE mockups ADD COLUMN kind TEXT DEFAULT 'image'")
        c.execute("UPDATE posts SET status='failed', error='Interrupted by restart during generation' WHERE status='generating'")
        c.execute("UPDATE posts SET status='failed', error='Interrupted during publishing - check Postiz before retrying' "
                  "WHERE status='publishing'")
        if not c.execute("SELECT 1 FROM profiles LIMIT 1").fetchone():
            now = utcnow()
            c.execute("INSERT INTO profiles(name,brand,prompts,accounts,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                      (DEFAULT_BRAND["name"], json.dumps(DEFAULT_BRAND), "{}", "[]", now, now))
    with conn() as c:
        _seed_noria(c)
        _seed_products(c)
        _revert_noria_look(c)
        _seed_events(c)
        _seed_mountains(c)


NORIA_BRAND = {
    "handle": "@noriaprints",
    "niche": "Personalised map posters: cities, marathons and trails",
    "description": "Noria (noriaprints.com) designs and prints personalised map posters of Moroccan and world cities, "
                   "race routes and hiking trails, in many colour themes, framed or unframed.",
    "audience": "People in Morocco and the diaspora, runners, hikers, couples and anyone decorating their home",
    "tone": "warm, proud, poetic but concise",
    "language": "French",
    "cta": "Crée le tien sur noriaprints.com",
    "hashtags": ["#noriaprints", "#mapposter", "#maroc", "#morocco", "#walldecor"],
}


def _seed_noria(c):
    """Fill the empty default 'Noria' profile once with Noria's brand basics."""
    for r in c.execute("SELECT id, name, brand FROM profiles").fetchall():
        b = json.loads(r["brand"] or "{}")
        if (r["name"] or "").lower().startswith("noria") and not b.get("niche"):
            b.update(NORIA_BRAND)
            c.execute("UPDATE profiles SET brand=? WHERE id=?", (json.dumps(b), r["id"]))


NORIA_LOOK = {  # from noriaprints.com (store CSS): sage hero, deep green ink/buttons, Fraunces + Plus Jakarta Sans
    "colors": {"bg": "#DFE6DF", "accent": "#1F3B33", "text": "#1F3B33"},
    "font": "noria",
}


PREVIOUS_LOOK = {"colors": {"bg": "#10202E", "accent": "#E8B04B", "text": "#FFFFFF"}, "font": "montserrat"}


def _revert_noria_look(c):
    """Owner chose to keep the previous navy/gold Montserrat look."""
    if c.execute("SELECT 1 FROM settings WHERE key='noria_look_reverted'").fetchone():
        return
    for r in c.execute("SELECT id, name, brand FROM profiles").fetchall():
        b = json.loads(r["brand"] or "{}")
        if (r["name"] or "").lower().startswith("noria") and b.get("font") == "noria":
            b.update(PREVIOUS_LOOK)
            c.execute("UPDATE profiles SET brand=? WHERE id=?", (json.dumps(b), r["id"]))
    c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('noria_look_reverted','true')")


def _apply_noria_look(c):  # kept for reference; no longer called
    if c.execute("SELECT 1 FROM settings WHERE key='noria_look_applied'").fetchone():
        return
    for r in c.execute("SELECT id, name, brand FROM profiles").fetchall():
        if (r["name"] or "").lower().startswith("noria"):
            b = json.loads(r["brand"] or "{}")
            b.update(NORIA_LOOK)
            c.execute("UPDATE profiles SET brand=? WHERE id=?", (json.dumps(b), r["id"]))
    c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('noria_look_applied','true')")


NORIA_EVENTS = [
    "Marathon International de Marrakech | Marrakech | 31 janvier 2027 | 42,2 km, 21,1 km | https://www.marathon-marrakech.com/",
    "Marathon Spirituel de Fès | Fès | 28 mars 2027 | 42,2 km, 21,1 km, 10 km | ",
    "Marathon International de Rabat | Rabat | Avril / Mai (éd. 2026 : 10 mai) | 42,2 km, 21,1 km, 10 km | https://moov.ma/events",
    "Casablanca Marathon | Casablanca | Fin octobre (éd. 2026 : 25 oct.) | 42,2 km, 21,1 km, relais | ",
    "Agadir Green Marathon | Agadir | Automne (selon éditions) | 42,2 km, 21,1 km, mini-marathon | ",
    "Marathon International de Tanger | Tanger | Automne (selon éditions) | 42,2 km, 21,1 km, 10 km | ",
]


VALENTINE = "Saint-Valentin | | 14 février | Cadeau couple : carte du lieu de rencontre, ciel étoilé, carte cœur | | love"


NORIA_PEAKS = [
    "Toubkal | 4 167 m | Haut-Atlas | 31.0597,-7.9150",
    "Ouanoukrim | 4 089 m | Haut-Atlas (Toubkal) | Ouanoukrim",
    "Ighil M'Goun | 4 071 m | Haut-Atlas central | Ighil Mgoun",
    "Afella | 4 043 m | Haut-Atlas (Toubkal) | Afella",
    "Akioud | 4 030 m | Haut-Atlas (Toubkal) | Akioud",
    "Aksoual | 3 910 m | Haut-Atlas | Aksoual",
    "Tignousti | 3 819 m | Haut-Atlas central | Tignousti",
    "Jbel Ayachi | 3 757 m | Haut-Atlas oriental · Midelt | Ayachi",
    "Azourki | 3 690 m | Haut-Atlas central | Azourki",
    "Anrhomer | 3 609 m | Haut-Atlas | Anrhomer",
    "Bou Naceur | 3 356 m | Moyen-Atlas | Bou Naceur",
    "Bou Iblane | 3 192 m | Moyen-Atlas | Bou Iblane",
    "Jbel Hebri | 2 104 m | Moyen-Atlas · Ifrane | Hebri",
    "Michlifen | 2 036 m | Moyen-Atlas · Ifrane | Michlifen",
    "Tidirhine | 2 456 m | Rif | Tidirhine",
    "Jbel Lakraa | 2 159 m | Rif · Talassemtane | Lakraa",
    "Jbel Tisouka | 2 122 m | Rif · Chefchaouen | Tisouka",
    "Jebel Musa | 851 m | Rif · Détroit de Gibraltar | Jebel Musa",
    "Siroua | 3 305 m | Anti-Atlas | Siroua",
    "Amalou n'Mansour | 2 712 m | Jbel Saghro | Amalou n'Mansour",
    "Jbel El Kest | 2 359 m | Anti-Atlas · Tafraoute | El Kest",
]
NORIA_TRAILS = [
    "Ascension du Toubkal via Imlil (~33 km A/R, 2 jours)", "Tour du Toubkal (circuit)",
    "Traversée du M'Goun / Vallée des Aït Bouguemez", "Oukaïmeden – Ourika / plateau du Yagour",
    "Monkey Fingers, Gorges du Dadès", "Boucle des nomades, Gorges du Todra", "Vallée de l'Ounila / Aït Ben Haddou",
    "Sentier des singes d'Ifrane (7,7 km)", "Lac Aguelmame Sidi Ali", "Cascades d'Ouzoud",
    "Akchour – Pont de Dieu (14,5 km)", "Chefchaouen – Azilane – Afeska", "Point de vue du Jebel El Kelaa (Chefchaouen)",
    "Traversée du Jbel Saghro", "Tafraoute – Vallée des Ameln", "Paradise Valley, Agadir (4 km)",
]
TRAIL_EVENTS = [
    "Ultra Trail Atlas Toubkal (UTAT) | Oukaïmeden | Automne (selon éditions) | trail, ultra | ",
    "Trans Atlas Marathon | Haut-Atlas | Printemps (selon éditions) | trail par étapes | ",
    "Eco Trail Dakhla | Dakhla | Selon éditions | trail | ",
    "Tafraoute Trail | Tafraoute | Selon éditions | trail | ",
]


def _seed_mountains(c):
    if c.execute("SELECT 1 FROM settings WHERE key='mountains_seeded'").fetchone():
        return
    for r in c.execute("SELECT id, name, brand FROM profiles").fetchall():
        if (r["name"] or "").lower().startswith("noria"):
            b = json.loads(r["brand"] or "{}")
            b.setdefault("peaks", NORIA_PEAKS)
            b.setdefault("trails", NORIA_TRAILS)
            evs = b.get("events") or []
            b["events"] = evs + [e for e in TRAIL_EVENTS if e.split("|")[0].strip().lower() not in " ".join(evs).lower()]
            c.execute("UPDATE profiles SET brand=? WHERE id=?", (json.dumps(b), r["id"]))
    c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('mountains_seeded','true')")


def _seed_events(c):
    if not c.execute("SELECT 1 FROM settings WHERE key='valentine_seeded'").fetchone():
        for r in c.execute("SELECT id, name, brand FROM profiles").fetchall():
            if (r["name"] or "").lower().startswith("noria"):
                b = json.loads(r["brand"] or "{}")
                evs = b.get("events") or list(NORIA_EVENTS)
                if not any("valentin" in e.lower() for e in evs):
                    b["events"] = evs + [VALENTINE]
                    c.execute("UPDATE profiles SET brand=? WHERE id=?", (json.dumps(b), r["id"]))
        c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('valentine_seeded','true')")
    if c.execute("SELECT 1 FROM settings WHERE key='events_seeded'").fetchone():
        return
    for r in c.execute("SELECT id, name, brand FROM profiles").fetchall():
        if (r["name"] or "").lower().startswith("noria"):
            b = json.loads(r["brand"] or "{}")
            if not b.get("events"):
                b["events"] = NORIA_EVENTS
                c.execute("UPDATE profiles SET brand=? WHERE id=?", (json.dumps(b), r["id"]))
    c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('events_seeded','true')")


def _seed_products(c):
    """First start: copy the bundled example products (assets/products) into the library on the volume."""
    import shutil

    from .config import PRODUCTS_DIR, ROOT

    if c.execute("SELECT 1 FROM products LIMIT 1").fetchone() or c.execute(
            "SELECT 1 FROM settings WHERE key='products_seeded'").fetchone():
        return
    src = ROOT / "assets" / "products"
    meta = json.loads((src / "products.json").read_text()) if (src / "products.json").exists() else []
    for m in meta:
        if (src / m["file"]).exists():
            shutil.copy(src / m["file"], PRODUCTS_DIR / m["file"])
            c.execute("INSERT INTO products(name,kind,description,file,created_at) VALUES(?,?,?,?,?)",
                      (m["name"], m["kind"], m["description"], m["file"], utcnow()))
    c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('products_seeded','true')")
    # Noria promotes its real products by default
    for r in c.execute("SELECT id, name, brand FROM profiles").fetchall():
        if (r["name"] or "").lower().startswith("noria"):
            b = json.loads(r["brand"] or "{}")
            b["default_format"] = "product"
            c.execute("UPDATE profiles SET brand=? WHERE id=?", (json.dumps(b), r["id"]))


# ---------------------------------------------------------------- products
def list_products():
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM products ORDER BY id").fetchall()]


def get_product(pid):
    with conn() as c:
        r = c.execute("SELECT * FROM products WHERE id=?", (pid,)).fetchone()
    return dict(r) if r else None


def add_product(name, kind, description, file):
    with conn() as c:
        return c.execute("INSERT INTO products(name,kind,description,file,created_at) VALUES(?,?,?,?,?)",
                         (name, kind, description, file, utcnow())).lastrowid


def update_product(pid, **f):
    f = {k: v for k, v in f.items() if k in ("name", "kind", "description")}
    if f:
        with conn() as c:
            c.execute(f"UPDATE products SET {','.join(f'{k}=?' for k in f)} WHERE id=?", (*f.values(), pid))


def use_product(pid):
    with conn() as c:
        c.execute("UPDATE products SET uses=uses+1 WHERE id=?", (pid,))


def delete_product(pid):
    with conn() as c:
        c.execute("DELETE FROM products WHERE id=?", (pid,))


# ---------------------------------------------------------------- mockup library
def list_mockups():
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM mockups ORDER BY id").fetchall()]

def add_mockup(name, file, preview=None, kind="image"):
    with conn() as c:
        return c.execute("INSERT INTO mockups(name,file,created_at,preview,kind) VALUES(?,?,?,?,?)",
                         (name, file, utcnow(), preview, kind)).lastrowid

def use_mockup(mid):
    with conn() as c:
        c.execute("UPDATE mockups SET uses=uses+1 WHERE id=?", (mid,))

def delete_mockup(mid):
    with conn() as c:
        c.execute("DELETE FROM mockups WHERE id=?", (mid,))

# ---------------------------------------------------------------- routes
def list_routes(with_points=False):
    with conn() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM routes ORDER BY id DESC").fetchall()]
    for r in rows:
        pts = json.loads(r["points"] or "[]")
        r["n_points"] = len(pts)
        r["has_elevation"] = any(p[2] is not None for p in pts)
        if with_points:
            r["points"] = pts
        else:
            r.pop("points", None)
    return rows


def get_route(rid):
    with conn() as c:
        r = c.execute("SELECT * FROM routes WHERE id=?", (rid,)).fetchone()
    if not r:
        return None
    r = dict(r)
    r["points"] = json.loads(r["points"] or "[]")
    return r


def add_route(**f):
    f["created_at"] = utcnow()
    f["points"] = json.dumps(f["points"])
    with conn() as c:
        return c.execute(f"INSERT INTO routes({','.join(f)}) VALUES({','.join('?' * len(f))})", tuple(f.values())).lastrowid


def update_route(rid, **f):
    f = {k: v for k, v in f.items() if k in ("name", "kind", "date", "time", "city")}
    if f:
        with conn() as c:
            c.execute(f"UPDATE routes SET {','.join(f'{k}=?' for k in f)} WHERE id=?", (*f.values(), rid))


def delete_route(rid):
    with conn() as c:
        c.execute("DELETE FROM routes WHERE id=?", (rid,))


# ---------------------------------------------------------------- settings
def get_setting(key, default=None):
    with conn() as c:
        row = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return default if row is None else json.loads(row["value"])


def set_setting(key, value):
    with conn() as c:
        c.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                  (key, json.dumps(value)))


def recent_picks(key):
    return (get_setting("recent_picks", {}) or {}).get(key, [])


def push_pick(key, value, keep=12):
    rp = get_setting("recent_picks", {}) or {}
    lst = [v for v in rp.get(key, []) if v != value] + [value]
    rp[key] = lst[-keep:]
    set_setting("recent_picks", rp)


def autopilot():
    a = dict(DEFAULT_AUTOPILOT)
    a.update(get_setting("autopilot", {}) or {})
    return a


# ---------------------------------------------------------------- profiles
def _profile(r):
    if r is None:
        return None
    p = dict(r)
    for k in PROFILE_JSON:
        p[k] = json.loads(p[k] or ("[]" if k == "accounts" else "{}"))
    brand = {**DEFAULT_BRAND, **p["brand"]}
    brand["colors"] = {**DEFAULT_BRAND["colors"], **(p["brand"].get("colors") or {})}
    brand["name"] = p["name"] or brand["name"]
    p["brand"] = brand
    # prompts: only overrides are stored; "effective" merges defaults
    p["prompts_effective"] = {**DEFAULT_PROMPTS, **{k: v for k, v in p["prompts"].items() if v and v.strip()}}
    return p


def list_profiles():
    with conn() as c:
        return [_profile(r) for r in c.execute("SELECT * FROM profiles ORDER BY id").fetchall()]


def get_profile(pid):
    with conn() as c:
        return _profile(c.execute("SELECT * FROM profiles WHERE id=?", (pid,)).fetchone())


def save_profile(pid, name=None, brand=None, prompts=None, accounts=None):
    now = utcnow()
    with conn() as c:
        if pid is None:
            cur = c.execute("INSERT INTO profiles(name,brand,prompts,accounts,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                            (name or "New profile", json.dumps(brand or DEFAULT_BRAND), json.dumps(prompts or {}),
                             json.dumps(accounts or []), now, now))
            return cur.lastrowid
        fields = {"updated_at": now}
        if name is not None:
            fields["name"] = name
        if brand is not None:
            fields["brand"] = json.dumps(brand)
        if prompts is not None:
            # store only what differs from defaults, so default improvements still flow in
            fields["prompts"] = json.dumps({k: v for k, v in prompts.items()
                                            if k in DEFAULT_PROMPTS and v and v.strip() != DEFAULT_PROMPTS[k].strip()})
        if accounts is not None:
            fields["accounts"] = json.dumps(accounts)
        c.execute(f"UPDATE profiles SET {','.join(f'{k}=?' for k in fields)} WHERE id=?", (*fields.values(), pid))
        return pid


def delete_profile(pid):
    with conn() as c:
        c.execute("DELETE FROM profiles WHERE id=?", (pid,))


# ---------------------------------------------------------------- posts
def _row(r):
    if r is None:
        return None
    d = dict(r)
    for k in JSON_COLS:
        if d.get(k):
            try:
                d[k] = json.loads(d[k])
            except Exception:
                pass
    d["warnings"] = d.get("warnings") or []
    return d


def _ser(fields):
    for k in JSON_COLS:
        if k in fields and fields[k] is not None and not isinstance(fields[k], str):
            fields[k] = json.dumps(fields[k])
    return fields


def insert_post(**fields):
    fields.setdefault("created_at", utcnow())
    fields["updated_at"] = utcnow()
    _ser(fields)
    with conn() as c:
        cur = c.execute(f"INSERT INTO posts({','.join(fields)}) VALUES({','.join('?' * len(fields))})", tuple(fields.values()))
        return cur.lastrowid


def update_post(pid, **fields):
    fields["updated_at"] = utcnow()
    _ser(fields)
    with conn() as c:
        c.execute(f"UPDATE posts SET {','.join(f'{k}=?' for k in fields)} WHERE id=?", (*fields.values(), pid))


def claim_post(pid, from_status, to_status):
    with conn() as c:
        return c.execute("UPDATE posts SET status=?, updated_at=? WHERE id=? AND status=?",
                         (to_status, utcnow(), pid, from_status)).rowcount == 1


def get_post(pid):
    with conn() as c:
        return _row(c.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone())


def list_posts(status=None, profile_id=None, limit=200):
    q, args = "SELECT * FROM posts WHERE 1=1", []
    if status:
        st = status.split(",")
        q += f" AND status IN ({','.join('?' * len(st))})"
        args += st
    if profile_id:
        q += " AND profile_id=?"
        args.append(profile_id)
    q += " ORDER BY COALESCE(scheduled_at, created_at) DESC LIMIT ?" if status else " ORDER BY id DESC LIMIT ?"
    with conn() as c:
        return [_row(r) for r in c.execute(q, (*args, limit)).fetchall()]


def due_posts(now_iso):
    with conn() as c:
        return [r["id"] for r in c.execute(
            "SELECT id FROM posts WHERE status='scheduled' AND scheduled_at IS NOT NULL AND scheduled_at<=? ORDER BY scheduled_at",
            (now_iso,)).fetchall()]


def recent_topics(profile_id, n=25):
    with conn() as c:
        rows = c.execute("SELECT topic FROM posts WHERE profile_id=? AND topic!='' ORDER BY id DESC LIMIT ?",
                         (profile_id, n)).fetchall()
    return [r["topic"] for r in rows]


def delete_post(pid):
    with conn() as c:
        c.execute("DELETE FROM posts WHERE id=?", (pid,))
