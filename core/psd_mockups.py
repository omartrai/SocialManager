"""Render supported layered Photoshop mockups to PNG.

Supported template convention: a full-canvas "Background" layer, a portrait "Design"
placeholder layer, and an optional full-canvas "Highlights" layer. ImageMagick is used
only to decode PSD layers; Pillow performs the final composition.
"""
import re
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageChops, ImageOps


class PSDMockupError(ValueError):
    pass


def _run(args):
    try:
        return subprocess.run(args, check=True, capture_output=True, text=True, timeout=90).stdout
    except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired) as exc:
        detail = getattr(exc, "stderr", "") or str(exc)
        raise PSDMockupError(f"Could not read PSD layers: {detail[:400]}") from exc


def inspect_psd(path):
    path = str(path)
    raw = _run(["magick", "identify", "-format", "%s|%l|%wx%h|%X|%Y\\n", path])
    layers = []
    for line in raw.splitlines():
        parts = line.split("|", 4)
        if len(parts) != 5:
            continue
        try:
            index = int(parts[0])
            w, h = (int(v) for v in parts[2].split("x", 1))
            x, y = int(parts[3]), int(parts[4])
        except (ValueError, TypeError):
            continue
        layers.append({"index": index, "name": parts[1].strip(), "width": w, "height": h, "x": x, "y": y})
    if not layers:
        raise PSDMockupError("No readable layers were found in this PSD.")
    return layers


def _extract(path, index, destination):
    _run(["magick", f"{path}[{index}]", "-depth", "8", str(destination)])


def render_psd_mockup(psd_path, artwork, output_path):
    """Replace the PSD's Design layer with artwork and export a flattened PNG."""
    layers = inspect_psd(psd_path)
    by_name = {}
    for layer in layers:
        by_name.setdefault(layer["name"].casefold(), []).append(layer)

    backgrounds = by_name.get("background", [])
    designs = by_name.get("design", [])
    highlights = by_name.get("highlights", [])
    if not backgrounds or not designs:
        raise PSDMockupError('PSD must contain layers named "Background" and "Design".')
    bg_layer = max(backgrounds, key=lambda x: x["width"] * x["height"])
    design_layer = min(designs, key=lambda x: x["width"] * x["height"])
    if bg_layer["width"] > 12000 or bg_layer["height"] > 12000:
        raise PSDMockupError("PSD canvas is too large (maximum 12000 px per side).")

    with tempfile.TemporaryDirectory(prefix="socialmanager-psd-") as tmp:
        tmp = Path(tmp)
        bg_file, design_file = tmp / "background.png", tmp / "design.png"
        _extract(psd_path, bg_layer["index"], bg_file)
        _extract(psd_path, design_layer["index"], design_file)
        with Image.open(bg_file) as im:
            background = im.convert("RGBA")
        with Image.open(design_file) as im:
            placeholder = im.convert("RGBA")
        with Image.open(artwork) if isinstance(artwork, (str, Path)) else _nullcontext(artwork) as im:
            art = im.convert("RGBA")

        # Keep the artwork's full aspect ratio inside the PSD's poster placeholder.
        target = (design_layer["width"], design_layer["height"])
        x, y = design_layer["x"], design_layer["y"]
        art = ImageOps.contain(art, target, Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", target, (255, 255, 255, 255))
        canvas.alpha_composite(art, ((target[0] - art.width) // 2, (target[1] - art.height) // 2))

        # Use the Design layer's original Photoshop canvas offset rather than
        # guessing its position from the layer dimensions. This is the placement
        # used by the successful manual PNG export.
        if x < 0 or y < 0 or x + target[0] > background.width or y + target[1] > background.height:
            raise PSDMockupError("The Design layer does not fit the PSD canvas.")

        background.alpha_composite(canvas, (x, y))

        if highlights:
            hi_layer = max(highlights, key=lambda x: x["width"] * x["height"])
            hi_file = tmp / "highlights.png"
            _extract(psd_path, hi_layer["index"], hi_file)
            with Image.open(hi_file) as im:
                hi = im.convert("RGBA").resize(background.size, Image.Resampling.LANCZOS)
            # Preserve the lighting/shadow pass supplied by the PSD.
            rgb = ImageChops.screen(background.convert("RGB"), hi.convert("RGB"))
            alpha = hi.getchannel("A")
            background = Image.merge("RGBA", (*rgb.split(), Image.new("L", background.size, 255)))
            if alpha.getextrema() != (255, 255):
                background.putalpha(ImageChops.lighter(background.getchannel("A"), alpha))

        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        background.convert("RGB").save(output_path, "PNG", optimize=True)
    return Path(output_path)


class _nullcontext:
    def __init__(self, value):
        self.value = value
    def __enter__(self):
        return self.value
    def __exit__(self, *_):
        return False

def create_psd_preview(psd_path, output_path, max_size=(700, 700)):
    """Save the PSD's current flattened composite as a library thumbnail."""
    with tempfile.TemporaryDirectory(prefix="socialmanager-psd-preview-") as tmp:
        merged = Path(tmp) / "merged.png"
        _run(["magick", f"{psd_path}[0]", "-thumbnail", f"{max_size[0]}x{max_size[1]}", str(merged)])
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        with Image.open(merged) as im:
            im.convert("RGB").save(output_path, "JPEG", quality=86, optimize=True)
    return Path(output_path)
