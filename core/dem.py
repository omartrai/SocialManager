"""Elevation grid for topo contour lines, from the free AWS Terrain Tiles (Terrarium PNG, no key needed).
https://registry.opendata.aws/terrain-tiles/  elevation = R*256 + G + B/256 - 32768 (metres)."""
import gzip
import io
import logging
import math

import numpy as np
import requests
from PIL import Image

from .config import DATA_DIR

log = logging.getLogger("studio")
TILE_URL = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"
CACHE = DATA_DIR / "dem"
CACHE.mkdir(parents=True, exist_ok=True)
UA = {"User-Agent": "SocialManager/1.0 (map posters)"}


def _tile_xy(lat, lon, z):
    n = 2 ** z
    x = (lon + 180) / 360 * n
    y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n
    return x, y


def _tile(z, x, y):
    path = CACHE / f"{z}_{x}_{y}.npy.gz"
    if path.exists():
        with gzip.open(path, "rb") as f:
            return np.load(f)
    r = requests.get(TILE_URL.format(z=z, x=x, y=y), headers=UA, timeout=30)
    r.raise_for_status()
    a = np.asarray(Image.open(io.BytesIO(r.content)).convert("RGB"), dtype=np.float32)
    elev = a[..., 0] * 256 + a[..., 1] + a[..., 2] / 256 - 32768
    with gzip.open(path, "wb") as f:
        np.save(f, elev.astype(np.float32))
    return elev


def grid(proj, half_w, half_h, n=360):
    """Returns (X, Y, Z) on a regular metre grid centred on proj, or None if tiles are unavailable."""
    span_km = 2 * max(half_w, half_h) / 1000
    z = 13 if span_km < 8 else 12 if span_km < 18 else 11 if span_km < 40 else 10
    s, w, nn, e = proj.bbox(half_w * 1.02, half_h * 1.02)
    x0, y0 = _tile_xy(nn, w, z)
    x1, y1 = _tile_xy(s, e, z)
    tx = range(int(x0), int(x1) + 1)
    ty = range(int(y0), int(y1) + 1)
    if len(tx) * len(ty) > 36:
        return None
    try:
        rows = [np.hstack([_tile(z, x, y) for x in tx]) for y in ty]
    except Exception as e:  # noqa: BLE001
        log.warning("DEM tiles unavailable: %s", e)
        return None
    mosaic = np.vstack(rows)
    aspect = half_h / half_w
    nx, ny = n, max(2, int(n * aspect))
    xs = np.linspace(-half_w, half_w, nx)
    ys = np.linspace(-half_h, half_h, ny)
    X, Y = np.meshgrid(xs, ys)
    lat = proj.lat0 + Y / proj.ky
    lon = proj.lon0 + X / proj.kx
    px, py = _vec_tile_xy(lat, lon, z)
    px = (px - tx.start) * 256
    py = (py - ty.start) * 256
    # bilinear sample
    h, wd = mosaic.shape
    px = np.clip(px, 0, wd - 1.001)
    py = np.clip(py, 0, h - 1.001)
    x0i, y0i = np.floor(px).astype(int), np.floor(py).astype(int)
    fx, fy = px - x0i, py - y0i
    Z = (mosaic[y0i, x0i] * (1 - fx) * (1 - fy) + mosaic[y0i, x0i + 1] * fx * (1 - fy)
         + mosaic[y0i + 1, x0i] * (1 - fx) * fy + mosaic[y0i + 1, x0i + 1] * fx * fy)
    return X, Y, Z


def _vec_tile_xy(lat, lon, z):
    n = 2 ** z
    x = (lon + 180) / 360 * n
    y = (1 - np.arcsinh(np.tan(np.radians(lat))) / np.pi) / 2 * n
    return x, y


def levels(Z, target=45):
    lo, hi = float(np.nanmin(Z)), float(np.nanmax(Z))
    span = max(hi - lo, 1)
    for step in (5, 10, 20, 25, 50, 100, 200):
        if span / step <= target:
            break
    start = math.ceil(lo / step) * step
    lv = np.arange(start, hi, step)
    return lv, step * 5  # minor levels, major every 5 steps
