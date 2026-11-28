"""
SVG: reading, sanitising, writing (create_svg) and PNG rendering.

Reading (read_svg): the file is untrusted XML: entity declarations refused (format_safety.check_xml), .svgz inflated
with a cap, the element count bounded. Reported: the size (width / height with units, viewBox), the elements by
kind, the text (text / tspan / textPath, title, desc), Inkscape / Illustrator layers, fonts, gradients / filters /
masks, animations (SMIL, CSS keyframes), embedded raster images (data: URIs: format and size) and EXTERNAL
references (linked images, stylesheets, fonts), scripts and event-handler attributes — reported, never run.

Sanitising (sanitized): before any drawing the SVG loses scripts, event handlers, iframes / objects / embeds,
foreign HTML media, every reference that is not internal (#id) or an embedded image (data:image/...), CSS @import
and url(...) to anything but #id. What the browser receives cannot run code or reach the network or a local file.

Rendering (render_png): with graphics.svg_renderer auto, CarlEgid's headless browser (Playwright driving Chromium /
Chrome, engine/integrations/browser/backend.detect_backend): the sanitised SVG is shown as an <img> (the SVG-as-image mode of
browsers, where scripts and external loads are disabled by the browser itself) in a page with JavaScript off,
offline, every request aborted. Without a browser (or svg_renderer builtin) CarlEgid's own rasterizer (raster.py)
draws the basic shapes and says what it skipped.

Writing (build_svg): create_svg's JSON (canvas size, background, shapes: rect, circle, ellipse, line, polyline,
polygon, path, text, group; linear / radial gradients) -> a standalone SVG; every value is validated and escaped.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: parse, sanitize, read, rasterize, render, write. Every name of the old module stays
# importable from here: its imports, then its definitions (re-exports).
import asyncio
import base64
import gzip
import io
import logging
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree
from xml.sax.saxutils import escape, quoteattr

from engine.formats.graphics import GraphicsError, check_size, guarded, limits
from engine.formats.graphics import raster

from engine.formats.graphics.svg.parse import (
    DEFAULT_SIZE,
    INKSCAPE_NS,
    MAX_SVGZ_BYTES,
    SHAPE_TAGS,
    SVG_NS,
    UNITS,
    XLINK_NS,
    _positive,
    href_of,
    length,
    local,
    logger,
    natural_size,
    parse_svg,
    svg_bytes,
    view_box,
)
from engine.formats.graphics.svg.sanitize import (
    ANIMATION_TAGS,
    DATA_IMAGE,
    EXTERNAL_URL,
    REMOVED_TAGS,
    _clean_css,
    _safe_reference,
    sanitize_tree,
    sanitized,
)
from engine.formats.graphics.svg.read import (
    MAX_TEXT_ITEMS,
    SvgInfo,
    _size_text,
    _text_of,
    describe,
    read_svg,
    read_svg_data,
    short_description,
)
from engine.formats.graphics.svg.rasterize import (
    INHERITED,
    MAX_DRAWN_ELEMENTS,
    MAX_NESTING,
    UNDRAWN,
    _Rasterizer,
    _alpha,
    _declared,
    _number,
    _points,
    _style,
    parse_colour,
    parse_transform,
    rasterize,
)
from engine.formats.graphics.svg.render import (
    BROWSER_TIMEOUT_S,
    Rendered,
    browser_executable,
    output_size,
    render_png,
)
from engine.formats.graphics.svg.write import (
    ATTRIBUTE_NAMES,
    GEOMETRY,
    MAX_SHAPES,
    NUMERIC,
    PAINT,
    SHAPE_TYPES,
    _gradient,
    _num,
    _paint,
    _points_attr,
    _shape,
    build_svg,
)


# Names that tests patch: they live in ONE module (the one that defines them) and are always read from it, so a
# patch of that module is seen by every reader, here included (`from <this package> import name` reads it at call
# time through __getattr__).
_PATCHED = {
    "render_with_browser": "render",
}


def __getattr__(name):
    if name in _PATCHED:
        import importlib
        return getattr(importlib.import_module(f"{__name__}.{_PATCHED[name]}"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(_PATCHED))
