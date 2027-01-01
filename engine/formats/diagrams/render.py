"""
Drawing a laid-out diagram (layout.py) as SVG and as PNG (Pillow): the same geometry for both.

SVG: colours are CSS variables on the root (class "gdg") with a light palette, a dark one under
prefers-color-scheme: dark, and the web interface's canvas panel overriding them with its own theme colours
(interface/css/canvas.css): the drawing reads in light and dark. Arrow heads are drawn as shapes at the line ends
(not SVG markers), the same in the PNG. Text is escaped; the SVG has no scripts, links or external references.

PNG: drawn at `scale` (2 by default: sharp on high-density screens), bounded by max_px on the longer side, light or
dark palette.
"""

from __future__ import annotations

import math
import re
from html import escape as _html_escape
from pathlib import Path

from engine.formats.diagrams.layout import FONT_SIZE, LINE_H, Box, Layout, Route, class_lines, text_width
from engine.formats.diagrams.model import Graph

FONT_FAMILY = "DejaVu Sans, Verdana, Helvetica, Arial, sans-serif"
PALETTES = {
    "light": {"bg": "#ffffff", "fill": "#f3f6fb", "stroke": "#4a5568", "text": "#1a202c", "edge": "#5a6577",
              "group": "#eef1f6", "note": "#fff4c2", "muted": "#8a94a6", "label": "#ffffff", "solid": "#2d3748"},
    "dark": {"bg": "#1e1f22", "fill": "#2b3038", "stroke": "#a3aec2", "text": "#e8eaed", "edge": "#a7b0c0",
             "group": "#26292f", "note": "#4b4322", "muted": "#7f8796", "label": "#1e1f22", "solid": "#d7dce5"},
}
HEAD_LENGTH = 11.0
HEAD_WIDTH = 7.0
XML_FORBIDDEN = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def escape(text: str) -> str:
    """Text for the SVG: escaped, without the characters XML 1.0 forbids (they would make the file unreadable)."""
    return _html_escape(XML_FORBIDDEN.sub("", str(text)))


def _css() -> str:
    def variables(palette: dict) -> str:
        return ";".join(f"--gdg-{k}:{v}" for k, v in palette.items())
    return (f".gdg{{{variables(PALETTES['light'])}}}"
            f"@media (prefers-color-scheme: dark){{.gdg{{{variables(PALETTES['dark'])}}}}}"
            ".gdg .bg{fill:var(--gdg-bg)}"
            ".gdg .n{fill:var(--gdg-fill);stroke:var(--gdg-stroke);stroke-width:1.4}"
            ".gdg .t{fill:var(--gdg-text)}"
            ".gdg .m{fill:var(--gdg-muted)}"
            ".gdg .e{fill:none;stroke:var(--gdg-edge);stroke-width:1.4}"
            ".gdg .dashed{stroke-dasharray:6 4}.gdg .dotted{stroke-dasharray:2 3}.gdg .thick{stroke-width:2.8}"
            ".gdg .g{fill:var(--gdg-group);stroke:var(--gdg-muted);stroke-dasharray:4 3}"
            ".gdg .note{fill:var(--gdg-note);stroke:var(--gdg-stroke)}"
            ".gdg .lb{fill:var(--gdg-label);opacity:.9}"
            ".gdg .s{fill:var(--gdg-solid);stroke:var(--gdg-solid)}"
            ".gdg .hf{fill:var(--gdg-edge);stroke:var(--gdg-edge);stroke-width:1.2}"
            ".gdg .ho{fill:var(--gdg-bg);stroke:var(--gdg-edge);stroke-width:1.2}"
            ".gdg .hl{fill:none;stroke:var(--gdg-edge);stroke-width:1.4}"
            ".gdg .life{stroke:var(--gdg-muted);stroke-dasharray:5 4;fill:none}"
            ".gdg .frame{fill:none;stroke:var(--gdg-stroke);stroke-width:1.2}"
            ".gdg .sep{stroke:var(--gdg-stroke);stroke-width:1}")


# ---------------------------------------------------------------------------
# Geometry shared by both backends
# ---------------------------------------------------------------------------

def head_shape(tip: tuple[float, float], before: tuple[float, float], kind: str) -> tuple[str, list, tuple[float, float]]:
    """(primitive, points, where the line must stop) of an edge end: polygon (filled / hollow), lines, circle."""
    dx, dy = tip[0] - before[0], tip[1] - before[1]
    length = math.hypot(dx, dy) or 1.0
    ux, uy = dx / length, dy / length
    px, py = -uy, ux

    def at(back: float, side: float) -> tuple[float, float]:
        return tip[0] - ux * back + px * side, tip[1] - uy * back + py * side
    if kind == "arrow":
        return "filled", [tip, at(HEAD_LENGTH, HEAD_WIDTH / 1.6), at(HEAD_LENGTH, -HEAD_WIDTH / 1.6)], at(HEAD_LENGTH * 0.8, 0)
    if kind == "open":
        return "lines", [at(HEAD_LENGTH, HEAD_WIDTH / 1.4), tip, at(HEAD_LENGTH, -HEAD_WIDTH / 1.4)], tip
    if kind == "triangle":
        return "hollow", [tip, at(HEAD_LENGTH + 3, HEAD_WIDTH), at(HEAD_LENGTH + 3, -HEAD_WIDTH)], at(HEAD_LENGTH + 3, 0)
    if kind in ("diamond", "odiamond"):
        shape = [tip, at(HEAD_LENGTH, HEAD_WIDTH / 1.3), at(2 * HEAD_LENGTH, 0), at(HEAD_LENGTH, -HEAD_WIDTH / 1.3)]
        return ("filled" if kind == "diamond" else "hollow"), shape, at(2 * HEAD_LENGTH, 0)
    if kind == "circle":
        centre = at(5, 0)
        return "circle", [centre, (5.0, 5.0)], at(10, 0)
    if kind == "cross":
        a, b = at(HEAD_LENGTH, 6), at(0, -6)
        c, d = at(HEAD_LENGTH, -6), at(0, 6)
        return "cross", [a, b, c, d], tip
    return "none", [], tip


def node_outline(shape: str, box: Box) -> tuple[str, list]:
    """The outline of a node: ("polygon", points) / ("rect", radius) / ("ellipse", None) / special kinds."""
    x, y, w, h = box.x, box.y, box.w, box.h
    if shape == "diamond":
        return "polygon", [(x + w / 2, y), (x + w, y + h / 2), (x + w / 2, y + h), (x, y + h / 2)]
    if shape == "hexagon":
        d = min(16.0, w / 4)
        return "polygon", [(x + d, y), (x + w - d, y), (x + w, y + h / 2), (x + w - d, y + h), (x + d, y + h),
                           (x, y + h / 2)]
    if shape == "parallelogram":
        d = min(16.0, w / 4)
        return "polygon", [(x + d, y), (x + w, y), (x + w - d, y + h), (x, y + h)]
    if shape == "trapezoid":
        d = min(16.0, w / 4)
        return "polygon", [(x + d, y), (x + w - d, y), (x + w, y + h), (x, y + h)]
    if shape == "flag":
        d = min(14.0, w / 4)
        return "polygon", [(x, y), (x + w, y), (x + w - d, y + h / 2), (x + w, y + h), (x, y + h)]
    if shape == "note":
        d = 10.0
        return "polygon", [(x, y), (x + w - d, y), (x + w, y + d), (x + w, y + h), (x, y + h)]
    if shape in ("ellipse", "circle", "doublecircle", "start", "end"):
        return "ellipse", []
    if shape == "round":
        return "rect", [min(10.0, h / 3)]
    if shape == "stadium":
        return "rect", [h / 2]
    if shape in ("text", "actor", "fork"):
        return shape, []
    if shape == "cylinder":
        return "cylinder", []
    return "rect", [0.0 if shape not in ("class", "entity") else 3.0]


def _text_lines(text: str) -> list[str]:
    return str(text).split("\n") if text else []


def _actor_lines(box: Box) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    cx, top = box.cx, box.y + 2
    return [((cx, top + 16), (cx, top + 32)), ((cx - 11, top + 21), (cx + 11, top + 21)),
            ((cx, top + 32), (cx - 9, top + 46)), ((cx, top + 32), (cx + 9, top + 46))]


# ---------------------------------------------------------------------------
# SVG
# ---------------------------------------------------------------------------

def _fmt(value: float) -> str:
    return f"{value:.1f}".rstrip("0").rstrip(".")


def _pts(points) -> str:
    return " ".join(f"{_fmt(x)},{_fmt(y)}" for x, y in points)


def _svg_text(lines: list[str], cx: float, top: float, anchor: str = "middle", css: str = "t") -> str:
    if not lines:
        return ""
    spans = "".join(f'<tspan x="{_fmt(cx)}" y="{_fmt(top + (i + 1) * LINE_H - 4)}">{escape(line)}</tspan>'
                    for i, line in enumerate(lines))
    return f'<text class="{css}" text-anchor="{anchor}">{spans}</text>'


def _svg_head(route_points, kind: str, at_end: bool) -> tuple[str, tuple[float, float]]:
    if kind == "none" or len(route_points) < 2:
        return "", route_points[-1] if at_end else route_points[0]
    tip, before = (route_points[-1], route_points[-2]) if at_end else (route_points[0], route_points[1])
    primitive, points, stop = head_shape(tip, before, kind)
    if primitive == "filled":
        return f'<polygon class="hf" points="{_pts(points)}"/>', stop
    if primitive == "hollow":
        return f'<polygon class="ho" points="{_pts(points)}"/>', stop
    if primitive == "lines":
        return f'<polyline class="hl" points="{_pts(points)}"/>', stop
    if primitive == "circle":
        (cx, cy), (r, _) = points
        return f'<circle class="ho" cx="{_fmt(cx)}" cy="{_fmt(cy)}" r="{_fmt(r)}"/>', stop
    a, b, c, d = points
    return (f'<polyline class="hl" points="{_pts([a, b])}"/><polyline class="hl" points="{_pts([c, d])}"/>', stop)


def _svg_route(route: Route) -> list[str]:
    if route.style == "invisible" or len(route.points) < 2:
        return []
    points = list(route.points)
    head, end = _svg_head(points, route.head, True)
    tail, start = _svg_head(points, route.tail, False)
    points[-1], points[0] = end, start
    css = "e" + (f" {route.style}" if route.style in ("dashed", "dotted", "thick") else "")
    parts = [f'<polyline class="{css}" points="{_pts(points)}"/>', head, tail]
    if route.label and route.label_box:
        box = route.label_box
        parts.append(f'<rect class="lb" x="{_fmt(box.x)}" y="{_fmt(box.y)}" width="{_fmt(box.w)}" '
                     f'height="{_fmt(box.h)}" rx="3"/>')
        lines = _text_lines(route.label)
        parts.append(_svg_text(lines, box.cx, box.cy - len(lines) * LINE_H / 2))
    for spot, text in ((route.head_label_at, route.head_label), (route.tail_label_at, route.tail_label)):
        if spot and text:
            parts.append(f'<text class="m" x="{_fmt(spot[0])}" y="{_fmt(spot[1])}" font-size="12">{escape(text)}</text>')
    return parts


def _svg_node(node, box: Box) -> list[str]:
    kind, data = node_outline(node.shape, box)
    x, y, w, h = box.x, box.y, box.w, box.h
    parts: list[str] = []
    if kind == "polygon":
        parts.append(f'<polygon class="n" points="{_pts(data)}"/>')
    elif kind == "rect":
        parts.append(f'<rect class="n" x="{_fmt(x)}" y="{_fmt(y)}" width="{_fmt(w)}" height="{_fmt(h)}" '
                     f'rx="{_fmt(data[0])}"/>')
        if node.shape == "subroutine":
            parts.append(f'<polyline class="sep" points="{_pts([(x + 8, y), (x + 8, y + h)])}"/>'
                         f'<polyline class="sep" points="{_pts([(x + w - 8, y), (x + w - 8, y + h)])}"/>')
    elif kind == "ellipse":
        css = "s" if node.shape == "start" else "n"
        parts.append(f'<ellipse class="{css}" cx="{_fmt(box.cx)}" cy="{_fmt(box.cy)}" rx="{_fmt(w / 2)}" '
                     f'ry="{_fmt(h / 2)}"/>')
        if node.shape in ("doublecircle", "end"):
            inner = 4.0 if node.shape == "doublecircle" else 5.0
            css = "n" if node.shape == "doublecircle" else "s"
            parts.append(f'<ellipse class="{css}" cx="{_fmt(box.cx)}" cy="{_fmt(box.cy)}" rx="{_fmt(w / 2 - inner)}" '
                         f'ry="{_fmt(h / 2 - inner)}"/>')
    elif kind == "cylinder":
        ry = min(8.0, h / 6)
        parts.append(f'<path class="n" d="M{_fmt(x)},{_fmt(y + ry)} A{_fmt(w / 2)},{_fmt(ry)} 0 0 1 {_fmt(x + w)},'
                     f'{_fmt(y + ry)} V{_fmt(y + h - ry)} A{_fmt(w / 2)},{_fmt(ry)} 0 0 1 {_fmt(x)},{_fmt(y + h - ry)} Z"/>'
                     f'<path class="e" d="M{_fmt(x)},{_fmt(y + ry)} A{_fmt(w / 2)},{_fmt(ry)} 0 0 0 {_fmt(x + w)},'
                     f'{_fmt(y + ry)}"/>')
    elif kind == "fork":
        parts.append(f'<rect class="s" x="{_fmt(x)}" y="{_fmt(y)}" width="{_fmt(w)}" height="{_fmt(h)}" rx="2"/>')
    elif kind == "actor":
        cx = box.cx
        parts.append(f'<circle class="n" cx="{_fmt(cx)}" cy="{_fmt(y + 10)}" r="8"/>')
        parts += [f'<polyline class="e" points="{_pts([a, b])}"/>' for a, b in _actor_lines(box)]
        parts.append(_svg_text(_text_lines(node.text), cx, y + 50))
        return parts
    if node.shape in ("class", "entity") or (node.members and node.shape not in ("start", "end", "fork")):
        header, members = class_lines(node)
        parts.append(_svg_text(header, box.cx, y + 4))
        separator = y + len(header) * LINE_H + 10
        parts.append(f'<polyline class="sep" points="{_pts([(x, separator), (x + w, separator)])}"/>')
        if members:
            parts.append(_svg_text(members, x + 10, separator + 2, anchor="start"))
        return parts
    if node.shape not in ("start", "end", "fork"):
        lines = _text_lines(node.text)
        parts.append(_svg_text(lines, box.cx, box.cy - len(lines) * LINE_H / 2))
    return parts


def to_svg(graph: Graph, layout: Layout) -> str:
    width, height = math.ceil(layout.width), math.ceil(layout.height)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" class="gdg" width="{width}" height="{height}" '
             f'viewBox="0 0 {width} {height}" font-family="{FONT_FAMILY}" font-size="{FONT_SIZE}">',
             f"<style>{_css()}</style>",
             f'<rect class="bg" x="0" y="0" width="{width}" height="{height}"/>']
    if layout.title and layout.title_box:
        parts.append(_svg_text(_text_lines(layout.title), layout.width / 2, layout.title_box.y))
    depth = {cid: len(graph.cluster_chain(cid)) for cid in graph.clusters}
    for cid in sorted(layout.clusters, key=lambda c: depth.get(c, 0)):
        box = layout.clusters[cid]
        parts.append(f'<rect class="g" x="{_fmt(box.x)}" y="{_fmt(box.y)}" width="{_fmt(box.w)}" '
                     f'height="{_fmt(box.h)}" rx="6"/>')
        label = graph.clusters[cid].label if cid in graph.clusters else cid
        parts.append(_svg_text(_text_lines(label)[:1], box.x + 8, box.y + 1, anchor="start", css="m"))
    for frame in layout.frames:
        box = frame.box
        tag_w = text_width(frame.kind) + 16
        parts.append(f'<rect class="frame" x="{_fmt(box.x)}" y="{_fmt(box.y)}" width="{_fmt(box.w)}" height="{_fmt(box.h)}"/>')
        parts.append(f'<polygon class="n" points="{_pts([(box.x, box.y), (box.x + tag_w, box.y), (box.x + tag_w, box.y + 14), (box.x + tag_w - 8, box.y + 22), (box.x, box.y + 22)])}"/>')
        parts.append(_svg_text([frame.kind], box.x + 6, box.y + 1, anchor="start"))
        if frame.label:
            parts.append(_svg_text([f"[{frame.label}]"], box.x + tag_w + 8, box.y + 1, anchor="start", css="m"))
        for y, label in frame.sections:
            parts.append(f'<polyline class="e dashed" points="{_pts([(box.x, y), (box.x + box.w, y)])}"/>')
            if label:
                parts.append(_svg_text([f"[{label}]"], box.x + 8, y + 1, anchor="start", css="m"))
    for node_id, (x, top, bottom) in layout.lifelines.items():
        parts.append(f'<polyline class="life" points="{_pts([(x, top), (x, bottom)])}"/>')
    for route in layout.routes:
        parts += _svg_route(route)
    for node_id, box in layout.nodes.items():
        parts += _svg_node(graph.nodes[node_id], box)
    for box, text in layout.notes:
        kind, points = node_outline("note", box)
        parts.append(f'<polygon class="note" points="{_pts(points)}"/>')
        lines = _text_lines(text)
        parts.append(_svg_text(lines, box.cx, box.cy - len(lines) * LINE_H / 2))
    parts.append("</svg>")
    return "\n".join(part for part in parts if part) + "\n"


# ---------------------------------------------------------------------------
# PNG (Pillow)
# ---------------------------------------------------------------------------

def _pil_font(size: float):
    from PIL import ImageFont

    try:
        return ImageFont.load_default(size=max(6, int(round(size))))
    except TypeError:
        return ImageFont.load_default()


def to_png(graph: Graph, layout: Layout, target: Path, theme: str = "light", scale: float = 2.0,
           max_px: int = 4000) -> Path:
    from PIL import Image, ImageDraw

    palette = PALETTES.get(theme, PALETTES["light"])
    longest = max(layout.width, layout.height, 1.0)
    scale = min(scale, max_px / longest)            # max_px bounds the picture, however large the diagram
    size = (max(1, math.ceil(layout.width * scale)), max(1, math.ceil(layout.height * scale)))
    image = Image.new("RGB", size, palette["bg"])
    draw = ImageDraw.Draw(image)
    font = _pil_font(FONT_SIZE * scale)
    small = _pil_font(12 * scale)
    line_width = max(1, round(1.4 * scale))

    def s(point):
        return point[0] * scale, point[1] * scale

    def text(lines: list[str], cx: float, top: float, anchor: str = "middle", fill: str = palette["text"],
             which=font) -> None:
        for i, line in enumerate(lines):
            y = (top + i * LINE_H + LINE_H / 2) * scale
            if anchor == "middle":
                draw.text((cx * scale, y), line, fill=fill, font=which, anchor="mm")
            else:
                draw.text((cx * scale, y), line, fill=fill, font=which, anchor="lm")

    def polyline(points, fill: str, style: str = "solid", width: int = line_width) -> None:
        scaled = [s(p) for p in points]
        if style in ("dashed", "dotted"):
            dash, gap = ((6, 4) if style == "dashed" else (2, 3))
            for a, b in zip(scaled, scaled[1:]):
                _dashed(draw, a, b, dash * scale, gap * scale, fill, width)
        else:
            draw.line(scaled, fill=fill, width=width, joint="curve")

    def head(points, kind: str, at_end: bool):
        if kind == "none" or len(points) < 2:
            return points[-1] if at_end else points[0]
        tip, before = (points[-1], points[-2]) if at_end else (points[0], points[1])
        primitive, shape, stop = head_shape(tip, before, kind)
        if primitive in ("filled", "hollow"):
            draw.polygon([s(p) for p in shape], fill=palette["edge"] if primitive == "filled" else palette["bg"],
                         outline=palette["edge"])
        elif primitive == "lines":
            draw.line([s(p) for p in shape], fill=palette["edge"], width=line_width)
        elif primitive == "circle":
            (cx, cy), (r, _) = shape
            draw.ellipse([s((cx - r, cy - r)), s((cx + r, cy + r))], fill=palette["bg"], outline=palette["edge"],
                         width=line_width)
        elif primitive == "cross":
            draw.line([s(shape[0]), s(shape[1])], fill=palette["edge"], width=line_width)
            draw.line([s(shape[2]), s(shape[3])], fill=palette["edge"], width=line_width)
        return stop

    if layout.title and layout.title_box:
        text(_text_lines(layout.title), layout.width / 2, layout.title_box.y)
    depth = {cid: len(graph.cluster_chain(cid)) for cid in graph.clusters}
    for cid in sorted(layout.clusters, key=lambda c: depth.get(c, 0)):
        box = layout.clusters[cid]
        draw.rounded_rectangle([s((box.x, box.y)), s((box.x + box.w, box.y + box.h))], radius=6 * scale,
                               fill=palette["group"], outline=palette["muted"], width=max(1, round(scale)))
        label = graph.clusters[cid].label if cid in graph.clusters else cid
        text(_text_lines(label)[:1], box.x + 8, box.y + 1, anchor="start", fill=palette["muted"])
    for frame in layout.frames:
        box = frame.box
        tag_w = text_width(frame.kind) + 16
        draw.rectangle([s((box.x, box.y)), s((box.x + box.w, box.y + box.h))], outline=palette["stroke"],
                       width=line_width)
        draw.polygon([s(p) for p in [(box.x, box.y), (box.x + tag_w, box.y), (box.x + tag_w, box.y + 14),
                                     (box.x + tag_w - 8, box.y + 22), (box.x, box.y + 22)]],
                     fill=palette["fill"], outline=palette["stroke"])
        text([frame.kind], box.x + 6, box.y + 1, anchor="start")
        if frame.label:
            text([f"[{frame.label}]"], box.x + tag_w + 8, box.y + 1, anchor="start", fill=palette["muted"])
        for y, label in frame.sections:
            polyline([(box.x, y), (box.x + box.w, y)], palette["edge"], "dashed")
            if label:
                text([f"[{label}]"], box.x + 8, y + 1, anchor="start", fill=palette["muted"])
    for x, top, bottom in layout.lifelines.values():
        polyline([(x, top), (x, bottom)], palette["muted"], "dashed")
    for route in layout.routes:
        if route.style == "invisible" or len(route.points) < 2:
            continue
        points = list(route.points)
        end = head(points, route.head, True)
        start = head(points, route.tail, False)
        points[-1], points[0] = end, start
        width = max(1, round((2.8 if route.style == "thick" else 1.4) * scale))
        polyline(points, palette["edge"], route.style if route.style in ("dashed", "dotted") else "solid", width)
        if route.label and route.label_box:
            box = route.label_box
            draw.rounded_rectangle([s((box.x, box.y)), s((box.x + box.w, box.y + box.h))], radius=3 * scale,
                                   fill=palette["label"])
            lines = _text_lines(route.label)
            text(lines, box.cx, box.cy - len(lines) * LINE_H / 2)
        for spot, label in ((route.head_label_at, route.head_label), (route.tail_label_at, route.tail_label)):
            if spot and label:
                draw.text(s((spot[0], spot[1] - 10)), label, fill=palette["muted"], font=small, anchor="lm")
    for node_id, box in layout.nodes.items():
        _png_node(draw, graph.nodes[node_id], box, palette, s, text, scale, line_width)
    for box, note in layout.notes:
        _, points = node_outline("note", box)
        draw.polygon([s(p) for p in points], fill=palette["note"], outline=palette["stroke"])
        lines = _text_lines(note)
        text(lines, box.cx, box.cy - len(lines) * LINE_H / 2)
    target.parent.mkdir(parents=True, exist_ok=True)
    image.save(target, "PNG", optimize=True)
    return target


def _dashed(draw, a, b, dash: float, gap: float, fill: str, width: int) -> None:
    length = math.hypot(b[0] - a[0], b[1] - a[1])
    if length < 0.5:
        return
    if not math.isfinite(length) or length / max(dash + gap, 1e-9) > 20000:
        draw.line([a, b], fill=fill, width=width)   # too many dashes to draw: a solid line (review 2026-10-29)
        return
    ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    position = 0.0
    while position < length:
        end = min(length, position + dash)
        draw.line([(a[0] + ux * position, a[1] + uy * position), (a[0] + ux * end, a[1] + uy * end)], fill=fill,
                  width=width)
        position = end + gap


def _png_node(draw, node, box: Box, palette: dict, s, text, scale: float, line_width: int) -> None:
    kind, data = node_outline(node.shape, box)
    x, y, w, h = box.x, box.y, box.w, box.h
    fill, outline = palette["fill"], palette["stroke"]
    if kind == "polygon":
        draw.polygon([s(p) for p in data], fill=fill, outline=outline, width=line_width)
    elif kind == "rect":
        draw.rounded_rectangle([s((x, y)), s((x + w, y + h))], radius=data[0] * scale, fill=fill, outline=outline,
                               width=line_width)
        if node.shape == "subroutine":
            draw.line([s((x + 8, y)), s((x + 8, y + h))], fill=outline, width=1)
            draw.line([s((x + w - 8, y)), s((x + w - 8, y + h))], fill=outline, width=1)
    elif kind == "ellipse":
        solid = node.shape == "start"
        draw.ellipse([s((x, y)), s((x + w, y + h))], fill=palette["solid"] if solid else fill, outline=outline,
                     width=line_width)
        if node.shape in ("doublecircle", "end"):
            inner = 4.0 if node.shape == "doublecircle" else 5.0
            draw.ellipse([s((x + inner, y + inner)), s((x + w - inner, y + h - inner))],
                         fill=fill if node.shape == "doublecircle" else palette["solid"], outline=outline,
                         width=line_width)
    elif kind == "cylinder":
        ry = min(8.0, h / 6)
        draw.rectangle([s((x, y + ry)), s((x + w, y + h - ry))], fill=fill)
        draw.ellipse([s((x, y + h - 2 * ry)), s((x + w, y + h))], fill=fill, outline=outline, width=line_width)
        draw.rectangle([s((x + 1, y + ry)), s((x + w - 1, y + h - ry))], fill=fill)
        draw.line([s((x, y + ry)), s((x, y + h - ry))], fill=outline, width=line_width)
        draw.line([s((x + w, y + ry)), s((x + w, y + h - ry))], fill=outline, width=line_width)
        draw.ellipse([s((x, y)), s((x + w, y + 2 * ry))], fill=fill, outline=outline, width=line_width)
    elif kind == "fork":
        draw.rectangle([s((x, y)), s((x + w, y + h))], fill=palette["solid"])
    elif kind == "actor":
        cx = box.cx
        draw.ellipse([s((cx - 8, y + 2)), s((cx + 8, y + 18))], fill=fill, outline=outline, width=line_width)
        for a, b in _actor_lines(box):
            draw.line([s(a), s(b)], fill=palette["edge"], width=line_width)
        text(_text_lines(node.text), cx, y + 50)
        return
    if node.shape in ("class", "entity") or (node.members and node.shape not in ("start", "end", "fork")):
        header, members = class_lines(node)
        text(header, box.cx, y + 4)
        separator = y + len(header) * LINE_H + 10
        draw.line([s((x, separator)), s((x + w, separator))], fill=outline, width=1)
        if members:
            text(members, x + 10, separator + 2, anchor="start")
        return
    if node.shape not in ("start", "end", "fork"):
        lines = _text_lines(node.text)
        text(lines, box.cx, box.cy - len(lines) * LINE_H / 2)
