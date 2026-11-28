"""The built-in rasterizer: colours, transforms, styles and the shapes drawn."""

from __future__ import annotations

import base64
import io
import math
import re

from engine.formats.graphics import guarded
from engine.formats.graphics import raster

from engine.formats.graphics.svg.parse import href_of, length, local, natural_size, parse_svg, view_box
from engine.formats.graphics.svg.sanitize import ANIMATION_TAGS, DATA_IMAGE
from engine.formats.graphics.svg.read import _text_of


# --------------------------------------------------------------------------- #
# The built-in rasterizer (basic shapes)
# --------------------------------------------------------------------------- #

INHERITED = ("fill", "stroke", "stroke-width", "fill-opacity", "stroke-opacity", "font-size", "font-family",
             "font-weight", "text-anchor", "fill-rule", "visibility", "color")
UNDRAWN = {"filter", "mask", "clipPath", "pattern", "marker", "foreignObject", "textPath", "switch"}
MAX_NESTING = 64                   # groups / <use> references followed inside one another
MAX_DRAWN_ELEMENTS = 200_000       # elements visited by one drawing: <use> can multiply a tiny file (a "use bomb")


def parse_colour(value: str | None, gradients: dict, current: str = "black"):
    """(r, g, b, a) of an SVG paint, None for none; a gradient gives its first stop colour."""
    from PIL import ImageColor

    if value is None:
        return None
    value = value.strip()
    if not value or value == "none" or value == "transparent":
        return None
    if value == "currentColor":
        value = current or "black"
    match = re.match(r"url\(\s*['\"]?#([^'\")]+)['\"]?\s*\)\s*(.*)", value)
    if match:
        stop = gradients.get(match.group(1))
        if stop:
            return stop
        return parse_colour(match.group(2) or None, gradients, current)
    try:
        colour = ImageColor.getrgb(value)
    except ValueError:
        return (0, 0, 0, 255)
    return colour if len(colour) == 4 else (*colour, 255)


def parse_transform(text: str | None) -> raster.Matrix:
    matrix = raster.IDENTITY
    for name, args in re.findall(r"(matrix|translate|scale|rotate|skewX|skewY)\s*\(([^)]*)\)", text or ""):
        values = [float(v) for v in re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", args)]
        if name == "matrix" and len(values) == 6:
            step = tuple(values)
        elif name == "translate" and values:
            step = raster.translate(values[0], values[1] if len(values) > 1 else 0.0)
        elif name == "scale" and values:
            step = raster.scale(values[0], values[1] if len(values) > 1 else None)
        elif name == "rotate" and values:
            step = raster.rotate(values[0], *(values[1:3] if len(values) >= 3 else ()))
        elif name == "skewX" and values:
            step = (1.0, 0.0, math.tan(math.radians(values[0])), 1.0, 0.0, 0.0)
        elif name == "skewY" and values:
            step = (1.0, math.tan(math.radians(values[0])), 0.0, 1.0, 0.0, 0.0)
        else:
            continue
        matrix = raster.multiply(matrix, step)
    return matrix


def _style(element, parent: dict) -> dict:
    style = {key: parent[key] for key in INHERITED if key in parent}
    style["opacity"] = parent.get("opacity", 1.0)
    for key in INHERITED + ("opacity", "display"):
        if element.get(key) is not None:
            style[key] = element.get(key)
    for declaration in (element.get("style") or "").split(";"):
        if ":" in declaration:
            key, value = (part.strip() for part in declaration.split(":", 1))
            if key in INHERITED or key in ("opacity", "display"):
                style[key] = value.replace("!important", "").strip()
    own = element.get("opacity")
    for declaration in (element.get("style") or "").split(";"):
        if declaration.strip().startswith("opacity"):
            own = declaration.split(":", 1)[-1]
    try:
        style["opacity"] = float(parent.get("opacity", 1.0)) * (float(own) if own is not None else 1.0)
    except ValueError:
        style["opacity"] = float(parent.get("opacity", 1.0))
    return style


def _number(element, name: str, reference: float = 0.0, default: float = 0.0) -> float:
    value = length(element.get(name), reference)
    return default if value is None else value


def _points(text: str | None) -> list[tuple[float, float]]:
    values = [float(v) for v in re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", text or "")]
    return list(zip(values[0::2], values[1::2]))


def _alpha(colour, *factors) -> tuple | None:
    if colour is None:
        return None
    alpha = colour[3]
    for factor in factors:
        try:
            alpha *= max(0.0, min(1.0, float(factor)))
        except (TypeError, ValueError):
            continue
    return (*colour[:3], int(round(alpha)))


class _Rasterizer:
    def __init__(self, root, width: int, height: int, background=None):
        self.root = root
        self.ids = {element.get("id"): element for element in root.iter() if element.get("id")}
        self.gradients = {}
        for element in root.iter():
            if local(element.tag) in ("linearGradient", "radialGradient") and element.get("id"):
                self.gradients[element.get("id")] = self._first_stop(element)
        self.painter = raster.Painter(width, height, parse_colour(background, {}) if background else None)
        self.skipped: set[str] = set()
        self.vw, self.vh = natural_size(root)
        self.depth = 0
        self.visited = 0

    def _first_stop(self, gradient, seen: int = 0):
        stops = [s for s in gradient if local(s.tag) == "stop"]
        if not stops and seen < 8:
            linked = self.ids.get(href_of(gradient)[1:]) if href_of(gradient).startswith("#") else None
            return self._first_stop(linked, seen + 1) if linked is not None else None
        if not stops:
            return None
        style = _style(stops[0], {})
        colour = parse_colour(stops[0].get("stop-color") or _declared(stops[0], "stop-color") or "black", {})
        return _alpha(colour, stops[0].get("stop-opacity") or _declared(stops[0], "stop-opacity") or 1,
                      style.get("opacity", 1))

    def run(self):
        width, height = self.painter.width, self.painter.height
        box = view_box(self.root) or (0.0, 0.0, self.vw, self.vh)
        sx, sy = width / box[2], height / box[3]
        if (self.root.get("preserveAspectRatio") or "").strip() != "none":
            sx = sy = min(sx, sy)
        offset_x = (width - box[2] * sx) / 2 - box[0] * sx
        offset_y = (height - box[3] * sy) / 2 - box[1] * sy
        base = (sx, 0.0, 0.0, sy, offset_x, offset_y)
        self.walk(self.root, base, _style(self.root, {"fill": "black"}))
        return self.painter.result(), self.skipped

    def walk(self, element, matrix, style) -> None:
        self.depth += 1
        try:
            if self.depth > MAX_NESTING:
                return
            for child in element:
                self.draw(child, matrix, style)
        finally:
            self.depth -= 1

    def draw(self, element, matrix, parent_style) -> None:
        self.visited += 1
        if self.visited > MAX_DRAWN_ELEMENTS:
            self.skipped.add(f"elements beyond the first {MAX_DRAWN_ELEMENTS:,} drawn (<use> references multiply them)")
            return
        name = local(element.tag)
        if name in ("defs", "title", "desc", "metadata", "style", "symbol", "linearGradient", "radialGradient",
                    "stop", "") or name.startswith("namedview"):
            return
        if name in UNDRAWN or name in ANIMATION_TAGS:
            self.skipped.add(name)
            return
        style = _style(element, parent_style)
        if style.get("display") == "none" or style.get("visibility") in ("hidden", "collapse"):
            return
        if element.get("filter") or element.get("mask") or element.get("clip-path"):
            self.skipped.add("filter / mask / clip-path attributes")
        matrix = raster.multiply(matrix, parse_transform(element.get("transform")))
        if name in ("g", "a", "svg"):
            if name == "svg" and element is not self.root:
                x, y = _number(element, "x", self.vw), _number(element, "y", self.vh)
                matrix = raster.multiply(matrix, raster.translate(x, y))
            self.walk(element, matrix, style)
            return
        if name == "use":
            target = self.ids.get(href_of(element)[1:]) if href_of(element).startswith("#") else None
            if target is not None and target is not element:
                shift = raster.translate(_number(element, "x", self.vw), _number(element, "y", self.vh))
                inner = raster.multiply(matrix, shift)
                if local(target.tag) == "symbol":
                    self.walk(target, inner, _style(target, style))
                else:
                    self.depth += 1                      # <use> chains (a -> b -> a) end at the nesting limit
                    try:
                        if self.depth <= MAX_NESTING:
                            self.draw(target, inner, style)
                    finally:
                        self.depth -= 1
            return
        if name == "image":
            self.image(element, matrix, style)
            return
        if name == "text":
            self.text(element, matrix, style)
            return
        geometry = self.geometry(name, element)
        if geometry is None:
            self.skipped.add(name)
            return
        subpaths, closed_shape = geometry
        opacity = style.get("opacity", 1.0)
        fill = parse_colour(style.get("fill", "black"), self.gradients, style.get("color", "black"))
        if closed_shape and fill is not None:
            self.painter.fill(subpaths, _alpha(fill, style.get("fill-opacity", 1), opacity), matrix)
        stroke = parse_colour(style.get("stroke"), self.gradients, style.get("color", "black"))
        if stroke is not None:
            width = length(style.get("stroke-width", "1"), self.vw) or 1.0
            self.painter.stroke(subpaths, _alpha(stroke, style.get("stroke-opacity", 1), opacity), width, matrix)

    def geometry(self, name: str, element):
        """(sub-paths, fillable) of a basic shape; None when the element is not a shape."""
        vw, vh = self.vw, self.vh
        if name == "rect":
            rx = length(element.get("rx"), vw)
            ry = length(element.get("ry"), vh)
            rx, ry = (rx if rx is not None else ry or 0.0), (ry if ry is not None else rx or 0.0)
            return raster.rect_path(_number(element, "x", vw), _number(element, "y", vh), _number(element, "width", vw),
                                    _number(element, "height", vh), rx, ry), True
        if name == "circle":
            r = _number(element, "r", (vw + vh) / 2)
            return (raster.ellipse_path(_number(element, "cx", vw), _number(element, "cy", vh), r, r) if r > 0 else []), True
        if name == "ellipse":
            rx, ry = _number(element, "rx", vw), _number(element, "ry", vh)
            return (raster.ellipse_path(_number(element, "cx", vw), _number(element, "cy", vh), rx, ry)
                    if rx > 0 and ry > 0 else []), True
        if name == "line":
            return [raster.SubPath([(_number(element, "x1", vw), _number(element, "y1", vh)),
                                    (_number(element, "x2", vw), _number(element, "y2", vh))])], False
        if name in ("polyline", "polygon"):
            points = _points(element.get("points"))
            return [raster.SubPath(points, name == "polygon")], True
        if name == "path":
            try:
                return raster.parse_path(element.get("d") or ""), True
            except (ValueError, IndexError):
                self.skipped.add("unreadable path data")
                return [], False
        return None

    def text(self, element, matrix, style) -> None:
        """A <text>: its own characters at (x, y), then each <tspan> at its x / y / dx / dy (lines of text)."""
        x = _number(element, "x", self.vw) + _number(element, "dx", self.vw)
        y = _number(element, "y", self.vh) + _number(element, "dy", self.vh)
        pieces = [(element, (element.text or "").strip(), x, y, style)]
        for child in element:
            if local(child.tag) != "tspan":
                continue
            child_style = _style(child, style)
            size = length(child_style.get("font-size", "16"), 16) or 16.0
            x = _number(child, "x", self.vw, x) + _number(child, "dx", self.vw)
            y = _number(child, "y", self.vh, y) + (length(child.get("dy"), size) or 0.0)
            pieces.append((child, _text_of(child), x, y, child_style))
            if (child.tail or "").strip():
                pieces.append((child, child.tail.strip(), x, y, style))
        if len(pieces) > 1 and all(child.get("x") is None and child.get("y") is None and child.get("dy") is None
                                   for child, *_ in pieces[1:]):
            pieces = [(element, _text_of(element), pieces[0][2], pieces[0][3], style)]   # one run of text
        for _owner, content, px, py, own in pieces:
            if not content:
                continue
            size = length(own.get("font-size", "16"), 16) or 16.0
            fill = parse_colour(own.get("fill", "black"), self.gradients, own.get("color", "black"))
            bold = str(own.get("font-weight", "")).strip() in ("bold", "bolder", "600", "700", "800", "900")
            self.painter.text(px, py, content, size, _alpha(fill, own.get("fill-opacity", 1), own.get("opacity", 1)),
                              matrix, own.get("text-anchor", "start"), bold)

    def image(self, element, matrix, style) -> None:
        from PIL import Image

        reference = href_of(element)
        if not DATA_IMAGE.match(reference) or reference.lower().startswith("data:image/svg"):
            self.skipped.add("linked images")
            return
        try:
            payload = reference.split(",", 1)[1]
            raw = base64.b64decode(payload) if ";base64" in reference[:64] else payload.encode("latin-1")
            picture = Image.open(io.BytesIO(raw))
            picture.load()
        except (ValueError, OSError):
            self.skipped.add("unreadable embedded images")
            return
        width = length(element.get("width"), self.vw) or picture.width
        height = length(element.get("height"), self.vh) or picture.height
        self.painter.paste(picture, _number(element, "x", self.vw), _number(element, "y", self.vh), width, height,
                           matrix, float(style.get("opacity", 1.0)))


def _declared(element, name: str) -> str | None:
    for declaration in (element.get("style") or "").split(";"):
        if ":" in declaration and declaration.split(":", 1)[0].strip() == name:
            return declaration.split(":", 1)[1].strip()
    return None


@guarded
def rasterize(data: bytes | str, width: int, height: int, background: str | None = None):
    """(RGBA image, kinds of things not drawn) of an SVG by CarlEgid's built-in rasterizer."""
    root = parse_svg(data)
    return _Rasterizer(root, width, height, background).run()
