"""
Any picture the design tools receive, as a Pillow image: raster files (Pillow), SVG (drawn by the headless browser
when available, else CarlEgid's built-in rasterizer), photo formats (RAW preview, HEIF / AVIF, PSD, EXR: engine/formats/photos)
and the graphics formats with a preview (Krita / OpenRaster / GIMP layers, Illustrator / EPS, Lottie first frame:
engine/formats/graphics). Every reader there treats the file as hostile and applies the size limits.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from engine.domains.arts.graphics import DesignError

MAX_SVG_PX = 8000


def is_svg(path: Path | str) -> bool:
    return Path(path).suffix.lower() in (".svg", ".svgz")


async def load(path: Path, *, width: int | None = None, renderer: str = "auto", settings=None):
    """(RGBA image, note) of a picture; DesignError when it cannot be read."""
    from PIL import Image, UnidentifiedImageError

    from engine.formats.graphics import GraphicsError, graphic_family
    from engine.formats.photos import is_photo_file

    path = Path(path)
    if not path.is_file():
        raise DesignError(f"{path} does not exist")
    try:
        if is_svg(path):
            return await _svg(path, width, renderer)
        if is_photo_file(path):
            from engine.formats.photos.convert import preview_image

            image, note = preview_image(path)
            return image.convert("RGBA"), note
        family = graphic_family(path)
        if family in ("layered", "vector", "lottie"):
            from engine.formats.graphics.formats import preview

            image, note = preview(path, settings)
            return image.convert("RGBA"), note
        from engine.formats.graphics import check_pixels

        with Image.open(path) as opened:
            check_pixels(opened.width, opened.height)
            opened.seek(0)
            image = opened.convert("RGBA")
        return image, f"{path.suffix.lstrip('.').upper() or 'image'} read by Pillow"
    except (GraphicsError, UnidentifiedImageError, OSError, ValueError) as exc:
        if isinstance(exc, DesignError):
            raise
        raise DesignError(f"{path.name} could not be read as a picture: {exc}") from exc


async def _svg(path: Path, width: int | None, renderer: str):
    from PIL import Image

    from engine.formats.graphics.svg import natural_size, parse_svg, render_png, svg_bytes

    data = svg_bytes(path)
    scale = None
    if width:
        natural_w, _natural_h = natural_size(parse_svg(data))
        scale = max(1, int(width)) / max(natural_w, 1e-6)
    with tempfile.TemporaryDirectory(prefix="carlegid-design-") as folder:
        target = Path(folder) / "svg.png"
        rendered = await render_png(data, target, renderer=renderer, max_px=MAX_SVG_PX, scale=scale)
        with Image.open(target) as drawn:
            image = drawn.convert("RGBA")
    return image, f"SVG drawn by {rendered.renderer}" + (f" ({'; '.join(rendered.notes)})" if rendered.notes else "")


def save(image, target: Path, quality: int = 92, dpi: float | None = None) -> Path:
    """Saved in the format of the target's suffix (JPEG flattened on white; PNG / WebP keep the transparency)."""
    from PIL import Image

    suffix = target.suffix.lower()
    extra = {"dpi": (dpi, dpi)} if dpi else {}
    if suffix in (".jpg", ".jpeg"):
        flat = Image.new("RGB", image.size, (255, 255, 255))
        rgba = image.convert("RGBA")
        flat.paste(rgba, mask=rgba.getchannel("A"))
        flat.save(target, "JPEG", quality=quality, optimize=True, **extra)
    elif suffix == ".webp":
        image.save(target, "WEBP", quality=quality, **extra)
    elif suffix in (".tif", ".tiff"):
        image.save(target, "TIFF", compression="tiff_deflate", **extra)
    elif suffix == ".png":
        image.save(target, "PNG", optimize=True, **extra)
    else:
        raise DesignError(f"output format {suffix or '?'}: png, jpg, webp or tiff")
    return target
