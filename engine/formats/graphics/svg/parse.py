"""Parsing an SVG: namespaces, units, lengths, the viewBox and the natural size."""

from __future__ import annotations

import gzip
import io
import logging
import math
import re
from pathlib import Path
from xml.etree import ElementTree

from engine.formats.graphics import GraphicsError, check_size, limits


logger = logging.getLogger("engine.formats.graphics.svg")

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
INKSCAPE_NS = "http://www.inkscape.org/namespaces/inkscape"
MAX_SVGZ_BYTES = 128 * 1024 * 1024
DEFAULT_SIZE = (300.0, 150.0)                 # the size browsers give an SVG without width, height and viewBox
UNITS = {"": 1.0, "px": 1.0, "pt": 96 / 72, "pc": 16.0, "mm": 96 / 25.4, "cm": 96 / 2.54, "in": 96.0, "em": 16.0,
         "ex": 8.0, "q": 96 / 101.6}
SHAPE_TAGS = ("rect", "circle", "ellipse", "line", "polyline", "polygon", "path", "text", "image", "use")


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def href_of(element) -> str:
    return element.get("href") or element.get(f"{{{XLINK_NS}}}href") or ""


# --------------------------------------------------------------------------- #
# Loading
# --------------------------------------------------------------------------- #

def svg_bytes(path: Path) -> bytes:
    """The SVG text of a .svg / .svgz file (inflated with a cap)."""
    check_size(path)
    data = Path(path).read_bytes()
    if data[:2] == b"\x1f\x8b":
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as handle:
                data = handle.read(MAX_SVGZ_BYTES + 1)
        except (OSError, EOFError) as exc:
            raise GraphicsError(f"damaged .svgz: {exc}") from exc
        if len(data) > MAX_SVGZ_BYTES:
            raise GraphicsError("the .svgz inflates beyond the limit")
    return data


def parse_svg(data: bytes | str) -> ElementTree.Element:
    """The root <svg> element of untrusted SVG text (entity declarations refused, elements counted)."""
    from engine.formats.common.safety import UnsafeDocument, check_xml

    try:
        raw = check_xml(data)
        root = ElementTree.fromstring(raw)
    except UnsafeDocument as exc:
        raise GraphicsError(str(exc)) from exc
    except ElementTree.ParseError as exc:
        raise GraphicsError(f"not valid XML: {exc}") from exc
    if local(root.tag) != "svg":
        raise GraphicsError(f"not an SVG image (root element <{local(root.tag)}>)")
    count = sum(1 for _ in root.iter())
    if count > limits().max_elements:
        raise GraphicsError(f"too many elements ({count:,}; the limit is {limits().max_elements:,})")
    return root


def length(value, reference: float = 0.0) -> float | None:
    """A length attribute in CSS pixels ("10mm", "2in", "50%" of reference); None when absent or unreadable."""
    if value is None:
        return None
    match = re.match(r"^\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*([a-zA-Z%]*)\s*$", str(value))
    if not match:
        return None
    number, unit = float(match.group(1)), match.group(2).lower()
    if unit == "%":
        return number * reference / 100 if reference else None
    if unit not in UNITS:
        return None
    return number * UNITS[unit]


def view_box(root) -> tuple[float, float, float, float] | None:
    parts = re.split(r"[\s,]+", (root.get("viewBox") or "").strip())
    if len(parts) != 4:
        return None
    try:
        box = tuple(float(p) for p in parts)
    except ValueError:
        return None
    if not all(math.isfinite(value) for value in box):
        return None
    return box if box[2] > 0 and box[3] > 0 else None


def _positive(value: float | None) -> float | None:
    """A usable size: finite and above zero (a negative, zero, NaN or infinite width counts as absent)."""
    return value if value is not None and 0 < value < float("inf") else None


def natural_size(root) -> tuple[float, float]:
    """Width and height in CSS pixels: width / height, else the viewBox, else the browsers' 300 x 150."""
    box = view_box(root)
    width, height = _positive(length(root.get("width"))), _positive(length(root.get("height")))
    if box:
        if width and not height:
            height = width * box[3] / box[2]
        elif height and not width:
            width = height * box[2] / box[3]
        width, height = width or box[2], height or box[3]
    return (_positive(width) or DEFAULT_SIZE[0]), (_positive(height) or DEFAULT_SIZE[1])
