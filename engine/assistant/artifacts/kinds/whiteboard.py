"""
The whiteboard kind ("Lavagna"): an endless canvas the user draws on in the page (assets/board.js: pan / zoom, pen,
rectangle, ellipse, line, arrow, sticky note, text, picture, eraser, select / move / resize, several at once, stroke
and fill colours, copy / cut / paste / duplicate, arrows that stay attached to shapes, undo / redo, zoom to fit; the
Arrange panel, assets/board_arrange.js: align, distribute, group / ungroup, bring forward / send backward), saved as a
new version through the runtime bridge.

  board.json   {"items": [{"id", "type": pen | rect | ellipse | line | arrow | note | text | image,
                 "x", "y", "w", "h" (rect, ellipse, note, text, image), "points": [[x, y], ...] (pen; line / arrow:
                 two), "from", "to" (line / arrow: the id of the item each end is attached to, optional),
                 "color", "fill" (rect / ellipse, "none" by default), "width" (stroke 1-40), "text", "size" (8-200;
                 a rect's or an ellipse's "text" is its label, centred and wrapped inside it, in the ink),
                 "src" (image: an asset of the AppliCE or a data: picture, image_refs.py), "group" (the id of the
                 group it belongs to: selected and moved as one, assets/board_arrange.js; optional)}],
                "background": "dots" | "grid" | "plain"}
  simple       board.txt / board.md, or that text written into board.json: one thing per line ("note: ...", "box: ...",
               "arrow: A -> B"...), laid out by board_text.py; board.json may also come fenced, with comments or
               trailing commas, or as a bare list of items; unknown items are dropped, not refused
  render       {"index.html": the board (a static SVG of the drawing for a reader without script), board.json (the
               cleaned board; a board.txt it was made from is removed: None)}
  EXPORTS      svg (drawn here from board.json, fitted to the drawing, its pictures carried inside, a group's items
               in one <g data-group>), png (that SVG
               through CarlEgid's rasterizer, engine/formats/graphics/svg.render_png), pdf (that SVG printed at its
               size, pdf.py), json (the board), html (the page)
  blank(title) {"board.json": an empty board}
Every number and colour is checked here (normalize) so neither the static SVG nor the editor sees anything else.
"""

from __future__ import annotations

import json
import math
import re
from functools import cache
from html import escape

from engine.assistant.artifacts.kinds import board_text, image_refs, kind_code, lenient
from engine.assistant.artifacts.kinds.base import (Export, ExportResult, Files, Kind, Source, asset,
                                                   kept_sources, size_problems, slug, text_export, text_of)
from engine.assistant.artifacts.kinds.office_icons import button, icon
from engine.assistant.artifacts.kinds.pdf import PDF_MEDIA_TYPE, html_to_pdf, missing_pdf_tool
from engine.assistant.artifacts.kinds.theme import json_island, page
from engine.core.i18n import mark

ENTRY = "board.json"
TYPES = ("pen", "rect", "ellipse", "line", "arrow", "note", "text", "image")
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
    mark("Picture"), mark("Copy"), mark("Cut"), mark("Paste"), mark("Duplicate"), mark("Style"), mark("Stroke"),
    mark("Fill"), mark("No fill"), mark("Red"), mark("Orange"), mark("Yellow"), mark("Green"), mark("Blue"),
    mark("Violet"), mark("Grey"), mark("Ink"), mark("Reset zoom to 100%"), mark("Keyboard shortcuts"),
    mark("Select all"), mark("Move the selection (Shift: 10 px)"), mark("Pan"), mark("Zoom"), mark("Close"),
    mark("Space + drag, or the wheel"), mark("Ctrl + wheel, or + and −"), mark("Not an image"),
    mark("The image is too large (at most {size} MB)"), mark("Copied"), mark("Nothing to paste"),
    # the Arrange panel (assets/board_arrange.js)
    mark("Arrange"), mark("Align"), mark("Align left"), mark("Align centre"), mark("Align right"), mark("Align top"),
    mark("Align middle"), mark("Align bottom"), mark("Distribute"), mark("Distribute horizontally"),
    mark("Distribute vertically"), mark("Group"), mark("Ungroup"), mark("Grouped"), mark("Ungrouped"), mark("Order"),
    mark("Bring forward"), mark("Send backward"), mark("Send to back"),
    mark("Align left, right, top, bottom"),
)
# the fill and stroke swatches (assets/board_tools.js): translucent fills read on the light and the dark canvas
FILLS = ("#fa525259", "#fd7e1459", "#fcc41959", "#40c05759", "#228be659", "#7950f259", "#86868659")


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
    group = re.sub(r"[^\w-]", "", str(item.get("group") or ""))[:40]
    if group:
        clean["group"] = group
    if kind in ("pen", "line", "arrow"):
        points = item.get("points") if isinstance(item.get("points"), list) else []
        clean["points"] = [[_number(p[0], 0), _number(p[1], 0)] for p in points[:MAX_POINTS]
                           if isinstance(p, (list, tuple)) and len(p) >= 2]
        if kind != "pen":
            clean["points"] = (clean["points"] + [[0, 0], [100, 0]])[:2] if len(clean["points"]) < 2 else clean["points"][:2]
            for end in ("from", "to"):
                bound = re.sub(r"[^\w-]", "", str(item.get(end) or ""))[:40]
                if bound:
                    clean[end] = bound
        if not clean["points"]:
            return None
        return clean
    clean.update(x=_number(item.get("x"), 0), y=_number(item.get("y"), 0), w=_number(item.get("w"), 160, 4),
                 h=_number(item.get("h"), 100, 4))
    if kind in ("rect", "ellipse"):
        clean["fill"] = colour(item.get("fill"), "none")
        if str(item.get("text") or "").strip():         # its label (none: no key, a board without labels unchanged)
            clean["text"] = str(item["text"])[:MAX_TEXT]
            clean["size"] = _number(item.get("size"), board_text.LABEL_SIZE, 8, 200)
    if kind in ("note", "text"):
        clean["text"] = str(item.get("text") or "")[:MAX_TEXT]
        clean["size"] = _number(item.get("size"), 18 if kind == "note" else 24, 8, 200)
    if kind == "note":
        clean["color"] = colour(item.get("color"), NOTE_COLOURS[0])
    if kind == "image":
        clean["src"] = image_refs.clean_src(item.get("src"))
        if not clean["src"]:
            return None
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
    ids = {item["id"] for item in clean}
    for item in clean:                                 # an end attached to an item that is not there is free
        for end in ("from", "to"):
            if end in item and (item[end] not in ids or item[end] == item["id"]):
                del item[end]
    groups = [item["group"] for item in clean if "group" in item]
    for item in clean:                                 # a group of one is no group
        if "group" in item and groups.count(item["group"]) < 2:
            del item["group"]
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
    lines = board_text.note_lines(item) if item["type"] == "note" else item["text"].split("\n")
    spans = "".join(f'<tspan x="{x}" dy="{0 if i == 0 else 1.25}em">{escape(line)}</tspan>'
                    for i, line in enumerate(lines))
    return (f'<text x="{x}" y="{y + size}" font-size="{size}" fill="{_a(colour_)}" '
            f'font-family="system-ui, sans-serif">{spans}</text>')


def _label(item: dict) -> str:
    """A shape's label, centred in it, in the ink (assets/board_draw.js labelNode)."""
    if not item.get("text"):
        return ""
    size, lines = item["size"], board_text.label_lines(item)
    cx, cy, _ = board_text.label_room(item)
    first = round(cy - size * 1.25 * len(lines) / 2 + size * 0.625 + size * 0.35, 1)
    spans = "".join(f'<tspan x="{round(cx, 2)}" dy="{0 if i == 0 else 1.25}em">{escape(line)}</tspan>'
                    for i, line in enumerate(lines))
    return (f'<text x="{round(cx, 2)}" y="{first}" font-size="{size}" fill="#2a2520" text-anchor="middle" '
            f'font-family="system-ui, sans-serif">{spans}</text>')


def item_svg(item: dict, source: Source | None = None) -> str:
    """One item as SVG; with `source` (an export) a picture is carried inside as a data: address."""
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
    if kind == "image":
        src = image_refs.inline(item["src"], source) if source is not None else item["src"]
        if not src:                                    # its bytes are not there: an empty frame keeps its place
            return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="#f1f1f1" stroke="#bbbbbb"/>'
        return (f'<image href="{_a(src)}" x="{x}" y="{y}" width="{w}" height="{h}" '
                'preserveAspectRatio="none"/>')
    if kind == "rect":
        return (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="{_a(item["fill"])}" {common}/>'
                + _label(item))
    if kind == "ellipse":
        return (f'<ellipse cx="{x + w / 2}" cy="{y + h / 2}" rx="{w / 2}" ry="{h / 2}" fill="{_a(item["fill"])}" '
                f"{common}/>" + _label(item))
    if kind == "note":
        return (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="4" fill="{_a(item["color"])}" '
                f'stroke="rgba(0,0,0,.08)"/>' + _text_lines(item, x + 14, y + 10, "#2a2520"))
    return _text_lines(item, x, y, item["color"])


def _grouped(items: list[dict], source: Source | None) -> str:
    """The items as SVG, the items of a group that follow each other in one <g data-group> (a drawing program keeps
    them together)."""
    out, run, group = [], [], ""
    for item in [*items, {}]:
        if run and item.get("group", "") != group:
            drawn = "".join(item_svg(member, source) for member in run)
            out.append(f'<g data-group="{_a(group)}">{drawn}</g>' if group else drawn)
            run = []
        if item:
            group = item.get("group", "")
            run.append(item)
    return "".join(out)


def board_svg(board: dict, css_class: str = "", source: Source | None = None) -> str:
    """The drawing fitted to its items (a margin around them) on a white sheet: the svg / png / pdf export (with
    `source`: its pictures carried inside), the static view."""
    left, top, right, bottom = bounds(board["items"])
    left, top = left - MARGIN, top - MARGIN
    width, height = max(right - left + MARGIN, 1), max(bottom - top + MARGIN, 1)
    items = _grouped(board["items"], source)
    extra = f' class="{css_class}"' if css_class else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg"{extra} viewBox="{left} {top} {width} {height}" '
            f'width="{round(width)}" height="{round(height)}" role="img" aria-label="Whiteboard">'
            f'<rect x="{left}" y="{top}" width="{width}" height="{height}" fill="#ffffff"/>{items}</svg>')


# ----- the page --------------------------------------------------------------------------------------------------

STROKES = (("#2a2520", "Ink"), ("#e03131", "Red"), ("#f08c00", "Orange"), ("#2f9e44", "Green"), ("#1971c2", "Blue"),
           ("#9c36b5", "Violet"))
FILL_NAMES = ("Red", "Orange", "Yellow", "Green", "Blue", "Violet", "Grey")
SHORTCUTS = (("V", "Select"), ("P", "Pen"), ("R", "Rectangle"), ("O", "Ellipse"), ("L", "Line"), ("A", "Arrow"),
             ("N", "Sticky note"), ("T", "Text"), ("I", "Picture"), ("E", "Eraser"), ("Ctrl+C", "Copy"),
             ("Ctrl+X", "Cut"), ("Ctrl+V", "Paste"), ("Ctrl+D", "Duplicate"), ("Ctrl+A", "Select all"),
             ("Ctrl+Z", "Undo"), ("Ctrl+Shift+Z / Ctrl+Y", "Redo"), ("Del", "Delete"),
             ("← ↑ → ↓", "Move the selection (Shift: 10 px)"), ("Ctrl+G", "Group"), ("Ctrl+Shift+G", "Ungroup"),
             ("Ctrl+Shift+← → ↑ ↓", "Align left, right, top, bottom"), ("Ctrl+]", "Bring forward"),
             ("Ctrl+[", "Send backward"), ("Ctrl+Shift+]", "Bring to front"), ("Ctrl+Shift+[", "Send to back"),
             ("Shift+1", "Zoom to fit"),
             ("Shift+0", "Reset zoom to 100%"))


def _swatch(attribute: str, value: str, label: str) -> str:
    look = "none" if value == "none" else value
    return (f'<button type="button" class="swatch" data-{attribute}="{_a(value)}" data-t-title="{label}" '
            f'data-t-label="{label}" title="{label}" aria-label="{label}" aria-pressed="false" '
            f'style="--swatch: {_a(look)}"></button>')


def _style_panel() -> str:
    strokes = "".join(_swatch("stroke", value, label) for value, label in STROKES)
    fills = _swatch("fill", "none", "No fill") + "".join(_swatch("fill", value, label)
                                                         for value, label in zip(FILLS, FILL_NAMES))
    return ('<div class="board-pop board-style" role="dialog" data-t-label="Style" aria-label="Style" hidden>'
            f'<p data-t="Stroke">Stroke</p><div class="swatches">{strokes}</div>'
            f'<p data-t="Fill">Fill</p><div class="swatches">{fills}</div></div>')


ARRANGE = (("Align", (("left", "Align left", "obj-left", ""), ("center", "Align centre", "obj-center", ""),
                      ("right", "Align right", "obj-right", ""), ("top", "Align top", "obj-top", ""),
                      ("middle", "Align middle", "obj-middle", ""), ("bottom", "Align bottom", "obj-bottom", ""))),
           ("Distribute", (("horizontal", "Distribute horizontally", "dist-h", ""),
                           ("vertical", "Distribute vertically", "dist-v", ""))),
           ("Group", (("group", "Group", "group", "Ctrl+G"), ("ungroup", "Ungroup", "ungroup", "Ctrl+Shift+G"))),
           ("Order", (("forward", "Bring forward", "forward", "Ctrl+]"), ("backward", "Send backward", "backward", "Ctrl+["),
                      ("front", "Bring to front", "front", "Ctrl+Shift+]"), ("back", "Send to back", "back", "Ctrl+Shift+["))))
ARRANGE_ICONS = {"forward": "M9 9h11v11H9zM4 15V4h11M14.5 17v-5M12 14.5l2.5-2.5 2.5 2.5",
                 "backward": "M9 9h11v11H9zM4 15V4h11M14.5 12v5M12 14.5l2.5 2.5 2.5-2.5",
                 "back": "M4 4h11v11H4zM9 20h11V9M7 7h5v5H7z"}


def _arrange_panel() -> str:
    """The Arrange panel (assets/board_arrange.js): each button's label translated, its keys after it."""
    rows = []
    for heading, actions in ARRANGE:
        buttons = ""
        for act, label, name, keys in actions:
            drawn = icon(name) or icon("front")
            if name in ARRANGE_ICONS:
                drawn = drawn.replace(re.search(r'd="([^"]*)"', drawn).group(1), ARRANGE_ICONS[name])
            title = f"{label} ({keys})" if keys else label
            shortcut = f' data-t-keys="{_a(keys)}"' if keys else ""
            buttons += (f'<button type="button" data-arrange="{act}" data-t-title="{_a(label)}" '
                        f'data-t-label="{_a(label)}"{shortcut} title="{_a(title)}" aria-label="{_a(label)}">{drawn}</button>')
        rows.append(f'<p data-t="{_a(heading)}">{escape(heading)}</p><div class="arrange-row">{buttons}</div>')
    return ('<div class="board-pop board-arrange" role="dialog" data-t-label="Arrange" aria-label="Arrange" hidden>'
            + "".join(rows) + "</div>")


def _help_panel() -> str:
    rows = "".join(f'<dt><kbd>{escape(keys)}</kbd></dt><dd data-t="{_a(label)}">{escape(label)}</dd>'
                   for keys, label in SHORTCUTS)
    rows += ('<dt data-t="Space + drag, or the wheel">Space + drag, or the wheel</dt><dd data-t="Pan">Pan</dd>'
             '<dt data-t="Ctrl + wheel, or + and −">Ctrl + wheel, or + and −</dt><dd data-t="Zoom">Zoom</dd>')
    return ('<div class="board-pop board-help" role="dialog" data-t-label="Keyboard shortcuts" '
            'aria-label="Keyboard shortcuts" hidden><p><strong data-t="Keyboard shortcuts">Keyboard shortcuts</strong>'
            + button("help-close", "Close", "close") + f'</p><dl>{rows}</dl></div>')


def _toolbar() -> str:
    tools = (("select", "Select"), ("pen", "Pen"), ("rect", "Rectangle"), ("ellipse", "Ellipse"), ("line", "Line"),
             ("arrow", "Arrow"), ("note", "Sticky note"), ("text", "Text"), ("eraser", "Eraser"))
    tool_buttons = "".join(button("tool-" + name, label, name, pressed=name == "select") for name, label in tools)
    widths = "".join(f'<option value="{value}" data-t="{label}">{label}</option>'
                     for value, label in ((2, "Thin"), (4, "Medium"), (8, "Thick")))
    return ('<div class="office-bar board-bar" role="toolbar" aria-label="Whiteboard">'
            f'<span class="group">{tool_buttons}' + button("image", "Picture", "image") + '</span>'
            '<span class="group">' + button("style", "Style", "style", extra=' aria-expanded="false"')
            + '<label class="tool" data-t-title="Colour" title="Colour">'
            '<input type="color" data-act="color" value="#2a2520" aria-label="Colour"></label>'
            f'<select data-act="width" data-t-title="Stroke width" title="Stroke width">{widths}</select></span>'
            '<span class="group">' + button("undo", "Undo", "undo") + button("redo", "Redo", "redo")
            + button("copy", "Copy", "copy") + button("paste", "Paste", "paste")
            + button("duplicate", "Duplicate", "duplicate")
            + button("front", "Bring to front", "front")
            + button("arrange", "Arrange", "obj-center", extra=' aria-haspopup="dialog" aria-expanded="false"')
            + button("delete", "Delete", "trash") + "</span>"
            '<span class="group">' + button("zoom-out", "Zoom out", "minus")
            + button("zoom-reset", "Reset zoom to 100%", extra=' class="zoom-level" aria-live="polite"')
            .replace('<span data-t="Reset zoom to 100%">Reset zoom to 100%</span>', "100%")
            + button("zoom-in", "Zoom in", "plus") + button("fit", "Zoom to fit", "fit")
            + button("help", "Keyboard shortcuts", "help", extra=' aria-expanded="false"') + "</span>"
            '<span class="spacer"></span><span class="office-status" aria-live="polite"></span>'
            '<span class="office-dot"></span>' + button("save", "Save", primary=True) + "</div>"
            + _style_panel() + _arrange_panel() + _help_panel()
            + '<input type="file" class="board-file" accept="image/png,image/jpeg,image/gif,image/webp" hidden>')


def _carried(board: dict, source: Source) -> dict:
    """The board with its pictures carried inside (a downloaded page has no asset store to load them from)."""
    items = [{**item, "src": image_refs.inline(item["src"], source) or item["src"]} if item["type"] == "image"
             else item for item in board["items"]]
    return {**board, "items": items}


def render_page(source: Source, title: str = "", carry: bool = False, shared: bool = False) -> str:
    """The page; `carry` its pictures inside (the export); `shared` its code as the kind's shared files (page_code(),
    kind_code.py), else inline."""
    board = load(source)
    if carry:
        board = _carried(board, source)
    name = title.strip() or "Whiteboard"
    body = (f'<h1 class="visually-hidden">{escape(name)}</h1>{_toolbar()}'
            f'<main class="board bg-{board["background"]}" tabindex="0">{board_svg(board, "board-static")}</main>')
    data = json_island(json.dumps(board, ensure_ascii=False, separators=(",", ":")))
    return kind_code.page(page_code(), name, body, data, standalone=not shared)


@cache
def page_code() -> kind_code.Code:
    """The page-independent part of every whiteboard page (kind_code.py): its scripts and labels and its style sheet;
    the same bytes for every board."""
    script = "\n".join(asset(name) for name in ("office.js", "readable_view.js", "picture_files.js", "board_draw.js",
                                                 "board_tools.js", "board_write.js", "board_arrange.js", "board.js"))
    return kind_code.build("whiteboard", script, asset("office.css") + asset("board.css"), LABELS)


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
    files.update(kind_code.files(page_code()))
    files["index.html"] = render_page(source, title, shared=True).encode("utf-8")
    return files


def validate(source: Source) -> list[str]:
    return size_problems(source) + read(source)[2]


def blank(title: str = "", language: str = "") -> dict[str, str]:
    return {ENTRY: json.dumps({"items": [], "background": "dots"})}


def _drawing(source: Source) -> str:
    return board_svg(load(source), source=source)


def _png(source: Source, title: str) -> ExportResult:
    from engine.assistant.artifacts.kinds.svg import rasterize
    return rasterize(_drawing(source), f"{slug(title or 'whiteboard')}.png")


def _pdf(source: Source, title: str) -> ExportResult:
    drawing = _drawing(source)
    found = re.search(r'width="(\d+)" height="(\d+)"', drawing)
    width, height = (found.group(1), found.group(2)) if found else ("800", "500")
    html = page(title or "Whiteboard", drawing,
                f"@page {{ size: {width}px {height}px; margin: 0; }} html, body {{ margin: 0; background: #fff; }} "
                "svg { display: block; width: 100vw; height: auto; }")
    return html_to_pdf(html, f"{slug(title or 'whiteboard')}.pdf")


EXPORTS = {
    "svg": text_export("svg", "image/svg+xml", lambda source, title: _drawing(source).encode("utf-8")),
    "png": Export("png", "image/png", _png),
    "pdf": Export("pdf", PDF_MEDIA_TYPE, _pdf, missing_pdf_tool),
    "json": text_export("json", "application/json",
                        lambda source, title: json.dumps(load(source), ensure_ascii=False, indent=1).encode("utf-8")),
    "html": text_export("html", "text/html; charset=utf-8",
                        lambda source, title: render_page(source, title, carry=True).encode("utf-8")),
}
# pictures added in the page go to the AppliCE's asset store (files.add), also for a board made before
CAPABILITIES = {"files": True}

KIND = Kind("whiteboard", ENTRY, render, validate, EXPORTS,
            "an endless whiteboard (board.json) to draw on in the page: pen, shapes, arrows attached to shapes, "
            "sticky notes, text, pictures", blank=blank, capabilities=CAPABILITIES)
