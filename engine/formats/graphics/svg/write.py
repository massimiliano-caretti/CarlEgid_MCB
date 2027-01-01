"""Writing an SVG from a spec of shapes and gradients (create_svg)."""

from __future__ import annotations

import re
from xml.sax.saxutils import escape, quoteattr

from engine.formats.graphics import GraphicsError
from engine.formats.graphics import raster

from engine.formats.graphics.svg.parse import SVG_NS, parse_svg
from engine.formats.graphics.svg.rasterize import _points
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    pass


# --------------------------------------------------------------------------- #
# Writing (create_svg)
# --------------------------------------------------------------------------- #

SHAPE_TYPES = ("rect", "circle", "ellipse", "line", "polyline", "polygon", "path", "text", "group")
PAINT = re.compile(r"^(none|transparent|currentColor|#[0-9a-fA-F]{3,8}|[a-zA-Z]{3,30}|"
                   r"(rgb|rgba|hsl|hsla)\(\s*[-\d.%\s,/]+\)|url\(#[\w.-]{1,80}\))$")
MAX_SHAPES = 20_000
NUMERIC = {"x", "y", "width", "height", "rx", "ry", "cx", "cy", "r", "x1", "y1", "x2", "y2", "stroke_width",
           "opacity", "fill_opacity", "stroke_opacity", "font_size", "rotate"}
ATTRIBUTE_NAMES = {"stroke_width": "stroke-width", "fill_opacity": "fill-opacity", "stroke_opacity": "stroke-opacity",
                   "font_size": "font-size", "font_family": "font-family", "font_weight": "font-weight",
                   "anchor": "text-anchor", "dash": "stroke-dasharray", "linecap": "stroke-linecap",
                   "linejoin": "stroke-linejoin", "fill_rule": "fill-rule"}
GEOMETRY = {"rect": ("x", "y", "width", "height", "rx", "ry"), "circle": ("cx", "cy", "r"),
            "ellipse": ("cx", "cy", "rx", "ry"), "line": ("x1", "y1", "x2", "y2"), "text": ("x", "y")}


def _num(value, key: str) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise GraphicsError(f"{key} must be a number, not {value!r}") from None
    if number != number or abs(number) > 1e7:
        raise GraphicsError(f"{key} is out of range: {value!r}")
    return f"{number:.4f}".rstrip("0").rstrip(".") or "0"


def _paint(value, key: str) -> str:
    text = str(value).strip()
    if not PAINT.match(text):
        raise GraphicsError(f"{key}: {value!r} is not a colour (#rrggbb, a name, rgb(...), none or url(#gradient))")
    return text


def _points_attr(points, key: str) -> str:
    if isinstance(points, str):
        pairs = _points(points)
    else:
        try:
            pairs = [(float(p[0]), float(p[1])) for p in points]
        except (TypeError, ValueError, IndexError):
            raise GraphicsError(f"{key}: points must be [[x, y], ...]") from None
    if len(pairs) < 2:
        raise GraphicsError(f"{key}: at least two points")
    return " ".join(f"{_num(x, key)},{_num(y, key)}" for x, y in pairs)


def _shape(shape: dict, position: str, counter: list[int], notes: list[str], depth: int = 0) -> str:
    counter[0] += 1
    if counter[0] > MAX_SHAPES:
        raise GraphicsError(f"too many shapes (at most {MAX_SHAPES})")
    if not isinstance(shape, dict):
        raise GraphicsError(f"{position}: a shape is an object, e.g. {{\"type\": \"rect\", ...}}")
    kind = str(shape.get("type") or "").lower()
    if kind not in SHAPE_TYPES:
        raise GraphicsError(f"{position}: unknown type {kind!r} ({', '.join(SHAPE_TYPES)})")
    attributes: list[tuple[str, str]] = []
    for key in GEOMETRY.get(kind, ()):
        if shape.get(key) is not None:
            attributes.append((key, _num(shape[key], f"{position}.{key}")))
    if kind in ("polyline", "polygon"):
        attributes.append(("points", _points_attr(shape.get("points"), f"{position}.points")))
    if kind == "path":
        d = str(shape.get("d") or "")
        try:
            raster.parse_path(d)
        except (ValueError, IndexError) as exc:
            raise GraphicsError(f"{position}.d: not valid path data ({exc})") from None
        if not d.strip() or len(d) > 2_000_000:
            raise GraphicsError(f"{position}.d: path data missing or too long")
        attributes.append(("d", " ".join(d.split())))
    for key in ("fill", "stroke"):
        if shape.get(key) is not None:
            attributes.append((key, _paint(shape[key], f"{position}.{key}")))
    if kind in ("line", "polyline") and shape.get("stroke") is None:
        attributes.append(("stroke", "black"))
    if kind == "polyline" and shape.get("fill") is None:
        attributes.append(("fill", "none"))
    for key in ("stroke_width", "opacity", "fill_opacity", "stroke_opacity", "font_size"):
        if shape.get(key) is not None:
            attributes.append((ATTRIBUTE_NAMES[key], _num(shape[key], f"{position}.{key}")))
    for key, allowed in (("anchor", r"^(start|middle|end)$"), ("font_weight", r"^(normal|bold|lighter|bolder|\d00)$"),
                         ("linecap", r"^(butt|round|square)$"), ("linejoin", r"^(miter|round|bevel)$"),
                         ("fill_rule", r"^(nonzero|evenodd)$"), ("dash", r"^[\d.,\s]{1,80}$"),
                         ("font_family", r"^[\w\s,'\"-]{1,120}$")):
        if shape.get(key) is not None:
            value = str(shape[key]).strip()
            if not re.match(allowed, value):
                raise GraphicsError(f"{position}.{key}: {value!r} is not allowed")
            attributes.append((ATTRIBUTE_NAMES[key], value))
    transform = []
    if shape.get("transform"):
        text = str(shape["transform"])
        if not re.match(r"^[\w\s(),.+-]{1,400}$", text):
            raise GraphicsError(f"{position}.transform: not a transform list")
        transform.append(text)
    if shape.get("rotate") is not None:
        cx = shape.get("cx", shape.get("x", 0))
        cy = shape.get("cy", shape.get("y", 0))
        if kind == "rect" and shape.get("width") is not None and shape.get("height") is not None:
            cx = float(shape.get("x", 0)) + float(shape["width"]) / 2
            cy = float(shape.get("y", 0)) + float(shape["height"]) / 2
        transform.append(f"rotate({_num(shape['rotate'], position)} {_num(cx, position)} {_num(cy, position)})")
    if transform:
        attributes.append(("transform", " ".join(transform)))
    if shape.get("id"):
        identifier = str(shape["id"])
        if not re.match(r"^[A-Za-z_][\w.-]{0,80}$", identifier):
            raise GraphicsError(f"{position}.id: {identifier!r} is not a valid id")
        attributes.append(("id", identifier))
    unknown = set(shape) - set(GEOMETRY.get(kind, ())) - set(ATTRIBUTE_NAMES) - NUMERIC - {
        "type", "points", "d", "fill", "stroke", "transform", "id", "text", "shapes", "title"}
    if unknown:
        notes.append(f"{position}: ignored {', '.join(sorted(unknown))}")
    rendered = "".join(f" {name}={quoteattr(value)}" for name, value in attributes)
    tag = "g" if kind == "group" else kind
    inner = ""
    if shape.get("title"):
        inner += f"<title>{escape(str(shape['title'])[:300])}</title>"
    if kind == "text":
        text = str(shape.get("text") or "")
        if not text:
            raise GraphicsError(f"{position}: a text shape needs \"text\"")
        lines = text.split("\n")
        if len(lines) == 1:
            inner += escape(text[:5000])
        else:
            size = float(shape.get("font_size") or 16)
            x = _num(shape.get("x", 0), position)
            inner += "".join(f"<tspan x={quoteattr(x)} dy={quoteattr(_num(0 if i == 0 else size * 1.2, position))}>"
                             f"{escape(line[:2000])}</tspan>" for i, line in enumerate(lines[:200]))
    elif kind == "group":
        if depth > 32:
            raise GraphicsError(f"{position}: groups nested too deeply")
        children = shape.get("shapes") or []
        if not isinstance(children, list):
            raise GraphicsError(f"{position}.shapes must be a list")
        inner += "".join(_shape(child, f"{position}.shapes[{i}]", counter, notes, depth + 1)
                         for i, child in enumerate(children))
    return f"<{tag}{rendered}>{inner}</{tag}>" if inner else f"<{tag}{rendered}/>"


def _gradient(spec: dict, position: str) -> str:
    if not isinstance(spec, dict) or not re.match(r"^[A-Za-z_][\w.-]{0,80}$", str(spec.get("id") or "")):
        raise GraphicsError(f"{position}: a gradient needs an id (letters, digits, _ . -)")
    kind = "radialGradient" if str(spec.get("type") or "linear").lower() == "radial" else "linearGradient"
    attributes = [("id", str(spec["id"]))]
    keys = ("cx", "cy", "r", "fx", "fy") if kind == "radialGradient" else ("x1", "y1", "x2", "y2")
    for key in keys:
        if spec.get(key) is not None:
            value = str(spec[key]).strip()
            if not re.match(r"^-?[\d.]{1,12}%?$", value):
                raise GraphicsError(f"{position}.{key}: a number or a percentage")
            attributes.append((key, value))
    stops = spec.get("stops") or []
    if not isinstance(stops, list) or len(stops) < 2:
        raise GraphicsError(f"{position}: at least two stops [[offset 0-1, colour], ...]")
    rendered_stops = []
    for index, stop in enumerate(stops[:64]):
        try:
            offset, colour = stop[0], stop[1]
        except (TypeError, IndexError, KeyError):
            raise GraphicsError(f"{position}.stops[{index}]: [offset, colour]") from None
        rendered_stops.append(f"<stop offset={quoteattr(_num(offset, position))} "
                              f"stop-color={quoteattr(_paint(colour, position))}/>")
    rendered = "".join(f" {name}={quoteattr(value)}" for name, value in attributes)
    return f"<{kind}{rendered}>{''.join(rendered_stops)}</{kind}>"


def build_svg(spec: dict) -> tuple[str, list[str]]:
    """(SVG text, notes) of create_svg's description: width, height, background, view_box, gradients, shapes."""
    if not isinstance(spec, dict):
        raise GraphicsError("give the drawing as an object: {width, height, shapes: [...]}")
    width = float(_num(spec.get("width") or 800, "width"))
    height = float(_num(spec.get("height") or 600, "height"))
    if not (1 <= width <= 20000 and 1 <= height <= 20000):
        raise GraphicsError("width and height must be between 1 and 20000")
    shapes = spec.get("shapes")
    if not isinstance(shapes, list) or not shapes:
        raise GraphicsError("shapes: a non-empty list of shapes")
    notes: list[str] = []
    box = spec.get("view_box") or spec.get("viewBox")
    if box:
        values = box if isinstance(box, list) else re.split(r"[\s,]+", str(box).strip())
        if len(values) != 4:
            raise GraphicsError("view_box: four numbers (min-x min-y width height)")
        box_text = " ".join(_num(v, "view_box") for v in values)
    else:
        box_text = f"0 0 {width:g} {height:g}"
    parts = [f'<svg xmlns="{SVG_NS}" width="{width:g}" height="{height:g}" viewBox="{box_text}">']
    if spec.get("title"):
        parts.append(f"<title>{escape(str(spec['title'])[:300])}</title>")
    gradients = spec.get("gradients") or []
    if gradients:
        if not isinstance(gradients, list):
            raise GraphicsError("gradients must be a list")
        parts.append("<defs>" + "".join(_gradient(g, f"gradients[{i}]") for i, g in enumerate(gradients[:200]))
                     + "</defs>")
    if spec.get("background"):
        parts.append(f'<rect x="0" y="0" width="100%" height="100%" fill={quoteattr(_paint(spec["background"], "background"))}/>')
    counter = [0]
    parts += [_shape(shape, f"shapes[{index}]", counter, notes) for index, shape in enumerate(shapes)]
    parts.append("</svg>")
    text = "\n".join(parts) + "\n"
    parse_svg(text)                                  # what is written is always well-formed SVG
    return text, notes
