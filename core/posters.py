"""Map poster layouts (city + route) in the style of Noria prints, and framed room mockups."""
import math
import random

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

from . import maprender, osm
from . import i18n
from .render import ARABIC_FONTS, arabic_font, font, rgb

AR_STYLE = {"name": "elmessiri"}  # Arabic font for the poster being drawn (set by make_poster)

LAYOUTS = {
    "classic": "Full-bleed map, title over a soft fade (minimal line map)",
    "band": "Map with a paper band underneath: spaced title, country, coordinates",
    "band_bold": "Map with a solid colour band: huge condensed title, region, coordinates, globe",
    "label": "Full-bleed map with a centred label card",
    "framed": "Map block on paper, big city name under it with colour swatches",
    "circle": "Round map on a solid background, title and date on top, stats at the bottom",
    "race": "Race/trail sheet: route on a light map, elevation profile and 4 stats",
    "heart": "City map cut in a heart shape with a red heart pin, spaced title and a love tagline (couples, gifts)",
}
ROUTE_LAYOUTS = ("race", "circle", "framed", "band")
CITY_LAYOUTS = ("classic", "band", "band_bold", "label", "framed", "circle", "heart")
AI_ROOMS = [
    "bright Scandinavian living room, warm white plaster wall, light oak floor, soft afternoon sunlight with leaf shadows",
    "Moroccan riad interior, tadelakt lime-plaster wall in warm sand tone, zellige-tiled floor, soft daylight",
    "minimalist loft, light grey concrete wall, pale wooden floor, diffused window light",
    "cosy bedroom, beige linen-textured wall, herringbone oak floor, a small plant at the edge, golden hour light",
    "modern hallway, off-white wall with subtle texture, terracotta tiled floor, natural light",
]
SCENES = {
    "sunlit": "Warm white wall with soft window light and leaf shadows, oak frame, light wood floor",
    "tiles": "White vertical tile wall, walnut frame, terracotta floor",
    "concrete": "Grey concrete wall, black frame with white mat, whitewashed planks",
    "gallery": "Plain light wall, thin black frame with white mat, oak floor",
    "ai_room": "AI-generated photo of a real interior (needs an image AI); poster framed in front of it",
}
W, H = 1800, 2400  # poster render size (3:4)


# ---------------------------------------------------------------- helpers
def spaced(draw, xy, text, f, fill, spacing=0.3, anchor="l"):
    """Draw letter-spaced text. anchor: l | c | r on x. Returns width."""
    if i18n.has_arabic(text):  # Arabic: shaped as a whole word, right-to-left, no letter spacing
        af = arabic_font(f.size * 1.05, AR_STYLE["name"])
        total = draw.textlength(text, font=af, direction="rtl")
        x, y = xy
        x -= total / 2 if anchor == "c" else total if anchor == "r" else 0
        draw.text((x, y - f.size * 0.25), text, font=af, fill=fill, direction="rtl")
        return total
    sp = f.size * spacing
    widths = [draw.textlength(ch, font=f) for ch in text]
    total = sum(widths) + sp * (len(text) - 1)
    x, y = xy
    if anchor == "c":
        x -= total / 2
    elif anchor == "r":
        x -= total
    for ch, w in zip(text, widths):
        draw.text((x, y), ch, font=f, fill=fill)
        x += w + sp
    return total


def txt(draw, xy, text, f, fill):
    """draw.text that also renders Arabic (shaped, right-to-left)."""
    if i18n.has_arabic(text):
        return spaced(draw, xy, text, f, fill, 0)
    draw.text(xy, text, font=f, fill=fill)
    return draw.textlength(text, font=f)


def fit_spaced(draw, text, family, weight, max_w, start, spacing=0.3, role="title"):
    size = start
    if i18n.has_arabic(text):
        while size > 20 and draw.textlength(text, font=arabic_font(size * 1.05, AR_STYLE["name"]), direction="rtl") > max_w:
            size -= 4
        return font(family, size, weight, role)
    while size > 20:
        f = font(family, size, weight, role)
        w = sum(draw.textlength(ch, font=f) for ch in text) + f.size * spacing * (len(text) - 1)
        if w <= max_w:
            return f
        size -= 4
    return font(family, 20, weight, role)


def coords_text(lat, lon):
    return f"{abs(lat):.4f}° {'N' if lat >= 0 else 'S'} / {abs(lon):.4f}° {'E' if lon >= 0 else 'W'}"


def darken(hex_, k=0.75):
    r, g, b = rgb(hex_)[:3]
    return (int(r * k), int(g * k), int(b * k))


# ---------------------------------------------------------------- subject -> geometry
class MapSource:
    """Fetches OSM once for a subject and renders any area aspect from it."""

    def __init__(self, subject):
        self.s = subject
        if subject["kind"] == "route":
            pts = subject["route"]["points"]
            lats = [p[0] for p in pts]
            lons = [p[1] for p in pts]
            self.lat0 = (min(lats) + max(lats)) / 2
            self.lon0 = (min(lons) + max(lons)) / 2
            self.proj = osm.Proj(self.lat0, self.lon0)
            self.route_xy = [self.proj.xy(p[0], p[1]) for p in pts]
            xs = [p[0] for p in self.route_xy]
            ys = [p[1] for p in self.route_xy]
            self.hw = max(max(xs), -min(xs), 300) * 1.18
            self.hh = max(max(ys), -min(ys), 300) * 1.18
            fw, fh = max(self.hw, self.hh), max(self.hh, self.hw / 0.75)
            detail = max(fw, fh) < 9000
        else:
            self.lat0, self.lon0 = subject["lat"], subject["lon"]
            self.proj = osm.Proj(self.lat0, self.lon0)
            self.route_xy = None
            r = subject["radius_km"] * 1000
            self.hw, self.hh = r, r
            fw, fh = r, r * 1.42
            detail = r <= 3200 or subject["kind"] == "peak"  # peaks: keep footpaths (the trails)
        data, proj, frame = osm.fetch_area(self.lat0, self.lon0, fw, fh, detail=detail)
        self.geo = osm.assemble(data, proj, frame)
        self.geo["dem"] = None
        if subject["kind"] == "peak" or (subject["kind"] == "route" and subject["route"].get("kind") == "trail"):
            from . import dem

            self.geo["dem"] = dem.grid(proj, fw, fh)
            if self.geo["dem"] is not None and subject["kind"] == "peak":
                self.geo["peak_xy"] = (0.0, 0.0)

    def extent(self, aspect):
        """aspect = w/h of the map area."""
        if self.route_xy:
            hh = max(self.hh, self.hw / aspect)
            hw = hh * aspect
        else:
            hw = self.hw
            hh = hw / aspect
        return (-hw, hw, -hh, hh)

    def render(self, th, w, h, faded=False, route_col=None, width_scale=1.0):
        return maprender.render(self.geo, self.extent(w / h), th, w, h, route_xy=self.route_xy,
                                route_col=route_col, faded=faded, width_scale=width_scale)


# ---------------------------------------------------------------- layouts
def _meta(s):
    title = (s.get("title") or s.get("name") or "").upper()
    lang = i18n.resolve(s.get("lang") or "en", s.get("name") or s.get("title") or "")
    country = (i18n.COUNTRY["fr" if lang == "fr" else "en"] if s.get("lang") else (s.get("country") or "Morocco")).upper()
    region = s.get("region") or ""
    ar = i18n.arabic(s.get("name") or s.get("title") or "")
    if lang == "ar_sub":  # MARRAKECH / مراكش · المغرب
        country = f"{ar} · {i18n.COUNTRY['ar']}"
    elif lang == "ar_title":  # مراكش / MARRAKECH · MAROC
        title, country = ar, f"{title} · {i18n.COUNTRY['fr'].upper()}"
    if s.get("kind") == "peak" and region and lang != "ar_sub":  # "4 167 M · HAUT-ATLAS · MOROCCO" under the title
        country, region = f"{region} · {country.title()}".upper(), ""
    return title, country, region, coords_text(s["lat"], s["lon"])


def lay_classic(src, th, s, fam):
    m, ui = th["map"], th["ui"]
    img = src.render(th, W, H)
    fade = Image.linear_gradient("L").resize((W, H)).point(lambda v: 0 if v < 150 else min(255, int((v - 150) * 2.9)))
    img = Image.composite(Image.new("RGB", (W, H), m["land"]), img, fade)
    d = ImageDraw.Draw(img)
    title, country, _, coords = _meta(s)
    f = fit_spaced(d, title, fam, 600, W * 0.8, 150, 0.32)
    spaced(d, (W / 2, H * 0.80), title, f, ui["text"], 0.32, "c")
    y = H * 0.80 + f.size * 1.25
    d.line((W / 2 - 90, y, W / 2 + 90, y), fill=ui["text"], width=3)
    spaced(d, (W / 2, y + 28), country, font(fam, 40, 500, "body"), ui["text"], 0.4, "c")
    spaced(d, (W / 2, y + 92), coords, font(fam, 30, 400, "body"), ui["text"], 0.12, "c")
    return img


def lay_band(src, th, s, fam):
    m, ui = th["map"], th["ui"]
    img = Image.new("RGB", (W, H), ui["bg"])
    mh = int(H * 0.80)
    img.paste(src.render(th, W, mh), (0, 0))
    d = ImageDraw.Draw(img)
    d.rectangle((0, mh, W, mh + 10), fill=ui["text"])
    title, country, _, coords = _meta(s)
    f = fit_spaced(d, title, fam, 700, W * 0.8, 120, 0.3)
    x = W * 0.07
    spaced(d, (x, mh + 90), title, f, ui["text"], 0.3)
    spaced(d, (x, mh + 110 + f.size * 1.2), country, font(fam, 38, 500, "body"), ui["text"], 0.25)
    spaced(d, (x, mh + 180 + f.size * 1.2), coords, font(fam, 30, 400, "body"), ui["text"], 0.1)
    return img


def _globe(d, cx, cy, r, lat, lon, col, bg):
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=bg, outline=col, width=4)
    for k in (-60, -30, 0, 30, 60):  # parallels (orthographic, centred on lat 15)
        yy = cy - r * math.sin(math.radians(k - 15)) * 0.98
        hw = r * math.cos(math.radians(k - 15))
        d.line((cx - hw, yy, cx + hw, yy), fill=col, width=2)
    for k in (-60, -30, 0, 30, 60):  # meridians
        rx = abs(r * math.sin(math.radians(k)))
        d.ellipse((cx - rx, cy - r, cx + rx, cy + r), outline=col, width=2)
    y = cy - r * math.sin(math.radians(lat - 15))
    x = cx + r * math.sin(math.radians(lon - lon)) * 0.0
    d.ellipse((x - r * 0.12, y - r * 0.12, x + r * 0.12, y + r * 0.12), fill=col)


def lay_band_bold(src, th, s, fam):
    m, ui = th["map"], th["ui"]
    band = m["land"] if maprender.is_dark(m["land"]) else ui["text"]
    if maprender.is_dark(band):
        fg = next((c for c in (ui["bg"], ui["text"]) if not maprender.is_dark(c)), "#F4F1EA")
    else:
        fg = ui["text"] if maprender.is_dark(ui["text"]) else "#111111"
    img = Image.new("RGB", (W, H), band)
    mh = int(H * 0.78)
    img.paste(src.render(th, W, mh), (0, 0))
    d = ImageDraw.Draw(img)
    title, country, region, coords = _meta(s)
    x = W * 0.06
    d.line((x, mh + 70, W - x, mh + 70), fill=fg, width=2)
    small = font(fam, 30, 500, "body")
    txt(d, (x, mh + 90), f"{region} · {country.title()}" if region else country.title(), small, fg)
    d.text((W - x - d.textlength(coords, font=small), mh + 90), coords, font=small, fill=fg)
    f = fit_spaced(d, title, "anton", 400, W * 0.66, 230, 0.02)
    spaced(d, (x, H - 100 - f.size * 1.15), title, f, fg, 0.02)
    _globe(d, W - x - 110, H - 100 - f.size * 0.55, 105, s["lat"], s["lon"], fg, band)
    return img


def lay_label(src, th, s, fam):
    m, ui = th["map"], th["ui"]
    img = src.render(th, W, H)
    d = ImageDraw.Draw(img)
    title, country, _, coords = _meta(s)
    bw, bh = int(W * 0.44), 330
    x0, y0 = (W - bw) // 2, int(H * 0.83) - bh // 2
    card = ui["bg"] if not maprender.is_dark(ui["bg"]) else "#FFFFFF"
    d.rectangle((x0, y0, x0 + bw, y0 + bh), fill=card)
    tc = ui["text"] if not maprender.is_dark(ui["bg"]) else "#111111"
    f = fit_spaced(d, title, fam, 700, bw * 0.86, 90, 0.35)
    spaced(d, (W / 2, y0 + 70), title, f, tc, 0.35, "c")
    spaced(d, (W / 2, y0 + 90 + f.size * 1.2), country, font(fam, 28, 500, "body"), tc, 0.2, "c")
    spaced(d, (W / 2, y0 + 150 + f.size * 1.2), coords, font(fam, 24, 400, "body"), tc, 0.08, "c")
    return img


def lay_framed(src, th, s, fam):
    m, ui = th["map"], th["ui"]
    land_light = not maprender.is_dark(m["land"]) and sum(rgb(m["land"])[:3]) > 600
    paper = "#FFFFFF" if land_light and ui["bg"] == m["land"] else ("#F1ECE2" if ui["bg"] == m["land"] else ui["bg"])
    if maprender.is_dark(paper):
        paper = "#F1ECE2"
    ink = ui["text"] if land_light else darken(m["land"], 0.62)
    img = Image.new("RGB", (W, H), paper)
    mx, my = int(W * 0.09), int(H * 0.08)
    mw, mh = W - 2 * mx, int(H * 0.64)
    img.paste(src.render(th, mw, mh), (mx, my))
    d = ImageDraw.Draw(img)
    title, country, _, _ = _meta(s)
    y = my + mh + 110
    txt(d, (mx, y), country if i18n.has_arabic(country) else country.title(), font(fam, 44, 700, "body"), ink)
    name = s.get("title") or s.get("name") or ""
    if i18n.has_arabic(title):
        name = title
    f = font(fam, 260, 700)
    while d.textlength(name, font=f) > mw and f.size > 80:
        f = font(fam, f.size - 10, 700)
    if i18n.has_arabic(name):
        spaced(d, (mx, y + 60), name, fit_spaced(d, name, fam, 700, mw, 220, 0), ink, 0)
    else:
        d.text((mx - 8, y + 60), name, font=f, fill=ink)
    bx = mx + mw - 4 * 70
    for i, c in enumerate([m["parks"], m["roads"]["minor_mid"], m["land"], m["roads"]["major"]]):
        d.rectangle((bx + i * 70, y + 10, bx + i * 70 + 70, y + 30), fill=c)
    return img


def _profile(d, pts, box_, fill, line):
    eles = [p[2] for p in pts if p[2] is not None]
    if len(eles) < 5:
        return False
    x0, y0, x1, y1 = box_
    dist = [0.0]
    for a, b in zip(pts, pts[1:]):
        dist.append(dist[-1] + osm.haversine(a[0], a[1], b[0], b[1]))
    pe = [(dd, p[2]) for dd, p in zip(dist, pts) if p[2] is not None]
    lo, hi = min(e for _, e in pe), max(e for _, e in pe)
    span = max(hi - lo, 30)
    poly = [(x0 + (dd / dist[-1]) * (x1 - x0), y1 - ((e - lo) / span) * (y1 - y0)) for dd, e in pe[:: max(1, len(pe) // 400)]]
    d.polygon([(x0, y1)] + poly + [(x1, y1)], fill=fill)
    d.line(poly, fill=line, width=3)
    return True


def _route_stats(s):
    r = s["route"]
    stats = [(f"{r['distance_km']:.3f}".rstrip("0").rstrip(".").replace(".", ",") + " km", "DISTANCE")]
    if r.get("time"):
        stats.append((r["time"], "TIME"))
        try:
            hms = [int(x) for x in r["time"].split(":")]
            secs = hms[0] * 3600 + hms[1] * 60 + (hms[2] if len(hms) > 2 else 0)
            pace = secs / max(r["distance_km"], 0.1)
            stats.append((f"{int(pace // 60)}:{int(pace % 60):02d} /km", "PACE"))
        except Exception:
            pass
    if r.get("gain_m"):
        stats.append((f"{r['gain_m']} m", "ELEVATION"))
    return stats[:4]


def lay_race(src, th, s, fam):
    m, ui = th["map"], th["ui"]
    paper = ui["bg"]
    ink = ui["text"]
    acc = maprender.route_color(th)
    img = Image.new("RGB", (W, H), paper)
    d = ImageDraw.Draw(img)
    r = s["route"]
    title = (s.get("title") or r["name"]).upper()
    f = fit_spaced(d, title, fam, 700, W * 0.8, 84, 0.12)
    spaced(d, (W / 2, 170), title, f, ink, 0.12, "c")
    d.line((W / 2 - 50, 200 + f.size * 1.3, W / 2 + 50, 200 + f.size * 1.3), fill=acc, width=5)
    sub = f"{r['distance_km']:.3f}".rstrip("0").rstrip(".").replace(".", ",") + " KM" + (f"   |   {r['date']}" if r.get("date") else "")
    spaced(d, (W / 2, 240 + f.size * 1.3), sub, font(fam, 32, 600, "body"), ink, 0.12, "c")
    mx, my, mw, mh = int(W * 0.11), 430, int(W * 0.78), int(H * 0.44)
    img.paste(src.render(th, mw, mh, route_col=acc), (mx, my))
    py0 = my + mh + 80
    tint = tuple(int(a * 0.35 + b * 0.65) for a, b in zip(rgb(acc), rgb(paper)))
    has_profile = _profile(d, r["points"], (mx, py0, mx + mw, py0 + 170), tint, acc)
    sy = py0 + (240 if has_profile else 40)
    stats = _route_stats(s)
    cw = mw / max(len(stats), 1)
    for i, (val, lab) in enumerate(stats):
        cx = mx + cw * i + cw / 2
        vf = font(fam, 64, 700)
        d.text((cx - d.textlength(val, font=vf) / 2, sy), val, font=vf, fill=ink)
        spaced(d, (cx, sy + 95), lab, font(fam, 24, 600, "body"), ink, 0.15, "c")
    d.line((W / 2 - 50, H - 190, W / 2 + 50, H - 190), fill=acc, width=5)
    tag = (s.get("tagline") or "You did the work. We made it last.").upper()
    spaced(d, (W / 2, H - 150), tag, font(fam, 28, 600, "body"), ink, 0.12, "c")
    return img


def lay_circle(src, th, s, fam):
    m, ui = th["map"], th["ui"]
    bg = ui["bg"] if maprender.is_dark(ui["bg"]) else ("#2A2A2A" if not maprender.is_dark(m["land"]) else ui["bg"])
    fg = "#F2F2F2" if maprender.is_dark(bg) else ui["text"]
    img = Image.new("RGB", (W, H), bg)
    d = ImageDraw.Draw(img)
    D = int(W * 0.66)
    cx, cy = W // 2, int(H * 0.47)
    route_col = "#111111" if not maprender.is_dark(m["land"]) else maprender.route_color(th)
    mp = src.render(th, D, D, route_col=route_col)
    mask = Image.new("L", (D * 2, D * 2), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, D * 2 - 1, D * 2 - 1), fill=255)
    img.paste(mp, (cx - D // 2, cy - D // 2), mask.resize((D, D), Image.LANCZOS))
    x = int(W * 0.08)
    if s["kind"] == "route":
        r = s["route"]
        title = (s.get("title") or r["name"]).upper()
    else:
        title = (s.get("title") or s["name"]).upper()
    if s["kind"] != "route" and s.get("lang") == "ar_title" and i18n.arabic(s.get("name") or ""):
        title = i18n.arabic(s["name"])
    f = fit_spaced(d, title, fam, 700, W * 0.62, 130, 0.02)
    txt(d, (x, int(H * 0.08)), title, f, fg)
    date = (s.get("route") or {}).get("date") or (_meta(s)[1].split(" · ")[-1].title() if s.get("lang") else (s.get("country") or ""))
    df = font(fam, 40, 400, "body")
    if i18n.has_arabic(date):
        spaced(d, (W - x, int(H * 0.08) + 10), date, df, fg, 0, "r")
    else:
        d.text((W - x - d.textlength(date, font=df), int(H * 0.08) + 10), date, font=df, fill=fg)
    by = int(H * 0.86)
    lf, vf = font(fam, 26, 700, "body"), font(fam, 26, 400, "body")
    if s["kind"] == "route":
        rows = [(lab, val) for val, lab in _route_stats(s)]
        for i, (lab, val) in enumerate(rows):
            d.text((x, by + i * 40), lab, font=lf, fill=fg)
            d.text((x + 260, by + i * 40), val, font=vf, fill=fg)
        gray = tuple(int(c * 0.75) for c in rgb(fg))
        _profile(d, s["route"]["points"], (int(W * 0.55), by - 10, int(W * 0.8), by + 110), gray, fg)
    else:
        _, country, region, coords = _meta(s)
        for i, (lab, val) in enumerate([("REGION", region), ("COUNTRY", country.title()), ("COORDS", coords)]):
            d.text((x, by + i * 40), lab, font=lf, fill=fg)
            txt(d, (x + 260, by + i * 40), val, vf, fg)
    side = (s.get("signature") or s.get("brand") or "").upper()
    if side:
        tf = font(fam, 34, 500, "body")
        tw = int(d.textlength(side, font=tf)) + 20
        t = Image.new("RGBA", (tw, 60), (0, 0, 0, 0))
        ImageDraw.Draw(t).text((10, 5), side, font=tf, fill=fg)
        t = t.rotate(90, expand=True)
        img.paste(t, (W - x - 40, by + 140 - t.height), t)
    return img


def _heart_mask(size):
    """Smooth heart silhouette as an L mask (parametric heart curve)."""
    n = 400
    pts = []
    for i in range(n):
        t = 2 * math.pi * i / n
        x = 16 * math.sin(t) ** 3
        y = 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)
        pts.append((x, -y))
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    sx, sy = (size * 2 - 8) / (max(xs) - min(xs)), (size * 2 - 8) / (max(ys) - min(ys))
    big = Image.new("L", (size * 2, size * 2), 0)
    ImageDraw.Draw(big).polygon([((x - min(xs)) * sx + 4, (y - min(ys)) * sy + 4) for x, y in pts], fill=255)
    return big.resize((size, size), Image.LANCZOS)


def _draw_heart(d, cx, cy, r, color):
    pts = []
    for i in range(120):
        t = 2 * math.pi * i / 120
        x = 16 * math.sin(t) ** 3
        y = 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)
        pts.append((cx + x * r / 16, cy - y * r / 16))
    d.polygon(pts, fill=color)


def lay_heart(src, th, s, fam):
    m, ui = th["map"], th["ui"]
    paper = "#FFFFFF" if not maprender.is_dark(ui["bg"]) else ui["bg"]
    ink = ui["text"] if not maprender.is_dark(paper) else "#F2F2F2"
    img = Image.new("RGB", (W, H), paper)
    D = int(W * 0.88)
    x0, y0 = (W - D) // 2, int(H * 0.06)
    img.paste(src.render(th, D, D), (x0, y0), _heart_mask(D))
    d = ImageDraw.Draw(img)
    _draw_heart(d, W / 2, y0 + D * 0.47, W * 0.045, "#C8372D")
    title, country, _, coords = _meta(s)
    y = y0 + D + 70
    f = fit_spaced(d, title, fam, 700, W * 0.86, 150, 0.42)
    spaced(d, (W / 2, y), title, f, ink, 0.42, "c")
    y += f.size * 1.3
    d.line((W / 2 - 220, y, W / 2 + 220, y), fill=ink, width=2)
    spaced(d, (W / 2, y + 26), country.title() if country.isupper() else country, font(fam, 46, 400, "body"), ink, 0.05, "c")
    spaced(d, (W / 2, y + 100), coords, font(fam, 32, 400, "body"), ink, 0.08, "c")
    tag = s.get("tagline") or "Là où tout a commencé"
    tf = font("gelasio", 64, 400, "title")
    d.text(((W - d.textlength(tag, font=tf)) / 2, y + 170), tag, font=tf, fill=ink)
    return img


LAYOUT_FN = {"classic": lay_classic, "band": lay_band, "band_bold": lay_band_bold, "label": lay_label,
             "framed": lay_framed, "circle": lay_circle, "race": lay_race, "heart": lay_heart}


PEAK_LAYOUTS = ("classic", "band", "band_bold", "framed", "circle", "label")


def make_poster(src, subject, theme_id, layout, family="montserrat", arabic_style=None):
    th = maprender.theme(theme_id)
    AR_STYLE["name"] = arabic_style or random.choice(list(ARABIC_FONTS))
    if subject["kind"] == "route" and layout not in ROUTE_LAYOUTS:
        layout = "race"
    if subject["kind"] == "city" and layout == "race":
        layout = "framed"
    if subject["kind"] == "peak" and layout not in PEAK_LAYOUTS:
        layout = "classic"
    return LAYOUT_FN.get(layout, lay_classic)(src, th, subject, family), layout


# ---------------------------------------------------------------- mockups
def _noise(w, h, scale, seed, blur):
    rng = np.random.default_rng(seed)
    a = rng.normal(0, 1, (max(1, h // scale), max(1, w // scale)))
    im = Image.fromarray(np.uint8(np.clip(128 + a * 40, 0, 255)), "L").resize((w, h), Image.BICUBIC)
    return im.filter(ImageFilter.GaussianBlur(blur)) if blur else im


def _tint(base, noise, amount):
    """Apply luminance noise to a solid colour image."""
    arr = np.asarray(base, dtype=np.float32)
    n = (np.asarray(noise, dtype=np.float32) - 128) / 128 * amount
    return Image.fromarray(np.uint8(np.clip(arr + n[..., None], 0, 255)))


def _wood_floor(w, h, base, seed, plank_h=None):
    rng = random.Random(seed)
    plank_h = plank_h or max(18, h // 6)
    img = Image.new("RGB", (w, h), base)
    d = ImageDraw.Draw(img)
    y = 0
    while y < h:
        x = -rng.randint(0, 400)
        while x < w:
            L = rng.randint(380, 900)
            k = rng.uniform(0.9, 1.08)
            col = tuple(int(c * k) for c in rgb(base))
            d.rectangle((x, y, x + L, y + plank_h), fill=col)
            d.line((x, y, x, y + plank_h), fill=tuple(int(c * 0.8) for c in col), width=2)
            x += L
        d.line((0, y, w, y), fill=tuple(int(c * 0.78) for c in rgb(base)), width=2)
        y += plank_h
        plank_h = int(plank_h * 1.12)  # boards look wider as they get closer
    grain = _noise(w, h, 3, seed + 1, 0).resize((w // 8, h)).resize((w, h))
    return _tint(img, grain, 14)


def _scene(kind, w, h, seed):
    floor_y = int(h * 0.80)
    rng = random.Random(seed)
    if kind == "tiles":
        img = Image.new("RGB", (w, h), (240, 239, 234))
        d = ImageDraw.Draw(img)
        tw, th_ = max(40, w // 14), max(100, h // 8)
        for x in range(0, w, tw):
            d.line((x, 0, x, floor_y), fill=(170, 170, 166), width=3)
        for y in range(0, floor_y, th_):
            d.line((0, y, w, y), fill=(170, 170, 166), width=3)
        img = _tint(img, _noise(w, h, 6, seed, 2), 6)
        floor = Image.new("RGB", (w, h - floor_y), (214, 176, 150))
        img.paste(_tint(floor, _noise(w, h - floor_y, 8, seed + 2, 4), 10), (0, floor_y))
        return img, floor_y, "walnut", False
    if kind == "concrete":
        base = Image.new("RGB", (w, h), (150, 150, 148))
        img = _tint(base, _noise(w, h, 2, seed, 1), 26)
        img = _tint(img, _noise(w, h, 40, seed + 5, 20), 30)
        floor = _wood_floor(w, h - floor_y, "#E7E4DD", seed + 3)
        img.paste(floor, (0, floor_y))
        ImageDraw.Draw(img).rectangle((0, floor_y - 30, w, floor_y), fill=(236, 235, 232))
        return img, floor_y, "black_mat", False
    if kind == "gallery":
        img = _tint(Image.new("RGB", (w, h), (238, 236, 232)), _noise(w, h, 30, seed, 25), 10)
        img.paste(_wood_floor(w, h - floor_y, "#D3A779", seed + 3), (0, floor_y))
        ImageDraw.Draw(img).rectangle((0, floor_y - 26, w, floor_y), fill=(246, 245, 242))
        return img, floor_y, "black_mat", False
    # sunlit
    img = _tint(Image.new("RGB", (w, h), (243, 233, 222)), _noise(w, h, 30, seed, 25), 8)
    img.paste(_wood_floor(w, h - floor_y, "#D7AE7E", seed + 3), (0, floor_y))
    ImageDraw.Draw(img).rectangle((0, floor_y - 26, w, floor_y), fill=(250, 246, 240))
    return img, floor_y, "oak", True


def _light_and_leaves(img, seed):
    """Warm window light band with soft leaf shadows (multiply)."""
    w, h = img.size
    rng = random.Random(seed)
    m = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(m)
    d.polygon([(-w * 0.2, h * 0.05), (w * 0.35, -h * 0.1), (w * 0.95, h * 0.9), (w * 0.3, h * 1.1)], fill=150)
    for _ in range(70):  # leaves cut out of the light
        cx, cy = rng.uniform(-0.1, 0.5) * w, rng.uniform(0, 0.6) * h
        rx, ry = rng.uniform(0.01, 0.035) * w, rng.uniform(0.006, 0.018) * w
        d.ellipse((cx - rx, cy - ry, cx + rx, cy + ry), fill=0)
    for x0 in (0.18, 0.42):  # window mullions
        d.line((x0 * w, -h * 0.05, (x0 + 0.55) * w, h * 1.05), fill=0, width=int(w * 0.02))
    m = m.filter(ImageFilter.GaussianBlur(w * 0.012))
    lit = ImageChops.screen(img, Image.new("RGB", (w, h), (60, 45, 25)))
    shade = ImageChops.multiply(img, Image.new("RGB", (w, h), (226, 220, 212)))
    return Image.composite(lit, shade, m)


def _frame(poster, style, ph):
    pw = int(poster.width * ph / poster.height)
    p = poster.resize((pw, ph), Image.LANCZOS)
    if "A" in p.getbands():
        # Transparent PNG exports sit on clean paper; preserve their alpha artwork.
        paper = Image.new("RGB", p.size, (250, 249, 246))
        paper.paste(p, (0, 0), p.getchannel("A"))
        p = paper
    t = max(8, int(pw * 0.028))
    mat = int(pw * 0.075) if style == "black_mat" else 0
    fw, fh = pw + 2 * (t + mat), ph + 2 * (t + mat)
    colors = {"oak": ((205, 172, 128), (180, 142, 96)), "walnut": ((112, 74, 48), (86, 56, 36)),
              "black_mat": ((24, 24, 24), (12, 12, 12)), "black": ((24, 24, 24), (12, 12, 12))}
    c1, c2 = colors.get(style, colors["oak"])
    fr = Image.new("RGB", (fw, fh), c1)
    grad = Image.linear_gradient("L").resize((fw, fh))
    fr = Image.composite(Image.new("RGB", (fw, fh), c2), fr, grad)
    if style in ("oak", "walnut"):
        fr = _tint(fr, _noise(fw, fh, 2, 7, 0).resize((fw, max(1, fh // 40))).resize((fw, fh)), 12)
    d = ImageDraw.Draw(fr)
    if mat:
        d.rectangle((t, t, fw - t - 1, fh - t - 1), fill=(247, 246, 243))
    d.rectangle((t - 2, t - 2, fw - t + 1, fh - t + 1), outline=tuple(int(v * 0.7) for v in c2), width=2)
    fr.paste(p, (t + mat, t + mat))
    d.rectangle((t + mat, t + mat, t + mat + pw - 1, t + mat + ph - 1), outline=(0, 0, 0), width=1)
    # glass sheen
    sheen = Image.new("L", (fw, fh), 0)
    ImageDraw.Draw(sheen).polygon([(fw * 0.55, 0), (fw * 0.75, 0), (fw * 0.35, fh), (fw * 0.15, fh)], fill=14)
    fr = Image.composite(Image.new("RGB", (fw, fh), (255, 255, 255)), fr, sheen.filter(ImageFilter.GaussianBlur(30)))
    return fr


def ai_room_prompt(rng=random, scene=None):
    """Generate an empty interior background that matches the selected product scene."""
    setting = (scene or "").strip() or rng.choice(AI_ROOMS)
    return ("Photorealistic interior photograph, straight-on front view of an EMPTY wall with nothing hanging on it. "
            f"Interior setting: {setting}. The floor is visible in the bottom fifth of the image. "
            "No frames, no posters, no art, no text, no typography, no logos, no furniture blocking the centre wall. "
            "Leave a clean, unobstructed wall area for a framed poster to be composited later. "
            "Shot on 35mm, high detail, realistic Moroccan home-decor editorial photography.")


def mockup(poster, scene="sunlit", size=(1080, 1350), seed=None, poster_h_frac=0.6, background=None):
    seed = seed if seed is not None else random.randint(1, 10**6)
    w, h = size
    if background is not None:
        bg = ImageOps.fit(background.convert("RGB"), (w, h), Image.LANCZOS)
        floor_y, frame_style, sun = int(h * 0.81), random.Random(seed).choice(["oak", "black_mat", "walnut", "black"]), False
    else:
        bg, floor_y, frame_style, sun = _scene("sunlit" if scene == "ai_room" else scene, w, h, seed)
    ph = int(h * poster_h_frac)
    fr = _frame(poster, frame_style, ph)
    x = (w - fr.width) // 2
    y = floor_y + int(h * 0.015) - fr.height
    sh = Image.new("L", (w, h), 0)
    sd = ImageDraw.Draw(sh)
    off = int(w * 0.022)
    sd.rectangle((x + off, y + off // 2, x + fr.width + off, y + fr.height), fill=120)
    sd.rectangle((x - 6, y + fr.height - 18, x + fr.width + 10, y + fr.height + 8), fill=190)
    sh = sh.filter(ImageFilter.GaussianBlur(w * 0.018))
    bg = Image.composite(Image.new("RGB", (w, h), (40, 34, 28)), bg, sh.point(lambda v: int(v * 0.55)))
    bg.paste(fr, (x, y))
    if sun:
        bg = _light_and_leaves(bg, seed)
    return bg


def flat(poster, size=(1080, 1350), bg=(236, 233, 227)):
    bg = rgb(bg) if isinstance(bg, str) else bg
    w, h = size
    img = Image.new("RGB", (w, h), bg)
    ph = int(h * 0.86)
    pw = int(poster.width * ph / poster.height)
    if pw > w * 0.9:
        pw = int(w * 0.9)
        ph = int(poster.height * pw / poster.width)
    p = poster.resize((pw, ph), Image.LANCZOS)
    x, y = (w - pw) // 2, (h - ph) // 2
    sh = Image.new("L", (w, h), 0)
    ImageDraw.Draw(sh).rectangle((x + 10, y + 16, x + pw + 10, y + ph + 16), fill=110)
    img = Image.composite(Image.new("RGB", (w, h), (60, 55, 50)), img, sh.filter(ImageFilter.GaussianBlur(22)))
    img.paste(p, (x, y))
    return img


def detail(poster, size=(1080, 1350), zoom=0.42, center=(0.5, 0.38)):
    w, h = size
    cw = int(poster.width * zoom)
    ch = int(cw * h / w)
    cx, cy = int(poster.width * center[0]), int(poster.height * center[1])
    box_ = (max(0, cx - cw // 2), max(0, cy - ch // 2))
    box_ = (min(box_[0], poster.width - cw), min(box_[1], poster.height - ch))
    return poster.crop((box_[0], box_[1], box_[0] + cw, box_[1] + ch)).resize((w, h), Image.LANCZOS)
