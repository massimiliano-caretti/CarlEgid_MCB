"""
One design fitted to many sizes, e-commerce product backgrounds and template batches.

Fitting modes (the picture is never distorted):
- cover:   scaled to fill the frame, the excess cropped around a focal point (0-1 on each axis, 0.5 = centre);
- contain: scaled to fit inside, transparent (or `background`) bars;
- pad:     like contain with a margin in percent of the frame.

E-commerce: the opaque part of the picture (alpha, or the pixels that differ from the corner colour) is trimmed,
centred on a square of pure white (#FFFFFF) and scaled to `fill` percent of the frame: the measured product share is
returned. Templates: an SVG with {{field}} placeholders filled from the rows of a CSV (values XML-escaped), one SVG per
row.
"""

from __future__ import annotations

import csv
import io
import re
from xml.sax.saxutils import escape

from engine.domains.arts.graphics import DesignError

MODES = ("cover", "contain", "pad")
MAX_ROWS = 500
PLACEHOLDER = re.compile(r"\{\{\s*([\w .-]{1,60}?)\s*\}\}")


def fit(image, width: int, height: int, mode: str = "cover", focus: tuple[float, float] = (0.5, 0.5),
        background=None, margin_percent: float = 0.0):
    """The picture in a width x height frame (RGBA)."""
    from PIL import Image

    if mode not in MODES:
        raise DesignError(f"mode: one of {', '.join(MODES)}")
    width, height = int(width), int(height)
    if width <= 0 or height <= 0 or width * height > 200_000_000:
        raise DesignError("the frame must be positive and at most 200 megapixels")
    source = image.convert("RGBA")
    fill = (0, 0, 0, 0) if background is None else tuple(background)[:3] + (255,)
    if mode == "cover":
        factor = max(width / source.width, height / source.height)
        scaled = source.resize((max(width, round(source.width * factor)), max(height, round(source.height * factor))),
                               Image.Resampling.LANCZOS)
        fx, fy = (min(1.0, max(0.0, float(v))) for v in focus)
        left = round((scaled.width - width) * fx)
        top = round((scaled.height - height) * fy)
        framed = scaled.crop((left, top, left + width, top + height))
        if background is not None:
            canvas = Image.new("RGBA", (width, height), fill)
            canvas.alpha_composite(framed)
            framed = canvas
        return framed
    margin = max(0.0, min(45.0, float(margin_percent if mode == "pad" else 0.0))) / 100
    inner_w, inner_h = max(1, round(width * (1 - 2 * margin))), max(1, round(height * (1 - 2 * margin)))
    factor = min(inner_w / source.width, inner_h / source.height)
    scaled = source.resize((max(1, round(source.width * factor)), max(1, round(source.height * factor))),
                           Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (width, height), fill)
    canvas.alpha_composite(scaled, ((width - scaled.width) // 2, (height - scaled.height) // 2))
    return canvas


def content_box(image, tolerance: int = 12) -> tuple[int, int, int, int] | None:
    """The bounding box of the product: opaque pixels, or (no transparency) pixels unlike the corners' colour."""
    from PIL import ImageChops

    rgba = image.convert("RGBA")
    alpha = rgba.getchannel("A")
    if alpha.getextrema()[0] < 250:
        return alpha.point(lambda a: 255 if a > 8 else 0).getbbox()
    rgb = rgba.convert("RGB")
    corners = [rgb.getpixel(p) for p in ((0, 0), (rgb.width - 1, 0), (0, rgb.height - 1),
                                          (rgb.width - 1, rgb.height - 1))]
    reference = tuple(sorted(c[i] for c in corners)[1] for i in range(3))
    from PIL import Image

    difference = ImageChops.difference(rgb, Image.new("RGB", rgb.size, reference)).convert("L")
    return difference.point(lambda v: 255 if v > tolerance else 0).getbbox()


def ecommerce(image, size: int = 2000, fill_percent: float = 85.0, background=(255, 255, 255)):
    """(square RGB image, measures) with the product centred on the background at `fill_percent` of the frame."""
    from PIL import Image

    box = content_box(image)
    if box is None:
        raise DesignError("no product found: the picture is empty or one flat colour")
    product = image.convert("RGBA").crop(box)
    rgba_has_alpha = image.convert("RGBA").getchannel("A").getextrema()[0] < 250
    size = int(size)
    if not 100 <= size <= 10000:
        raise DesignError("size: 100-10000 px")
    share = max(10.0, min(100.0, float(fill_percent))) / 100
    factor = size * share / max(product.width, product.height)
    scaled = product.resize((max(1, round(product.width * factor)), max(1, round(product.height * factor))),
                            Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (size, size), tuple(background)[:3] + (255,))
    canvas.alpha_composite(scaled, ((size - scaled.width) // 2, (size - scaled.height) // 2))
    longest = max(scaled.width, scaled.height)
    return canvas.convert("RGB"), {
        "size_px": [size, size], "product_px": [scaled.width, scaled.height],
        "product_share_percent": round(100 * longest / size, 1), "upscaled": factor > 1.0,
        "background": "#{:02X}{:02X}{:02X}".format(*tuple(background)[:3]),
        "cut_out": "transparency of the source" if rgba_has_alpha else
                   "kept on its own background (trimmed to the product): remove the background first for a cut-out"}


def template_rows(csv_text: str) -> list[dict]:
    reader = csv.DictReader(io.StringIO(csv_text))
    rows = []
    for row in reader:
        rows.append({str(k).strip(): ("" if v is None else str(v)) for k, v in row.items() if k is not None})
        if len(rows) > MAX_ROWS:
            raise DesignError(f"at most {MAX_ROWS} rows")
    if not rows:
        raise DesignError("the CSV has no rows (the first line must be the header)")
    return rows


def fill_template(svg_text: str, row: dict) -> tuple[str, list[str]]:
    """(SVG with the placeholders replaced, the placeholders that had no column)."""
    missing = []

    def replace(match):
        key = match.group(1).strip()
        if key not in row:
            missing.append(key)
            return match.group(0)
        return escape(row[key], {'"': "&quot;"})

    return PLACEHOLDER.sub(replace, svg_text), sorted(set(missing))


def placeholders(svg_text: str) -> list[str]:
    return sorted({match.group(1).strip() for match in PLACEHOLDER.finditer(svg_text)})
