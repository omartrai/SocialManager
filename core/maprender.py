"""Matplotlib renderer: projected OSM geometry -> styled map image using Noria theme colours."""
import io
import json

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.collections import LineCollection, PolyCollection  # noqa: E402
from PIL import Image, ImageColor  # noqa: E402

from .config import ROOT  # noqa: E402

THEMES = json.loads((ROOT / "assets" / "themes.json").read_text())
ROUTE_DEFAULT = "#E8562A"

# relative stroke widths at "scale 1" (a ~1800px wide map of ~7km)
WIDTHS = {"major": 2.4, "minor_high": 1.5, "minor_mid": 0.85, "minor_low": 0.6, "path": 0.4}


def theme(theme_id):
    return THEMES.get(theme_id) or THEMES["carrara"]


def is_dark(hex_):
    r, g, b = ImageColor.getrgb(hex_)[:3]
    return (0.299 * r + 0.587 * g + 0.114 * b) < 110


def route_color(th):
    return th.get("route") or ("#FFFFFF" if is_dark(th["map"]["land"]) and th["map"]["land"] != "#000000" else ROUTE_DEFAULT)


def _poly_xy(p):
    return list(p.exterior.coords) if p.geom_type == "Polygon" else []


def render(geo, extent, th, px_w, px_h, route_xy=None, route_col=None, faded=False, width_scale=1.0):
    """extent = (xmin, xmax, ymin, ymax) in metres. Returns PIL RGB image px_w x px_h."""
    m = th["map"]
    xmin, xmax, ymin, ymax = extent
    # stroke width in points scales with output size and inversely with ground distance
    ground_w_km = (xmax - xmin) / 1000
    k = (px_w / 1800) * max(0.55, min(1.7, (7 / max(ground_w_km, 0.5)) ** 0.5)) * width_scale

    fig = plt.figure(figsize=(px_w / 100, px_h / 100), dpi=100)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(xmin, xmax)
    ax.set_ylim(ymin, ymax)
    ax.set_aspect("auto")
    ax.axis("off")
    fig.patch.set_facecolor(m["land"])
    ax.set_facecolor(m["land"])

    def polys(items, color, z):
        verts = []
        for p in items:
            if p.is_empty:
                continue
            for g in (p.geoms if p.geom_type == "MultiPolygon" else [p]):
                if g.geom_type == "Polygon":
                    verts.append(_poly_xy(g))
        if verts:
            ax.add_collection(PolyCollection(verts, facecolors=color, edgecolors="none", zorder=z, antialiaseds=True))

    green = [p for kind, p in geo.get("green", []) if kind == "green"]
    sand = [p for kind, p in geo.get("green", []) if kind == "sand"]
    polys(green, m.get("parks", m["land"]), 1)
    polys(sand, m.get("landcover", m["land"]), 1)
    polys(geo.get("sea", []), m["water"], 2)
    polys(geo.get("water", []), m["water"], 3)

    if geo.get("dem") is not None:
        from .dem import levels

        X, Y, Z = geo["dem"]
        lv, major = levels(Z)
        ccol = th["ui"]["text"]  # contrast with the land colour on light and dark themes
        minor = [l for l in lv if l % major]
        majr = [l for l in lv if not l % major]
        if minor:
            ax.contour(X, Y, Z, levels=minor, colors=ccol, linewidths=0.6 * k, alpha=0.28, zorder=2.5)
        if majr:
            ax.contour(X, Y, Z, levels=majr, colors=ccol, linewidths=1.3 * k, alpha=0.55, zorder=2.6)

    ww = [l for l, kind in geo.get("waterways", []) if kind in ("river", "canal", "stream")]
    if ww:
        ax.add_collection(LineCollection(ww, colors=m.get("waterway", m["water"]), linewidths=2.2 * k, zorder=3,
                                         capstyle="round"))
    if geo.get("rail"):
        ax.add_collection(LineCollection(geo["rail"], colors=m.get("rail", m["roads"]["minor_low"]),
                                         linewidths=0.7 * k, zorder=4, linestyles=(0, (4, 2))))
    order = ["path", "minor_low", "minor_mid", "minor_high", "major"]
    for z, cls in enumerate(order):
        lines = geo["roads"].get(cls) or []
        if lines:
            ax.add_collection(LineCollection(lines, colors=m["roads"][cls], linewidths=WIDTHS[cls] * k,
                                             zorder=5 + z, capstyle="round", joinstyle="round"))

    if geo.get("peak_xy"):
        px, py = geo["peak_xy"]
        ax.scatter([px], [py], marker="^", s=(40 * k) ** 2, color=th["ui"]["text"], edgecolors=m["land"],
                   linewidths=2 * k, zorder=23)

    if route_xy and len(route_xy) > 1:
        col = route_col or route_color(th)
        xs, ys = zip(*route_xy)
        ax.plot(xs, ys, color=m["land"], linewidth=9 * k, solid_capstyle="round", solid_joinstyle="round", zorder=20,
                alpha=0.9)
        ax.plot(xs, ys, color=col, linewidth=5 * k, solid_capstyle="round", solid_joinstyle="round", zorder=21)
        ax.scatter([xs[0]], [ys[0]], s=(14 * k) ** 2, color=col, zorder=22, edgecolors=m["land"], linewidths=2 * k)
        ax.scatter([xs[-1]], [ys[-1]], s=(14 * k) ** 2, facecolors=m["land"], edgecolors=col, linewidths=4 * k,
                   zorder=22)

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=100, facecolor=m["land"])
    plt.close(fig)
    buf.seek(0)
    img = Image.open(buf).convert("RGB")
    if img.size != (px_w, px_h):
        img = img.resize((px_w, px_h), Image.LANCZOS)
    if faded:
        img = Image.blend(img, Image.new("RGB", img.size, m["land"]), 0.55)
    return img
