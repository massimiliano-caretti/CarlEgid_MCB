"""
The whiteboard's simple source (board.txt, or that text written into board.json): one thing per line, laid out by
CarlEgid, so a small local model can draw a board without coordinates.

  title: Launch plan            a large text across the top
  note: Buy the domain          a sticky note (the colours take turns)
  note pink: Risks              ... of a colour: yellow pink blue green orange purple
  box: Website                  a rectangle with its label inside;  circle: / ellipse: an ellipse
  text: a free label            text
  arrow: Website -> Launch      an arrow from one item to another (by its text, case and spaces ignored; or #3 by
                                its number in the list); line: A -- B (or A -> B) a plain line
  - item  /  * item             a note (a bulleted list is a board of notes)
  ## Section                    a new row starting with that section's title
  lines that fit nothing        a note each; blank lines and # comments are skipped

  parse(text)   (board {"items", "background"}, problems): items on a grid, 4 to a row (notes and boxes 200 x 140,
                gaps of 60), arrows between the items' edges (a name never listed gets a note of its own); a problem
                names the line ("line 7: write arrow: A -> B", "line 9: there is no item #12")
"""

from __future__ import annotations

import math
import re

from engine.assistant.artifacts.kinds import lenient

COLUMNS = 4
CELL_W, CELL_H, GAP = 200, 140, 60
NOTE_COLOURS = {"yellow": "#fde68a", "pink": "#fbcfe8", "blue": "#bfdbfe", "green": "#bbf7d0", "orange": "#fed7aa",
                "purple": "#e9d5ff"}
ALIASES = {"note": "note", "nota": "note", "post-it": "note", "postit": "note", "sticky": "note",
           "box": "rect", "rect": "rect", "rectangle": "rect", "riquadro": "rect",
           "circle": "ellipse", "ellipse": "ellipse", "cerchio": "ellipse", "oval": "ellipse",
           "text": "text", "testo": "text", "label": "text", "title": "title", "titolo": "title",
           "arrow": "arrow", "freccia": "arrow", "link": "arrow", "line": "line", "linea": "line"}
_LINE = re.compile(r"^\s*([A-Za-zÀ-ſ-]+)(?:\s+([A-Za-z]+))?\s*:\s*(.*)$")
_LINK = re.compile(r"\s*(?:->|→|=>|-->|--|—)\s*")


def _wrapped(text: str, width: int) -> str:
    """The text broken into lines of about `width` characters (an SVG text never wraps by itself)."""
    import textwrap

    return "\n".join(textwrap.fill(line, width, break_long_words=True) or line for line in text.split("\n"))


def _key(text: str) -> str:
    return " ".join(text.lower().split())


class _Layout:
    def __init__(self) -> None:
        self.items: list[dict] = []
        self.labels: dict[str, dict] = {}
        self.column = 0
        self.row = 0
        self.top = 0.0
        self.notes = 0

    def place(self) -> tuple[float, float]:
        if self.column >= COLUMNS:
            self.column, self.row = 0, self.row + 1
        x = self.column * (CELL_W + GAP)
        y = self.top + self.row * (CELL_H + GAP)
        self.column += 1
        return x, y

    def new_row(self) -> None:
        if self.column:
            self.column, self.row = 0, self.row + 1

    def add(self, item: dict, label: str) -> None:
        item["id"] = f"i{len(self.items) + 1}"
        self.items.append(item)
        if label:
            self.labels.setdefault(_key(label), item)

    def heading(self, text: str, size: int) -> None:
        self.new_row()
        y = self.top + self.row * (CELL_H + GAP)
        self.add({"type": "text", "x": 0, "y": y, "w": max(160, len(text) * size * 0.55), "h": size * 1.4,
                  "text": text, "size": size, "color": "#2a2520", "width": 2}, text)
        self.top += size * 1.4 + 24

    def block(self, kind: str, text: str, colour: str | None) -> None:
        x, y = self.place()
        if kind == "note":
            fill = NOTE_COLOURS.get(colour or "", list(NOTE_COLOURS.values())[self.notes % len(NOTE_COLOURS)])
            self.notes += 1
            self.add({"type": "note", "x": x, "y": y, "w": CELL_W, "h": CELL_H, "text": _wrapped(text, 17), "size": 18,
                      "color": fill, "width": 2}, text)
        elif kind in ("rect", "ellipse"):
            self.add({"type": kind, "x": x, "y": y + 20, "w": CELL_W, "h": CELL_H - 40, "color": "#ae5630",
                      "width": 3, "fill": "none"}, text)
            if text:                                       # the label inside, centred by its length
                size = 20
                width = min(CELL_W - 20, len(text) * size * 0.55)
                self.items.append({"id": f"i{len(self.items) + 1}", "type": "text", "x": x + (CELL_W - width) / 2,
                                   "y": y + CELL_H / 2 - size * 0.8, "w": width, "h": size * 1.3, "text": text,
                                   "size": size, "color": "#2a2520", "width": 2, "_main": False})
        else:
            self.add({"type": "text", "x": x, "y": y + CELL_H / 2 - 16, "w": CELL_W, "h": 32, "text": text,
                      "size": 22, "color": "#2a2520", "width": 2}, text)

    def find(self, name: str) -> dict | None:
        name = name.strip()
        if re.fullmatch(r"#\d+", name):
            index = int(name[1:]) - 1
            shapes = [item for item in self.items if item.get("_main", True)]
            return shapes[index] if 0 <= index < len(shapes) else None
        return self.labels.get(_key(name))


def _edge(item: dict, toward: tuple[float, float]) -> tuple[float, float]:
    """The point where a line from the item's centre toward `toward` leaves its box."""
    cx, cy = item["x"] + item["w"] / 2, item["y"] + item["h"] / 2
    dx, dy = toward[0] - cx, toward[1] - cy
    if dx == 0 and dy == 0:
        return cx, cy
    scale = min((item["w"] / 2 + 8) / abs(dx) if dx else math.inf, (item["h"] / 2 + 8) / abs(dy) if dy else math.inf)
    return round(cx + dx * scale, 1), round(cy + dy * scale, 1)


def parse(text: str) -> tuple[dict, list[str]]:
    layout, links, problems = _Layout(), [], []
    for number, raw in enumerate(lenient.strip_fences(text).splitlines(), 1):
        line = re.sub(r"^#\d+\s+", "", raw.strip())       # "#2 note yellow: Boxes": a line of the turn note's view
        if not line or line.startswith("//") or re.fullmatch(r"#+", line) or re.match(r"^\d+ things?, \d+ arrows", line):
            continue
        heading = re.match(r"^(#{1,3})\s+(.*)$", line)
        if heading:
            layout.heading(heading.group(2).strip(), 34 if len(heading.group(1)) == 1 else 26)
            continue
        bullet = re.match(r"^[-*•]\s+(.*)$", line)
        if bullet:
            layout.block("note", bullet.group(1).strip(), None)
            continue
        found = _LINE.match(line)
        kind = ALIASES.get(found.group(1).lower()) if found else None
        if kind is None:
            layout.block("note", line, None)
            continue
        colour, body = (found.group(2) or "").lower(), found.group(3).strip()
        if kind == "title":
            layout.heading(body, 34)
        elif kind in ("arrow", "line"):
            parts = [part.strip() for part in _LINK.split(body) if part.strip()]
            if len(parts) < 2:
                problems.append(f"line {number}: write {found.group(1)}: A -> B")
            for start, end in zip(parts, parts[1:]):
                links.append((number, kind, start, end))
        else:
            layout.block(kind, body, colour if colour in NOTE_COLOURS else None)
    for _number, kind, start, end in links:
        for name in (start, end):                          # an arrow to an item never listed: a note for it
            if layout.find(name) is None and not re.fullmatch(r"#\d+", name):
                layout.block("note", name, None)
        source, target = layout.find(start), layout.find(end)
        if source is None or target is None:
            problems.append(f"line {_number}: there is no item {start if source is None else end}")
            continue
        a = _edge(source, (target["x"] + target["w"] / 2, target["y"] + target["h"] / 2))
        b = _edge(target, (source["x"] + source["w"] / 2, source["y"] + source["h"] / 2))
        layout.items.append({"id": f"i{len(layout.items) + 1}", "type": kind, "points": [list(a), list(b)],
                             "color": "#2a2520", "width": 3})
    return {"items": layout.items, "background": "dots"}, problems
