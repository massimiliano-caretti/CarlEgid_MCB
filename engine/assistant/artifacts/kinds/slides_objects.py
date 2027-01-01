"""
The free objects of a slide: charts and shapes placed anywhere on it, x / y / w / h in % of the slide (a line or an
arrow runs from (x, y) to (x + w, y + h), so its w and h may be negative). Read from slides.md or slides.json and
written back the same way here and by the page (assets/slides_model.js, tested to write the same text); drawn by
slides_draw.py (and assets/slides_objects.js in the editor), exported natively by slides_pptx_objects.py.

slides.md, in a slide after its text (in the order they are stacked, the last on top):
  ```chart column x=10 y=26 w=80 h=64 title="Revenue"     a chart: column | bar (horizontal) | line | pie | donut
  Quarter, 2025, 2026                                    a header (the categories' name, then a name per series)
  Q1, 10, 12                                             and a row per category, as CSV ("a, b" quoted); a
  ```                                                    Markdown table is read too
  ```chart bar stacked=percent x_title="Share" y_title="Region" ...      column and bar: stacked=normal (the series
                                                         one on the other) or percent (to 100%); column, bar and
                                                         line: x_title / y_title, the horizontal and the vertical
                                                         axis's own titles (one line, at most 80 characters)
  <!-- shape: rect x=10 y=60 w=30 h=12 fill=accent stroke=none rot=15 text="Go live" -->
                                                         rect | rounded | ellipse | line | arrow; fill and stroke:
                                                         accent, ink, muted, surface, none, a colour name or #hex;
                                                         rot: degrees clockwise about its middle (0-359.9; not for
                                                         a line or an arrow, whose two ends say where they point)
build=appear | fade | fly on either: it comes in by a click in the presentation (slides_motion.py), after the
slide's text boxes. In a quoted value % " > and a new line are written %25 %22 %3E %0A.
slides.json, a slide's "objects": [{"chart": "column", "x", "y", "w", "h", "title", "stacked", "x_title", "y_title",
"data": [[header], [row], ...]}, {"shape": "arrow", "x", "y", "w", "h", "stroke"}, {"shape": "rect", ..., "rot"}] (a
chart's data may also be {"labels": [...], "series": [{"name", "values"}]}; "charts" and "shapes" lists are read too).
stacked, x_title, y_title, rot and build are in an object only when set.

  split(lines) -> (lines left, objects)    a slide's ```chart blocks and shape lines taken out of its Markdown
  from_json(item) -> objects               markdown(objects) -> text      to_json(objects) -> list
  on_colour(hex)                           a readable ink (#ffffff or #1a1714) on that colour (WCAG luminance)
"""

from __future__ import annotations

import math
import re

from engine.assistant.artifacts.kinds.slides_motion import clean_effect

CHART_TYPES = ("column", "bar", "line", "pie", "donut")
STACKING = ("column", "bar")                  # the charts that may be stacked (normal, percent)
AXES = ("column", "bar", "line")              # the charts with axes (x_title, y_title)
MAX_AXIS_TITLE = 80
SHAPES = ("rect", "rounded", "ellipse", "line", "arrow")
LINES = ("line", "arrow")
PAINTS = ("accent", "ink", "muted", "surface", "none")
NAMED = {"black": "#1a1714", "white": "#ffffff", "red": "#b91c1c", "orange": "#c2410c", "green": "#15803d",
         "blue": "#1d4ed8", "purple": "#7e22ce", "grey": "#6b7280", "gray": "#6b7280"}
MAX_OBJECTS, MAX_ROWS, MAX_SERIES, MAX_CELL, MAX_TEXT, MAX_TITLE = 40, 30, 6, 60, 300, 120
_CHART_ALIASES = {"columns": "column", "vbar": "column", "bars": "bar", "hbar": "bar", "horizontal": "bar",
                  "lines": "line", "doughnut": "donut", "ring": "donut"}
_SHAPE_ALIASES = {"rectangle": "rect", "box": "rect", "square": "rect", "roundrect": "rounded", "round": "rounded",
                  "rounded-rect": "rounded", "rounded-rectangle": "rounded", "oval": "ellipse", "circle": "ellipse"}
_FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})\s*chart\b(.*)$", re.I)
_SHAPE_LINE = re.compile(r"^\s*<!--\s*shape\s*:\s*(.*?)\s*-->\s*$", re.I)
_ATTR = re.compile(r'(\w+)=(?:"([^"]*)"|(\S+))')
_HEX = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_NUMBER = re.compile(r"^[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?$")
_RULE = re.compile(r"^:?-+:?$")
_CODES = {"22": '"', "3E": ">", "0A": "\n", "25": "%"}


def on_colour(hex_colour: str) -> str:
    """#ffffff or a near black, whichever reads better on the colour (WCAG relative luminance)."""
    text = hex_colour.lstrip("#")
    if len(text) == 3:
        text = "".join(char * 2 for char in text)
    try:
        channels = [int(text[at:at + 2], 16) / 255 for at in (0, 2, 4)]
    except ValueError:
        return "#ffffff"
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    luminance = 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]
    return "#1a1714" if (luminance + 0.05) / 0.05 > 1.05 / (luminance + 0.05) else "#ffffff"


# ----- numbers and words, the same rules as assets/slides_model.js ---------------------------------------------- #

def round1(value: float) -> float:
    return math.floor(value * 10 + 0.5) / 10


def num(value: float) -> str:
    """A coordinate as written: a whole number without ".0", else one decimal."""
    value = round1(value)
    return str(int(value)) if value == int(value) else f"{value:.1f}"


def number(text) -> float | None:
    """A data cell's number (12, -3.5, 1e3), None for a word or an empty cell."""
    text = str(text).strip()
    return float(text) if _NUMBER.match(text) else None


def encode(text: str) -> str:
    return text.replace("%", "%25").replace('"', "%22").replace(">", "%3E").replace("\n", "%0A")


def decode(text: str) -> str:
    return re.sub(r"%(22|3E|0A|25)", lambda found: _CODES[found.group(1).upper()], text, flags=re.I)


def attributes(text: str) -> tuple[str, dict[str, str]]:
    """(the first bare word, {key: value}) of 'rect x=10 text="a b"'."""
    first = text.strip().split(" ", 1)[0] if text.strip() and "=" not in text.strip().split(" ", 1)[0] else ""
    return first.lower(), {found.group(1).lower(): decode(found.group(2)) if found.group(2) is not None
                           else found.group(3) for found in _ATTR.finditer(text)}


def _float(value, default: float) -> float:
    try:
        found = float(value)
    except (TypeError, ValueError):
        return default
    return found if math.isfinite(found) else default


def _clamp(value: float, low: float, high: float) -> float:
    return min(max(value, low), high)


def cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
        value = int(value)
    return " ".join(str(value).split())[:MAX_CELL]


def paint(value, default: str) -> str:
    """A fill or stroke: a theme colour (accent, ink, muted, surface, none), a colour name as #hex, or a #hex."""
    text = str(value or "").strip().lower()
    if text in PAINTS:
        return text
    if text in NAMED:
        return NAMED[text]
    return text if _HEX.match(text) else default


# ----- one object, checked ---------------------------------------------------------------------------------------- #

def _box(item: dict, line: bool, size: tuple[float, float] = (30, 20), at: tuple[float, float] | None = None) -> dict:
    """x, y, w, h checked: a box stays on the slide (w, h 1..100); a line's two ends stay on it."""
    if line:
        x = round1(_clamp(_float(item.get("x"), 30), 0, 100))
        y = round1(_clamp(_float(item.get("y"), 50), 0, 100))
        w = round1(_clamp(_float(item.get("w"), 40), -x, 100 - x))
        h = round1(_clamp(_float(item.get("h"), 0), -y, 100 - y))
        if not w and not h:
            w = 10.0 if x <= 90 else -10.0
        return {"x": x, "y": y, "w": w, "h": h}
    w = round1(_clamp(_float(item.get("w"), size[0]), 1, 100))
    h = round1(_clamp(_float(item.get("h"), size[1]), 1, 100))
    x = round1(_clamp(_float(item.get("x"), at[0] if at else (100 - w) / 2), 0, 100 - w))
    y = round1(_clamp(_float(item.get("y"), at[1] if at else (100 - h) / 2), 0, 100 - h))
    return {"x": x, "y": y, "w": w, "h": h}


def _rows(data) -> list[list[str]]:
    """A chart's data as rows of text cells: [header] + a row per category (empty rows dropped)."""
    if isinstance(data, dict):
        labels = data.get("labels") or data.get("categories") or []
        series = [entry for entry in data.get("series") or [] if isinstance(entry, dict)]
        data = [[str(data.get("name") or ""), *[entry.get("name") or "" for entry in series]]] + [
            [label, *[(entry.get("values") or entry.get("data") or [])[at]
                      if at < len(entry.get("values") or entry.get("data") or []) else "" for entry in series]]
            for at, label in enumerate(labels if isinstance(labels, list) else [])]
    rows = [[cell(value) for value in row[:1 + MAX_SERIES]] for row in (data if isinstance(data, list) else [])
            if isinstance(row, list)]
    rows = rows[:1] + [row for row in rows[1:] if any(row)][:MAX_ROWS]
    width = max((len(row) for row in rows), default=0)
    return [row + [""] * (width - len(row)) for row in rows]


def stacking(value) -> str:
    """'' (side by side), 'normal' (stacked) or 'percent' (stacked to 100%): stacked=yes / true / normal, 100 / percent."""
    if isinstance(value, float) and value.is_integer():
        value = int(value)                                  # 100.0 in JSON is "100", as the page reads it
    text = str(value if value is not None else "").strip().lower().rstrip("%")
    if text in ("", "no", "false", "0", "none", "off", "side"):
        return ""
    return "percent" if text in ("100", "percent", "full") else "normal"


def rotation(value) -> float:
    """Degrees clockwise, 0 <= rot < 360, one decimal."""
    turned = round1(_float(value, 0) % 360)
    return 0.0 if turned >= 360 else turned


def _line_text(value, size: int) -> str:
    return " ".join(str(value or "").split())[:size]


def chart(kind, item: dict) -> dict | None:
    kind = _CHART_ALIASES.get(str(kind or "").strip().lower(), str(kind or "").strip().lower())
    if kind not in CHART_TYPES:
        return None
    made = {"chart": kind, **_box(item, False, (80, 64), (10, 26))}       # by default under the title
    made["title"] = _line_text(item.get("title"), MAX_TITLE)
    stack = stacking(item.get("stacked")) if kind in STACKING else ""
    if stack:
        made["stacked"] = stack
    for key in ("x_title", "y_title"):
        found = _line_text(item.get(key), MAX_AXIS_TITLE) if kind in AXES else ""
        if found:
            made[key] = found
    made["data"] = _rows(item.get("data"))
    return _built(made, item)


def _built(made: dict, item: dict) -> dict:
    effect = clean_effect(item.get("build"))
    if effect:
        made["build"] = effect
    return made


def shape(kind, item: dict) -> dict | None:
    kind = _SHAPE_ALIASES.get(str(kind or "").strip().lower(), str(kind or "").strip().lower())
    if kind not in SHAPES:
        return None
    line = kind in LINES
    made = {"shape": kind, **_box(item, line)}
    made["fill"] = "none" if line else paint(item.get("fill"), "accent")
    made["stroke"] = paint(item.get("stroke"), "ink" if line else "none")
    made["text"] = "" if line else str(item.get("text") or "").replace("\r", "")[:MAX_TEXT].strip()
    turned = 0.0 if line else rotation(item.get("rot"))
    if turned:
        made["rot"] = turned
    return _built(made, item)


# ----- slides.md ---------------------------------------------------------------------------------------------- #

def _csv(line: str) -> list[str]:
    cells, current, quoted, at = [], "", False, 0
    while at < len(line):
        char = line[at]
        if quoted:
            if char == '"' and line[at + 1:at + 2] == '"':
                current += '"'
                at += 1
            elif char == '"':
                quoted = False
            else:
                current += char
        elif char == '"' and not current.strip():
            quoted, current = True, ""
        elif char == ",":
            cells.append(current)
            current = ""
        else:
            current += char
        at += 1
    cells.append(current)
    return [part.strip() for part in cells]


def _data_lines(lines: list[str]) -> list[list[str]]:
    rows = []
    for line in lines:
        if not line.strip():
            continue
        if line.strip().startswith("|"):
            cells = [part.strip() for part in line.strip().strip("|").split("|")]
            if all(_RULE.match(part) for part in cells if part):
                continue
            rows.append(cells)
        else:
            rows.append(_csv(line))
    return rows


def split(lines: list[str]) -> tuple[list[str], list[dict]]:
    """A slide's lines without its ```chart blocks and shape lines, and those objects in order."""
    kept, found, at = [], [], 0
    while at < len(lines):
        opener = _FENCE_OPEN.match(lines[at])
        shape_line = _SHAPE_LINE.match(lines[at])
        if opener:
            fence, body, at = opener.group(1), [], at + 1
            while at < len(lines) and not (lines[at].strip().startswith(fence[0] * len(fence))
                                           and not lines[at].strip().strip(fence[0])):
                body.append(lines[at])
                at += 1
            kind, attrs = attributes(opener.group(2))
            made = chart(kind or "column", {**attrs, "data": _data_lines(body)})
            if made and len(found) < MAX_OBJECTS:
                found.append(made)
        elif shape_line:
            kind, attrs = attributes(shape_line.group(1))
            made = shape(kind, attrs)
            if made and len(found) < MAX_OBJECTS:
                found.append(made)
        else:
            kept.append(lines[at])
        at += 1
    return kept, found


def _cell_out(text: str) -> str:
    return '"' + text.replace('"', '""') + '"' if ("," in text or '"' in text or text[:1] in ("|", "`", "~")) else text


def markdown(objects: list[dict]) -> str:
    parts = []
    for item in objects:
        place = f"x={num(item['x'])} y={num(item['y'])} w={num(item['w'])} h={num(item['h'])}"
        if "chart" in item:
            head = (f"```chart {item['chart']} {place}" + (f" stacked={item['stacked']}" if item.get("stacked") else "")
                    + "".join(f' {key}="{encode(item[key])}"' for key in ("title", "x_title", "y_title") if item.get(key))
                    + (f" build={item['build']}" if item.get("build") else ""))
            rows = [", ".join(_cell_out(value) for value in row) for at, row in enumerate(item["data"]) if at == 0 or any(row)]
            parts.append("\n".join([head, *rows, "```"]))
            continue
        paints = (f" stroke={item['stroke']}" if item["shape"] in LINES
                  else f" fill={item['fill']} stroke={item['stroke']}") + (f" rot={num(item['rot'])}" if item.get("rot") else "")
        text = f' text="{encode(item["text"])}"' if item["text"] and item["shape"] not in LINES else ""
        built = f" build={item['build']}" if item.get("build") else ""
        parts.append(f"<!-- shape: {item['shape']} {place}{paints}{text}{built} -->")
    return "\n\n".join(parts)


# ----- slides.json -------------------------------------------------------------------------------------------- #

def _json_number(value: float):
    return int(value) if value == int(value) and abs(value) < 1e15 else value


def from_json(item: dict) -> list[dict]:
    entries = [*(item.get("objects") or []), *(item.get("charts") or []), *(item.get("shapes") or [])]
    found = []
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        made = (chart(entry["chart"], entry) if entry.get("chart") else shape(entry["shape"], entry)
                if entry.get("shape") else chart(entry.get("type"), entry) or shape(entry.get("type"), entry))
        if made and len(found) < MAX_OBJECTS:
            found.append(made)
    return found


def to_json(objects: list[dict]) -> list[dict]:
    out = []
    for item in objects:
        place = {key: _json_number(item[key]) for key in ("x", "y", "w", "h")}
        if "chart" in item:
            made = {"chart": item["chart"], **place}
            for key in ("title", "stacked", "x_title", "y_title", "build"):
                if item.get(key):
                    made[key] = item[key]
            made["data"] = [row if at == 0 else [row[0], *[_json_number(number(value)) if number(value) is not None
                                                           else value for value in row[1:]]]
                            for at, row in enumerate(item["data"]) if at == 0 or any(row)]
        else:
            made = {"shape": item["shape"], **place}
            if item["shape"] not in LINES:
                made["fill"] = item["fill"]
            made["stroke"] = item["stroke"]
            if item.get("rot"):
                made["rot"] = _json_number(item["rot"])
            if item["text"] and item["shape"] not in LINES:
                made["text"] = item["text"]
            if item.get("build"):
                made["build"] = item["build"]
        out.append(made)
    return out
