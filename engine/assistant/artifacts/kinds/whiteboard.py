"""
The whiteboard kind ("Lavagna"): an endless canvas the user draws on in the page (assets/board.js: pan / zoom, pen,
rectangle, ellipse, line, arrow, sticky note, text, eraser, select / move / resize, colours, undo / redo, zoom to fit),
saved as a new version through the runtime bridge.

  board.json   {"items": [{"id", "type": pen | rect | ellipse | line | arrow | note | text,
                 "x", "y", "w", "h" (rect, ellipse, note, text), "points": [[x, y], ...] (pen; line / arrow: two),
                 "color", "fill" (rect / ellipse, "none" by default), "width" (stroke 1-40), "text", "size" (8-200)}],
                "background": "dots" | "grid" | "plain"}
  simple       board.txt / board.md, or that text written into board.json: one thing per line ("note: ...", "box: ...",
               "arrow: A -> B"...), laid out by board_text.py; board.json may also come fenced, with comments or
               trailing commas, or as a bare list of items; unknown items are dropped, not refused
  render       {"index.html": the board (a static SVG of the drawing for a reader without script), board.json (the
               cleaned board; a board.txt it was made from is removed: None)}
  EXPORTS      svg (drawn here from board.json, fitted to the drawing), png (that SVG through CarlEgid's rasterizer,
               engine/formats/graphics/svg.render_png), json (the board), html (the page)
  blank(title) {"board.json": an empty board}
Every number and colour is checked here (normalize) so neither the static SVG nor the editor sees anything else.
"""

from __future__ import annotations

import json
import math
import re
from html import escape

from engine.assistant.artifacts.kinds import lenient
from engine.assistant.artifacts.kinds.base import (Export, ExportResult, Files, Kind, Source, asset,
                                                   kept_sources, size_problems, slug, text_export, text_of)
from engine.assistant.artifacts.kinds.office_icons import button
from engine.assistant.artifacts.kinds.page_text import island
from engine.assistant.artifacts.kinds.theme import json_island, page
from engine.core.i18n import mark

ENTRY = "board.json"
TYPES = ("pen", "rect", "ellipse", "line", "arrow", "note", "text")
BACKGROUNDS = ("dots", "grid", "plain")
MAX_ITEMS = 5000
MAX_POINTS = 5000
MAX_COORD = 1_000_000
MAX_TEXT = 5000
MARGIN = 40
NOTE_COLOURS = ("#fde68a", "#fbcfe8", "#bfdbfe", "#bbf7d0", "#fed7aa", "#e9d5ff")
_COLOUR = re.compile(r"^(?:#[0-9a-fA-F]{3,8}|[a-zA-Z]{1,20})$")
LABELS = (
    mark("Select"), mark("Pen"), mark("Rectangle"), mark("Ellipse"), mark("Line"), mark("Arrow"), mark("Sticky note"),
    mark("Text"), mark("Eraser"), mark("Colour"), mark("Stroke width"), mark("Zoom to fit"), mark("Zoom in"),
    mark("Zoom out"), mark("Delete"), mark("Bring to front"), mark("Edited on the whiteboard"), mark("Thin"),
    mark("Medium"), mark("Thick"), mark("Double-click to write"), mark("Whiteboard"),
)


def _number(value, fallback: float, low: float = -MAX_COORD, high: float = MAX_COORD) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    return round(min(max(number, low), high), 2) if math.isfinite(number) else fallback


def colour(value, fallback: str) -> str:
    text = value.strip() if isinstance(value, str) else ""
    return text if _COLOUR.match(text) else fallback


def normalize_item(item, index: int) -> dict | None:
    if not isinstance(item, dict) or item.get("type") not in TYPES:
        return None
    kind = item["type"]
    clean = {"id": re.sub(r"[^\w-]", "", str(item.get("id") or ""))[:40] or f"i{index + 1}", "type": kind,
             "color": colour(item.get("color"), "#2a2520"), "width": _number(item.get("width"), 3, 1, 40)}
    if kind in ("pen", "line", "arrow"):
        points = item.get("points") if isinstance(item.get("points"), list) else []
        clean["points"] = [[_number(p[0], 0), _number(p[1], 0)] for p in points[:MAX_POINTS]
                           if isinstance(p, (list, tuple)) and len(p) >= 2]
        if kind != "pen":
            clean["points"] = (clean["points"] + [[0, 0], [100, 0]])[:2] if len(clean["points"]) < 2 else clean["points"][:2]
        if not clean["points"]:
            return None
        return clean
    clean.update(x=_number(item.get("x"), 0), y=_number(item.get("y"), 0), w=_number(item.get("w"), 160, 4),
                 h=_number(item.get("h"), 100, 4))
    if kind in ("rect", "ellipse"):
        clean["fill"] = colour(item.get("fill"), "none")
    if kind in ("note", "text"):
        clean["text"] = str(item.get("text") or "")[:MAX_TEXT]
        clean["size"] = _number(item.get("size"), 18 if kind == "note" else 24, 8, 200)
    if kind == "note":
        clean["color"] = colour(item.get("color"), NOTE_COLOURS[0])
    return clean


SIMPLE = ("board.txt", "board.md")


def read(source: Source) -> tuple[dict, list[str], list[str]]:
    """(the board, the simple files it was made from, problems that stop it)."""
    from engine.assistant.artifacts.kinds.board_text import parse

    simple = next((path for path in SIMPLE if path in source), None)
    text = text_of(source, simple or ENTRY)
    if simple or (text.strip() and not lenient.looks_like_json(text)):
        board, _ = parse(text)                        # a line it cannot use becomes a note: nothing stops it
        return _clean(board), [simple] if simple else [], []
    if ENTRY not in source:
        return _clean({}), [], [f"a whiteboard needs {ENTRY} or board.txt (lines like note: text, box: text, "
                                "arrow: A -> B)"]
    value, problems = lenient.loads(text or "{}", ENTRY)
    return _clean(value), [], problems


def load(source: Source) -> dict:
    return read(source)[0]


def _clean(value) -> dict:
    value = value if isinstance(value, dict) else {"items": value} if isinstance(value, list) else {}
    items = value.get("items") if isinstance(value.get("items"), list) else []
    clean = [found for index, item in enumerate(items[:MAX_ITEMS]) if (found := normalize_item(item, index))]
    background = value.get("background") if value.get("background") in BACKGROUNDS else "dots"
    return {"items": clean, "background": background}


# ----- the drawing as SVG ----------------------------------------------------------------------------------------

def bounds(items: list[dict]) -> tuple[float, float, float, float]:
    xs, ys = [], []
    for item in items:
        if "points" in item:
            xs += [p[0] for p in item["points"]]
            ys += [p[1] for p in item["points"]]
        else:
            xs += [item["x"], item["x"] + item["w"]]
            ys += [item["y"], item["y"] + item["h"]]
    if not xs:
        return 0, 0, 800, 500
    return min(xs), min(ys), max(xs), max(ys)


def _a(value) -> str:
    return escape(str(value), quote=True)


def _text_lines(item: dict, x: float, y: float, colour_: str) -> str:
    size = item["size"]
    spans = "".join(f'<tspan x="{x}" dy="{0 if i == 0 else 1.25}em">{escape(line)}</tspan>'
                    for i, line in enumerate(item["text"].split("\n")))
    return (f'<text x="{x}" y="{y + size}" font-size="{size}" fill="{_a(colour_)}" '
            f'font-family="system-ui, sans-serif">{spans}</text>')


def item_svg(item: dict) -> str:
    kind, stroke, width = item["type"], _a(item["color"]), item["width"]
    common = f'stroke="{stroke}" stroke-width="{width}" stroke-linecap="round" stroke-linejoin="round"'
    if kind == "pen":
        points = item["points"]
        path = "M" + " L".join(f"{x} {y}" for x, y in points) if len(points) > 1 else \
            f"M{points[0][0]} {points[0][1]} l0.01 0"
        return f'<path d="{path}" fill="none" {common}/>'
    if kind in ("line", "arrow"):
        (x1, y1), (x2, y2) = item["points"]
        line = f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" {common}/>'
        if kind == "line":
            return line
        angle, head = math.atan2(y2 - y1, x2 - x1), max(10.0, width * 4)
        wings = [(round(x2 - head * math.cos(angle + turn), 2), round(y2 - head * math.sin(angle + turn), 2))
                 for turn in (0.45, -0.45)]
        return line + (f'<path d="M{wings[0][0]} {wings[0][1]} L{x2} {y2} L{wings[1][0]} {wings[1][1]}" '
                       f'fill="none" {common}/>')
    x, y, w, h = item["x"], item["y"], item["w"], item["h"]
    if kind == "rect":
        return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="{_a(item["fill"])}" {common}/>'
    if kind == "ellipse":
        return (f'<ellipse cx="{x + w / 2}" cy="{y + h / 2}" rx="{w / 2}" ry="{h / 2}" fill="{_a(item["fill"])}" '
                f"{common}/>")
    if kind == "note":
        return (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="4" fill="{_a(item["color"])}" '
                f'stroke="rgba(0,0,0,.08)"/>' + _text_lines(item, x + 14, y + 10, "#2a2520"))
    return _text_lines(item, x, y, item["color"])


def board_svg(board: dict, css_class: str = "") -> str:
    """The drawing fitted to its items (a margin around them) on a white sheet: the svg / png export, the static view."""
    left, top, right, bottom = bounds(board["items"])
    left, top = left - MARGIN, top - MARGIN
    width, height = max(right - left + MARGIN, 1), max(bottom - top + MARGIN, 1)
    items = "".join(item_svg(item) for item in board["items"])
    extra = f' class="{css_class}"' if css_class else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg"{extra} viewBox="{left} {top} {width} {height}" '
            f'width="{round(width)}" height="{round(height)}" role="img" aria-label="Whiteboard">'
            f'<rect x="{left}" y="{top}" width="{width}" height="{height}" fill="#ffffff"/>{items}</svg>')


# ----- the page --------------------------------------------------------------------------------------------------

def _toolbar() -> str:
    tools = (("select", "Select"), ("pen", "Pen"), ("rect", "Rectangle"), ("ellipse", "Ellipse"), ("line", "Line"),
             ("arrow", "Arrow"), ("note", "Sticky note"), ("text", "Text"), ("eraser", "Eraser"))
    tool_buttons = "".join(button("tool-" + name, label, name, pressed=name == "select") for name, label in tools)
    widths = "".join(f'<option value="{value}" data-t="{label}">{label}</option>'
                     for value, label in ((2, "Thin"), (4, "Medium"), (8, "Thick")))
    return ('<div class="office-bar board-bar" role="toolbar" aria-label="Whiteboard">'
            f'<span class="group">{tool_buttons}</span>'
            '<span class="group"><label class="tool" data-t-title="Colour" title="Colour">'
            '<input type="color" data-act="color" value="#2a2520" aria-label="Colour"></label>'
            f'<select data-act="width" data-t-title="Stroke width" title="Stroke width">{widths}</select></span>'
            '<span class="group">' + button("undo", "Undo", "undo") + button("redo", "Redo", "redo")
            + button("front", "Bring to front", "front") + button("delete", "Delete", "trash") + "</span>"
            '<span class="group">' + button("zoom-out", "Zoom out", "minus")
            + '<span class="zoom-level" aria-live="polite">100%</span>' + button("zoom-in", "Zoom in", "plus")
            + button("fit", "Zoom to fit", "fit") + "</span>"
            '<span class="spacer"></span><span class="office-status" aria-live="polite"></span>'
            '<span class="office-dot"></span>' + button("save", "Save", primary=True) + "</div>")


def render_page(source: Source, title: str = "") -> str:
    board = load(source)
    name = title.strip() or "Whiteboard"
    body = (f'<h1 class="visually-hidden">{escape(name)}</h1>{_toolbar()}'
            f'<main class="board bg-{board["background"]}" tabindex="0">{board_svg(board, "board-static")}</main>'
            + island(LABELS))
    data = json_island(json.dumps(board, ensure_ascii=False, separators=(",", ":")))
    return page(name, body, asset("office.css") + asset("board.css"), asset("office.js") + "\n" + asset("board.js"),
                data)


def render(source: Source, title: str = "") -> Files:
    board, folded, _ = read(source)
    files: dict = kept_sources(source)
    try:
        same = not folded and json.loads(text_of(source, ENTRY)) == board
    except ValueError:
        same = False
    if not same:
        files[ENTRY] = json.dumps(board, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    files.update({path: None for path in folded})
    files["index.html"] = render_page(source, title).encode("utf-8")
    return files


def validate(source: Source) -> list[str]:
    return size_problems(source) + read(source)[2]


def blank(title: str = "", language: str = "") -> dict[str, str]:
    return {ENTRY: json.dumps({"items": [], "background": "dots"})}


def _png(source: Source, title: str) -> ExportResult:
    from engine.assistant.artifacts.kinds.svg import rasterize
    return rasterize(board_svg(load(source)), f"{slug(title or 'whiteboard')}.png")


EXPORTS = {
    "svg": text_export("svg", "image/svg+xml", lambda source, title: board_svg(load(source)).encode("utf-8")),
    "png": Export("png", "image/png", _png),
    "json": text_export("json", "application/json",
                        lambda source, title: json.dumps(load(source), ensure_ascii=False, indent=1).encode("utf-8")),
    "html": text_export("html", "text/html; charset=utf-8",
                        lambda source, title: render_page(source, title).encode("utf-8")),
}

KIND = Kind("whiteboard", ENTRY, render, validate, EXPORTS,
            "an endless whiteboard (board.json) to draw on in the page: pen, shapes, arrows, sticky notes, text",
            blank=blank)
