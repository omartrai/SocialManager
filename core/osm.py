"""OpenStreetMap data for map posters: Overpass fetch (cached on the volume), geocoding,
geometry assembly (roads by class, water, parks, sea from coastline), GPX and elevation."""
import gzip
import hashlib
import json
import logging
import math
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import requests
from shapely import contains_xy
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import linemerge, polygonize, unary_union

from . import config

log = logging.getLogger("studio")
UA = {"User-Agent": "SocialManager/1.0 (map posters; github.com/omartrai/SocialManager)"}
OVERPASS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]
CACHE = config.DATA_DIR / "osm"
CACHE.mkdir(parents=True, exist_ok=True)

# name: (lat, lon, radius_km, region)
MOROCCO = {
    "Casablanca": (33.5890, -7.6120, 4.5, "Casablanca-Settat"),
    "Rabat": (34.0170, -6.8320, 3.5, "Rabat-Salé-Kénitra"),
    "Marrakech": (31.6295, -7.9890, 3.5, "Marrakech-Safi"),
    "Fès": (34.0600, -4.9900, 3.0, "Fès-Meknès"),
    "Tanger": (35.7720, -5.8100, 3.5, "Tanger-Tétouan-Al Hoceïma"),
    "Agadir": (30.4150, -9.5900, 3.5, "Souss-Massa"),
    "Essaouira": (31.5110, -9.7650, 1.6, "Marrakech-Safi"),
    "Chefchaouen": (35.1700, -5.2650, 1.3, "Tanger-Tétouan-Al Hoceïma"),
    "Meknès": (33.8935, -5.5540, 3.0, "Fès-Meknès"),
    "Tétouan": (35.5760, -5.3700, 2.5, "Tanger-Tétouan-Al Hoceïma"),
    "Ouarzazate": (30.9250, -6.9050, 2.5, "Drâa-Tafilalet"),
    "Oujda": (34.6840, -1.9100, 3.0, "Oriental"),
    "El Jadida": (33.2420, -8.5100, 2.5, "Casablanca-Settat"),
    "Asilah": (35.4660, -6.0330, 1.2, "Tanger-Tétouan-Al Hoceïma"),
    "Dakhla": (23.7050, -15.9400, 3.0, "Dakhla-Oued Ed-Dahab"),
    "Ifrane": (33.5300, -5.1100, 1.5, "Fès-Meknès"),
    "Kénitra": (34.2600, -6.5800, 3.0, "Rabat-Salé-Kénitra"),
    "Safi": (32.2950, -9.2350, 2.5, "Marrakech-Safi"),
    "Taghazout": (30.5440, -9.7090, 1.2, "Souss-Massa"),
    "Mohammedia": (33.6900, -7.3900, 2.5, "Casablanca-Settat"),
    "Salé": (34.0400, -6.8000, 3.0, "Rabat-Salé-Kénitra"),
    "Al Hoceïma": (35.2450, -3.9300, 2.0, "Tanger-Tétouan-Al Hoceïma"),
    "Nador": (35.1700, -2.9300, 2.5, "Oriental"),
    "Laâyoune": (27.1500, -13.2000, 3.0, "Laâyoune-Sakia El Hamra"),
    "Errachidia": (31.9300, -4.4300, 2.5, "Drâa-Tafilalet"),
    "Beni Mellal": (32.3370, -6.3500, 2.5, "Béni Mellal-Khénifra"),
    "Larache": (35.1930, -6.1500, 1.8, "Tanger-Tétouan-Al Hoceïma"),
    "Azemmour": (33.2870, -8.3420, 1.3, "Casablanca-Settat"),
    "Tiznit": (29.6970, -9.7300, 1.5, "Souss-Massa"),
    "Taroudant": (30.4710, -8.8770, 1.5, "Souss-Massa"),
}

ROAD_CLASS = {
    "motorway": "major", "motorway_link": "major", "trunk": "major", "trunk_link": "major",
    "primary": "major", "primary_link": "major",
    "secondary": "minor_high", "secondary_link": "minor_high", "tertiary": "minor_high", "tertiary_link": "minor_high",
    "residential": "minor_mid", "unclassified": "minor_mid", "living_street": "minor_mid", "road": "minor_mid",
    "service": "minor_low", "pedestrian": "minor_low",
    "footway": "path", "path": "path", "steps": "path", "track": "path", "cycleway": "path", "bridleway": "path",
}


class OSMError(Exception):
    pass


# ---------------------------------------------------------------- projection
class Proj:
    """Local equirectangular projection in metres around a centre point."""

    def __init__(self, lat0, lon0):
        self.lat0, self.lon0 = lat0, lon0
        self.kx = 111320.0 * math.cos(math.radians(lat0))
        self.ky = 110540.0

    def xy(self, lat, lon):
        return ((lon - self.lon0) * self.kx, (lat - self.lat0) * self.ky)

    def bbox(self, half_w_m, half_h_m):
        """(south, west, north, east) in degrees."""
        dlat, dlon = half_h_m / self.ky, half_w_m / self.kx
        return (self.lat0 - dlat, self.lon0 - dlon, self.lat0 + dlat, self.lon0 + dlon)


# ---------------------------------------------------------------- geocoding
def find_place(name):
    """Returns dict(name, lat, lon, radius_km, region, country). Built-in Moroccan table first, then Nominatim."""
    key = (name or "").strip()
    for k, (lat, lon, r, region) in MOROCCO.items():
        if _norm(k) == _norm(key) or _norm(k) in _norm(key):
            return {"name": k, "lat": lat, "lon": lon, "radius_km": r, "region": region, "country": "Morocco"}
    r = requests.get("https://nominatim.openstreetmap.org/search", headers=UA, timeout=30,
                     params={"q": key, "format": "json", "limit": 1, "addressdetails": 1, "accept-language": "en"})
    if r.status_code != 200 or not r.json():
        raise OSMError(f"Place not found: {key}")
    d = r.json()[0]
    addr = d.get("address", {})
    bb = [float(x) for x in d.get("boundingbox", [0, 0, 0, 0])]
    span_km = max(abs(bb[1] - bb[0]) * 111, 1)
    return {"name": addr.get("city") or addr.get("town") or addr.get("village") or key, "lat": float(d["lat"]),
            "lon": float(d["lon"]), "radius_km": max(1.2, min(span_km / 3, 5)),
            "region": addr.get("state") or addr.get("region") or "", "country": addr.get("country") or ""}


def find_peak(name, query=None):
    """Peak / natural site in Morocco via Nominatim. Returns place dict (kind peak)."""
    q = (query or name).strip()
    for qq in (q, f"Jbel {q}", f"Jebel {q}"):
        r = requests.get("https://nominatim.openstreetmap.org/search", headers=UA, timeout=30,
                         params={"q": qq, "format": "json", "limit": 3, "countrycodes": "ma", "accept-language": "fr"})
        res = r.json() if r.status_code == 200 else []
        res = sorted(res, key=lambda d: d.get("type") != "peak")
        if res:
            d = res[0]
            return {"name": name, "lat": float(d["lat"]), "lon": float(d["lon"]), "radius_km": 3.5, "country": "Morocco"}
        time.sleep(1.1)  # Nominatim: max 1 request per second
    raise OSMError(f"Peak not found: {name}")


def _norm(s):
    import unicodedata

    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return "".join(ch for ch in s if ch.isalnum())


# ---------------------------------------------------------------- overpass
def _overpass(query, cache_key):
    path = CACHE / f"{cache_key}.json.gz"
    if path.exists() and path.stat().st_size > 100:
        with gzip.open(path, "rt") as f:
            return json.load(f)
    last = None
    for attempt in range(2):
        for url in OVERPASS:
            try:
                r = requests.post(url, data={"data": query}, headers=UA, timeout=240)
                if r.status_code == 200 and r.text.lstrip().startswith("{"):
                    data = r.json()
                    with gzip.open(path, "wt") as f:
                        json.dump(data, f)
                    return data
                last = f"{url} {r.status_code}: {r.text[:200]}"
            except requests.RequestException as e:
                last = f"{url}: {e}"
        time.sleep(5)
    raise OSMError(f"Overpass failed: {last}")


def fetch_area(lat, lon, half_w_m, half_h_m, detail=True):
    proj = Proj(lat, lon)
    s, w, n, e = proj.bbox(half_w_m * 1.05, half_h_m * 1.05)
    bb = f"{s:.5f},{w:.5f},{n:.5f},{e:.5f}"
    hw = "highway" if detail else 'highway"~"^(motorway|trunk|primary|secondary|tertiary|residential|unclassified|living_street|pedestrian|road)(_link)?$'
    q = f"""[out:json][timeout:200][maxsize:1073741824];
(
  way["{hw}"]({bb});
  way["railway"~"^(rail|light_rail|subway|tram)$"]({bb});
  way["natural"~"^(water|coastline|wood|scrub|beach|sand)$"]({bb});
  relation["natural"="water"]({bb});
  way["waterway"~"^(river|riverbank|canal|stream|dock)$"]({bb});
  way["landuse"~"^(reservoir|basin|grass|forest|meadow|cemetery|recreation_ground|orchard)$"]({bb});
  way["leisure"~"^(park|garden|golf_course|pitch|stadium|nature_reserve)$"]({bb});
  relation["leisure"~"^(park|golf_course)$"]({bb});
  relation["landuse"~"^(forest|reservoir)$"]({bb});
);
out geom qt;"""
    key = hashlib.sha1(q.encode()).hexdigest()[:20]
    return _overpass(q, key), proj, box(-half_w_m, -half_h_m, half_w_m, half_h_m)


# ---------------------------------------------------------------- geometry assembly
def _line(geom, proj):
    pts = [proj.xy(p["lat"], p["lon"]) for p in geom if p]
    return pts if len(pts) >= 2 else None


def _poly_from_way(pts):
    if len(pts) >= 4 and pts[0] == pts[-1]:
        try:
            p = Polygon(pts)
            return p if p.is_valid else p.buffer(0)
        except Exception:
            return None
    return None


def _relation_polys(el, proj):
    outers = [LineString(l) for m in el.get("members", []) if m.get("role") in ("outer", "") and m.get("geometry")
              for l in [_line(m["geometry"], proj)] if l]
    if not outers:
        return []
    merged = linemerge(outers)
    return [p for p in polygonize(merged) if p.area > 0]


def assemble(data, proj, frame):
    """Returns dict of projected geometry: roads{class:[pts]}, rail[pts], waterways[pts], water[Polygon],
    green[Polygon], sea[Polygon]."""
    out = {"roads": {k: [] for k in ("major", "minor_high", "minor_mid", "minor_low", "path")},
           "rail": [], "waterways": [], "water": [], "green": [], "sea": []}
    coast = []
    for el in data.get("elements", []):
        t = el.get("tags", {})
        if el["type"] == "relation":
            polys = _relation_polys(el, proj)
            if t.get("natural") == "water" or t.get("landuse") == "reservoir":
                out["water"] += polys
            else:
                out["green"] += polys
            continue
        pts = _line(el.get("geometry") or [], proj)
        if not pts:
            continue
        if "highway" in t:
            cls = ROAD_CLASS.get(t["highway"])
            if cls:
                out["roads"][cls].append(pts)
        elif "railway" in t:
            out["rail"].append(pts)
        elif t.get("natural") == "coastline":
            coast.append(pts)
        elif t.get("waterway") in ("riverbank", "dock") or t.get("natural") == "water" or \
                t.get("landuse") in ("reservoir", "basin"):
            p = _poly_from_way(pts)
            if p is not None:
                out["water"].append(p)
        elif "waterway" in t:
            out["waterways"].append((pts, t["waterway"]))
        elif t.get("natural") in ("beach", "sand"):
            p = _poly_from_way(pts)
            if p is not None:
                out["green"].append(("sand", p))
        else:
            p = _poly_from_way(pts)
            if p is not None:
                out["green"].append(p)
    out["green"] = [g if isinstance(g, tuple) else ("green", g) for g in out["green"]]
    if coast:
        out["sea"] = _sea_from_coastline(coast, frame, out["roads"])
    return out


def _sea_from_coastline(coast, frame, roads):
    """Split the frame by coastline ways; OSM draws coastlines with land on the left."""
    x0, y0, x1, y1 = frame.bounds
    big = box(x0 * 1.02, y0 * 1.02, x1 * 1.02, y1 * 1.02)
    ways = [LineString(c) for c in coast if len(c) >= 2]
    clipped = [w.intersection(big) for w in ways]
    try:
        pieces = list(polygonize(unary_union([big.exterior] + [c for c in clipped if not c.is_empty])))
    except Exception:
        return []
    if len(pieces) <= 1:
        return []
    import numpy as np

    rx = np.array([p[0] for l in roads.get("minor_mid", []) + roads.get("minor_high", []) + roads.get("major", []) for p in l[::3]])
    ry = np.array([p[1] for l in roads.get("minor_mid", []) + roads.get("minor_high", []) + roads.get("major", []) for p in l[::3]])
    sea = []
    for poly in pieces:
        if poly.area < big.area * 0.002:
            continue
        rp = poly.representative_point()
        # orientation test against the nearest coastline way
        nearest = min(ways, key=lambda w: w.distance(rp))
        d = nearest.project(rp)
        a = nearest.interpolate(max(d - 5, 0))
        b = nearest.interpolate(min(d + 5, nearest.length))
        cross = (b.x - a.x) * (rp.y - a.y) - (b.y - a.y) * (rp.x - a.x)
        is_sea = cross < 0  # right side of the way
        # sanity check with road density (land is full of roads)
        if len(rx):
            n = int(contains_xy(poly, rx, ry).sum())
            dens = n / max(poly.area / 1e6, 1e-6)
            if is_sea and dens > 60:
                is_sea = False
            elif not is_sea and dens < 1 and poly.area > big.area * 0.05:
                is_sea = True
        if is_sea:
            sea.append(poly.intersection(frame.buffer(1)))
    return [s for s in sea if not s.is_empty]


# ---------------------------------------------------------------- routes (GPX / OSM relations)
def parse_gpx(text):
    root = ET.fromstring(text)
    pts = []
    for el in root.iter():
        tag = el.tag.split("}")[-1]
        if tag in ("trkpt", "rtept"):
            ele = None
            for ch in el:
                if ch.tag.split("}")[-1] == "ele" and ch.text:
                    try:
                        ele = float(ch.text)
                    except ValueError:
                        pass
            pts.append([float(el.get("lat")), float(el.get("lon")), ele])
    if len(pts) < 2:
        raise OSMError("No track points found in GPX")
    return pts


def search_routes(name, bbox=(20.5, -17.5, 36.2, -0.9)):
    s, w, n, e = bbox
    safe = name.replace('"', "")
    q = f"""[out:json][timeout:60];
relation["route"~"^(hiking|foot|running|bicycle|mtb)$"]["name"~"{safe}",i]({s},{w},{n},{e});
out tags;"""
    data = _overpass(q, "search_" + hashlib.sha1(q.encode()).hexdigest()[:16])
    return [{"id": el["id"], "name": el.get("tags", {}).get("name", ""), "route": el.get("tags", {}).get("route", "")}
            for el in data.get("elements", [])][:20]


def fetch_relation(rel_id):
    q = f"[out:json][timeout:120];relation({int(rel_id)});out geom;"
    data = _overpass(q, f"rel_{int(rel_id)}")
    rels = [e for e in data.get("elements", []) if e["type"] == "relation"]
    if not rels:
        raise OSMError("Relation not found")
    lines = [LineString([(p["lon"], p["lat"]) for p in m["geometry"]]) for m in rels[0].get("members", [])
             if m.get("type") == "way" and m.get("geometry") and len(m["geometry"]) > 1]
    merged = linemerge(lines)
    geoms = [merged] if merged.geom_type == "LineString" else sorted(merged.geoms, key=lambda g: -g.length)
    # chain pieces greedily into one track
    track = list(geoms[0].coords)
    rest = list(geoms[1:])
    while rest:
        end = Point(track[-1])
        g = min(rest, key=lambda x: min(end.distance(Point(x.coords[0])), end.distance(Point(x.coords[-1]))))
        rest.remove(g)
        c = list(g.coords)
        if end.distance(Point(c[-1])) < end.distance(Point(c[0])):
            c.reverse()
        if end.distance(Point(c[0])) > 0.05:  # >~5km gap: stop
            break
        track += c
    pts = [[lat, lon, None] for lon, lat in track]
    return rels[0].get("tags", {}).get("name", f"OSM {rel_id}"), pts


def add_elevation(pts):
    """Fill missing elevation from OpenTopoData (SRTM 90m), sampled to <=100 points."""
    if all(p[2] is not None for p in pts):
        return pts
    step = max(1, len(pts) // 100)
    idx = list(range(0, len(pts), step))[:100]
    locs = "|".join(f"{pts[i][0]:.5f},{pts[i][1]:.5f}" for i in idx)
    try:
        r = requests.get("https://api.opentopodata.org/v1/srtm90m", params={"locations": locs}, headers=UA, timeout=40)
        res = r.json().get("results", []) if r.status_code == 200 else []
    except Exception:
        res = []
    if len(res) != len(idx):
        return pts
    ele = [x.get("elevation") for x in res]
    for k, i in enumerate(idx):
        j_end = idx[k + 1] if k + 1 < len(idx) else len(pts)
        for j in range(i, j_end):
            pts[j][2] = ele[k]
    return pts


def route_stats(pts):
    dist, gain = 0.0, 0.0
    for a, b in zip(pts, pts[1:]):
        dist += haversine(a[0], a[1], b[0], b[1])
    eles = [p[2] for p in pts if p[2] is not None]
    if len(eles) > 2:
        # light smoothing before summing climbs
        sm = [sum(eles[max(0, i - 2):i + 3]) / len(eles[max(0, i - 2):i + 3]) for i in range(len(eles))]
        gain = sum(max(0, b - a) for a, b in zip(sm, sm[1:]))
    return round(dist / 1000, 2), int(round(gain))


def haversine(lat1, lon1, lat2, lon2):
    r = 6371000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))
