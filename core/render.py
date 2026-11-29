"""Pillow renderers for feed images, carousel slides and video text overlays."""
from PIL import Image, ImageDraw, ImageEnhance, ImageFont, ImageColor

from .config import FONTS_DIR

POST_W, POST_H = 1080, 1350
VID_W, VID_H = 1080, 1920

FAMILIES = {
    "montserrat": ("Montserrat.ttf", "Montserrat.ttf"),
    "dmsans": ("DMSans.ttf", "DMSans.ttf"),
    "anton": ("Anton.ttf", "Montserrat.ttf"),
    "gelasio": ("Gelasio.ttf", "DMSans.ttf"),
    "playfair": ("PlayfairDisplay.ttf", "JosefinSans.ttf"),
    "cormorant": ("CormorantGaramond.ttf", "Montserrat.ttf"),
    "marcellus": ("Marcellus.ttf", "JosefinSans.ttf"),
    "josefin": ("JosefinSans.ttf", "JosefinSans.ttf"),
}
# beautiful poster typography, rotated from post to post
POSTER_FONTS = ["montserrat", "playfair", "cormorant", "marcellus", "josefin", "noria", "gelasio"]
ARABIC_FONTS = {"elmessiri": "ElMessiri.ttf", "amiri": "Amiri-Bold.ttf", "reemkufi": "ReemKufi.ttf"}


def arabic_font(size, name="elmessiri", weight=600):
    try:
        f = ImageFont.truetype(str(FONTS_DIR / ARABIC_FONTS.get(name, "ElMessiri.ttf")), int(size),
                               layout_engine=ImageFont.Layout.RAQM)
    except Exception:
        return ImageFont.load_default(int(size))
    try:
        axes = f.get_variation_axes()
        if axes:
            f.set_variation_by_axes([max(a["minimum"], min(a["maximum"], weight)) for a in axes])
    except Exception:
        pass
    return f


# static-weight families: role -> {weight: file}
STATIC = {
    "noria": {
        "title": {500: "Fraunces_500Medium.ttf", 600: "Fraunces_600SemiBold.ttf", 700: "Fraunces_700Bold.ttf"},
        "body": {400: "PlusJakartaSans_400Regular.ttf", 500: "PlusJakartaSans_500Medium.ttf",
                 600: "PlusJakartaSans_600SemiBold.ttf", 700: "PlusJakartaSans_700Bold.ttf",
                 800: "PlusJakartaSans_800ExtraBold.ttf"},
    },
}


def font(family, size, weight=700, role="title"):
    if family in STATIC:
        files = STATIC[family]["title" if role == "title" else "body"]
        w = min(files, key=lambda k: abs(k - weight))
        try:
            return ImageFont.truetype(str(FONTS_DIR / files[w]), size)
        except Exception:
            family = "montserrat"
    head, body = FAMILIES.get(family, FAMILIES["montserrat"])
    path = FONTS_DIR / (head if role == "title" else body)
    try:
        f = ImageFont.truetype(str(path), size)
    except Exception:
        return ImageFont.load_default(size)
    try:
        axes = f.get_variation_axes()
        vals = []
        for a in axes:
            name = a["name"].decode() if isinstance(a["name"], bytes) else a["name"]
            if "eight" in name:
                vals.append(max(a["minimum"], min(a["maximum"], weight)))
            elif "ptical" in name:
                vals.append(min(a["maximum"], max(a["minimum"], size / 3)))
            else:
                vals.append(a["default"])
        if vals:
            f.set_variation_by_axes(vals)
    except Exception:
        pass
    return f


def rgb(hex_):
    return ImageColor.getrgb(hex_)


def wrap(draw, text, f, max_w):
    lines = []
    for para in str(text).split("\n"):
        words, cur = para.split(), ""
        for w in words:
            trial = f"{cur} {w}".strip()
            if draw.textlength(trial, font=f) <= max_w:
                cur = trial
            else:
                if cur:
                    lines.append(cur)
                cur = w
        lines.append(cur)
    return [l for l in lines if l is not None]


def fit(draw, text, family, weight, max_w, max_h, start, minimum, role="title", spacing=1.12):
    size = start
    while True:
        f = font(family, size, weight, role)
        lines = wrap(draw, text, f, max_w)
        lh = int(size * spacing)
        widest = max((draw.textlength(l, font=f) for l in lines), default=0)
        if (lh * len(lines) <= max_h and widest <= max_w) or size <= minimum:
            return f, lines, lh
        size -= 4


def draw_lines(draw, lines, f, lh, x, y, fill, align="left", width=None, stroke=0, stroke_fill=None):
    for i, line in enumerate(lines):
        lx = x
        if align == "center" and width:
            lx = x + (width - draw.textlength(line, font=f)) / 2
        draw.text((lx, y + i * lh), line, font=f, fill=fill, stroke_width=stroke, stroke_fill=stroke_fill)
    return y + lh * len(lines)


def shade(img, strength=0.9, start=0.25):
    """Darken from `start` (fraction of height) to bottom for legible text."""
    w, h = img.size
    img = ImageEnhance.Brightness(img).enhance(0.9)
    grad = Image.linear_gradient("L").resize((w, h))
    cut = int(255 * start)
    grad = grad.point(lambda v: 0 if v < cut else int((v - cut) / (255 - cut) * 255 * strength))
    return Image.composite(Image.new("RGB", (w, h), (0, 0, 0)), img, grad)


def _tag(draw, brand, x, y, color):
    f = font(brand["font"], 30, 700)
    txt = " ".join(brand["name"].upper())
    draw.text((x, y), txt, font=f, fill=color)


def _footer(img, draw, brand, idx, total, fg, accent, w, h, pad, swipe=False):
    f = font(brand["font"], 30, 600, "body")
    draw.text((pad, h - pad - 24), brand.get("handle", ""), font=f, fill=fg)
    if swipe:
        t = "Swipe  →"
        draw.text((w - pad - draw.textlength(t, font=f), h - pad - 24), t, font=f, fill=accent)
    elif total:
        t = f"{idx}/{total}"
        draw.text((w - pad - draw.textlength(t, font=f), h - pad - 24), t, font=f, fill=fg)
    if total:
        bar_w = w - 2 * pad
        y = h - pad - 48
        layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(layer).rounded_rectangle((pad, y, pad + bar_w, y + 6), 3, fill=(*fg[:3], 70))
        img.alpha_composite(layer)
        draw.rounded_rectangle((pad, y, pad + int(bar_w * idx / total), y + 6), 3, fill=accent)


def on_dark(brand):
    """Accent colour that stays visible on dark photos: falls back to the light brand colour."""
    a = rgb(brand["colors"]["accent"])
    if 0.299 * a[0] + 0.587 * a[1] + 0.114 * a[2] < 110:
        b = rgb(brand["colors"]["bg"])
        return b if 0.299 * b[0] + 0.587 * b[1] + 0.114 * b[2] > 150 else (255, 255, 255)
    return a


def cover_slide(photo, title, subtitle, brand, total=0):
    """Hook slide / single feed image: photo background, big title bottom-left."""
    w, h, pad = POST_W, POST_H, 80
    img = shade(photo.resize((w, h)), 0.95, 0.2).convert("RGBA")
    d = ImageDraw.Draw(img)
    accent = on_dark(brand)
    tf, tl, tlh = fit(d, title, brand["font"], 800, w - 2 * pad, 560, 112, 56)
    sf, sl, slh = fit(d, subtitle or "", brand["font"], 400, w - 2 * pad, 200, 42, 30, "body", 1.3)
    block = tlh * len(tl) + 40 + (slh * len(sl) if subtitle else 0)
    y = h - pad - 110 - block
    _tag(d, brand, pad, y - 80, accent)
    d.rectangle((pad, y - 30, pad + 90, y - 22), fill=accent)
    y = draw_lines(d, tl, tf, tlh, pad, y, "white")
    if subtitle:
        draw_lines(d, sl, sf, slh, pad, y + 30, (235, 235, 235))
    _footer(img, d, brand, 1, total, (255, 255, 255, 255), accent, w, h, pad, swipe=total > 1)
    return img.convert("RGB")


def text_slide(title, body, brand, idx, total, photo=None):
    """Inner carousel slide. Typography on brand color, or on a shaded photo."""
    w, h, pad = POST_W, POST_H, 90
    c = brand["colors"]
    accent, fg = rgb(c["accent"]), rgb(c["text"])
    if photo is not None:
        img = shade(photo.resize((w, h)), 0.97, 0.05)
        fg = (255, 255, 255)
    else:
        from .images import gradient

        bg = rgb(c["bg"])
        img = gradient(w, h, bg, tuple(max(0, int(v * 0.93)) for v in bg))
    img = img.convert("RGBA")
    d = ImageDraw.Draw(img)
    num_f = font(brand["font"], 150, 900)
    d.text((pad - 6, pad - 30), f"{idx - 1:02d}", font=num_f, fill=accent)
    top = pad + 190
    tf, tl, tlh = fit(d, title, brand["font"], 800, w - 2 * pad, 360, 84, 48)
    y = draw_lines(d, tl, tf, tlh, pad, top, fg)
    d.rectangle((pad, y + 28, pad + 70, y + 34), fill=accent)
    bf, bl, blh = fit(d, body or "", brand["font"], 400, w - 2 * pad, h - (y + 70) - pad - 110, 48, 30, "body", 1.4)
    draw_lines(d, bl, bf, blh, pad, y + 70, fg)
    _footer(img, d, brand, idx, total, (*fg, 255), accent, w, h, pad)
    return img.convert("RGB")


def cta_slide(title, body, brand, idx, total):
    w, h, pad = POST_W, POST_H, 90
    c = brand["colors"]
    accent, bg = rgb(c["accent"]), rgb(c["bg"])
    img = Image.new("RGB", (w, h), accent)
    d = ImageDraw.Draw(img)
    tf, tl, tlh = fit(d, title, brand["font"], 900, w - 2 * pad, 460, 110, 56)
    bf, bl, blh = fit(d, body or "", brand["font"], 500, w - 2 * pad, 260, 46, 30, "body", 1.35)
    hf = font(brand["font"], 56, 800)
    total_h = tlh * len(tl) + 50 + blh * len(bl) + 120 + 60
    y = (h - total_h) // 2
    y = draw_lines(d, tl, tf, tlh, pad, y, bg, "center", w - 2 * pad)
    y = draw_lines(d, bl, bf, blh, pad, y + 50, bg, "center", w - 2 * pad)
    handle = brand.get("handle", "")
    hw = d.textlength(handle, font=hf)
    d.rounded_rectangle(((w - hw) / 2 - 40, y + 90, (w + hw) / 2 + 40, y + 190), 50, fill=bg)
    d.text(((w - hw) / 2, y + 108), handle, font=hf, fill=accent)
    return img


def video_overlay(text, brand, first=False, title=None, text_y=None, handle=True):
    """Transparent 1080x1920 PNG with TikTok-safe captions (keeps clear of bottom/right UI)."""
    w, h = VID_W, VID_H
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    accent = on_dark(brand)
    max_w = 860
    x0 = (w - max_w) // 2 - 30
    if first and title:
        tf, tl, tlh = fit(d, title, brand["font"], 900, max_w, 420, 96, 56)
        y = 300
        f_tag = font(brand["font"], 30, 700)
        tag = " ".join(brand["name"].upper())
        d.text(((w - d.textlength(tag, font=f_tag)) / 2, y - 70), tag, font=f_tag, fill=accent,
               stroke_width=3, stroke_fill=(0, 0, 0))
        draw_lines(d, tl, tf, tlh, x0, y, "white", "center", max_w, stroke=7, stroke_fill=(0, 0, 0))
    if text:
        f, lines, lh = fit(d, text, brand["font"], 800, max_w, 330, 70, 44)
        y = (text_y or 1150) - (lh * len(lines)) // 2
        pad = 26
        widest = max(d.textlength(l, font=f) for l in lines)
        box = ((w - widest) / 2 - pad - 30, y - pad, (w + widest) / 2 + pad - 30, y + lh * len(lines) + pad - 6)
        d.rounded_rectangle(box, 24, fill=(0, 0, 0, 120))
        draw_lines(d, lines, f, lh, x0, y, "white", "center", max_w, stroke=4, stroke_fill=(0, 0, 0))
    if not handle:
        return img
    hf = font(brand["font"], 30, 600, "body")
    handle = brand.get("handle", "")
    d.text(((w - d.textlength(handle, font=hf)) / 2 - 30, 1480), handle, font=hf, fill=(255, 255, 255, 200),
           stroke_width=2, stroke_fill=(0, 0, 0, 160))
    return img
