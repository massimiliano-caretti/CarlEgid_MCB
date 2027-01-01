"""
The concept map kind's data: its simple source and the forgiving reader of a JSON one (kinds/conceptmap.py draws it).

  conceptmap.md   '# Topic' (the centre), then one '- branch' line per idea, nested by indentation (two spaces a
                  level, but any consistent indent works: tabs, four spaces). Forgiven: '*', '+', '•', '–' or numbers
                  ('1.', '1)', 'a)') instead of '-', no bullet at all, '## Branch' / '### Sub-branch' headings (the
                  lines under a heading hang from it), **bold** marks, a trailing ':', 'topic: ...' instead of '#',
                  a first plain line as the centre, a single top bullet holding everything (it becomes the centre).
                  An optional line 'layout: radial' or 'layout: tree' (left to right) picks the layout.
                  An idea may end with '{colour: red}' (or 'color', a number 1-8): its colour and its sub-ideas'
                  (blue, orange, teal, yellow, pink, green, purple, red: the theme's series 1-8)
  normalize(value)  the same data from JSON: {"title" | "topic" | "center", "children" | "branches"}, nodes as
                    {"text" | "label" | "name", "children"}, or plain strings
  parse(text)       {"title", "layout": "auto" | "radial" | "tree", "root": {"text", "children": [...]}}; a node
                    with a colour also has "colour": 1..8
  tints(root)       {id: palette index 0..7} of every node but the centre: its own colour, else its parent's, else
                    the index of its top branch (the page's twin: assets/conceptmap.js)
  to_markdown(data) the data written back as conceptmap.md (parse(to_markdown(d)) == d)
  count(node)       the nodes under and including node
"""

from __future__ import annotations

import re

MAX_NODES = 400
MAX_DEPTH = 7                       # deeper lines hang at this depth
MAX_TEXT = 140
LAYOUTS = {"radial": "radial", "radiale": "radial", "radiaal": "radial", "circle": "radial", "cerchio": "radial",
           "tree": "tree", "albero": "tree", "right": "tree", "lr": "tree", "left-to-right": "tree",
           "left to right": "tree", "horizontal": "tree", "orizzontale": "tree", "da sinistra a destra": "tree",
           "auto": "auto"}
_BULLET = re.compile(r"^(?:[-*+•·▪◦‣–—]|\d{1,3}(?:\.\d{1,3})*[.)]|[a-zA-Z][.)])\s+")
_HEADING = re.compile(r"^(#{1,6})\s*(.+?)\s*#*$")
_SETTING = re.compile(r"^(layout|topic|tema|argomento|centro|centre|center|title|titolo)\s*:\s*(.*)$", re.I)
_MARKS = re.compile(r"\*\*|__|`|(?<!\w)\*(?=\S)|(?<=\S)\*(?!\w)")
PALETTE = 8
COLOURS = ("blue", "orange", "teal", "yellow", "pink", "green", "purple", "red")     # the theme's --s1..--s8
_COLOUR_NAMES = {**{name: index + 1 for index, name in enumerate(COLOURS)},
                 "amber": 4, "magenta": 5, "violet": 7, "blu": 1, "azzurro": 1, "arancione": 2, "arancio": 2,
                 "verde acqua": 3, "turchese": 3, "giallo": 4, "rosa": 5, "verde": 6, "viola": 7, "rosso": 8}
_COLOUR = re.compile(r"\s*\{\s*(?:colou?r|colore)\s*[:=]\s*([^{}]{1,20}?)\s*\}\s*$", re.I)


def colour_of(value) -> int | None:
    """1..8 from a colour name or number, None when it names none."""
    text = str(value if value is not None else "").strip().lower()
    if text.isdigit():
        return int(text) if 1 <= int(text) <= PALETTE else None
    return _COLOUR_NAMES.get(text)


def split_colour(text: str) -> tuple[str, int | None]:
    """(the text without a trailing '{colour: ...}', its colour or None)."""
    found = _COLOUR.search(text)
    if not found:
        return text, None
    return text[:found.start()], colour_of(found.group(1))


def clean(text) -> str:
    """One node's text: marks and outer punctuation removed, spaces folded, at most MAX_TEXT characters."""
    if text is None or isinstance(text, (dict, list)):
        return ""
    value = " ".join(_MARKS.sub("", str(text)).split()).strip()
    value = value.rstrip(":;,").strip()
    return value[:MAX_TEXT]


def _node(text: str, colour: int | None = None) -> dict:
    node: dict = {"text": text, "children": []}
    if colour:
        node["colour"] = colour
    return node


def tints(root: dict) -> dict[str, int]:
    """The palette index (0..7) of every node under the centre, by id (module docstring)."""
    found: dict[str, int] = {}

    def walk(node: dict, node_id: str, inherited: int) -> None:
        own = node.get("colour")
        index = own - 1 if own else inherited
        found[node_id] = index
        for position, child in enumerate(node["children"]):
            walk(child, f"{node_id}.{position}", index)

    for position, child in enumerate(root.get("children", [])):
        walk(child, f"0.{position}", position % PALETTE)
    return found


def count(node: dict) -> int:
    return 1 + sum(count(child) for child in node.get("children", []))


def _indent(line: str) -> int:
    return len(line.expandtabs(4)) - len(line.expandtabs(4).lstrip(" "))


class _Builder:
    """Lines read one at a time into the tree: headings set a base depth, bullets nest by indentation."""

    def __init__(self) -> None:
        self.root = _node("")
        self.layout = "auto"
        self.nodes = 0
        self.headings: list[dict] = [self.root]         # the open heading at each heading level (index = level - 1)
        self.stack: list[tuple[int, dict]] = []         # (indent, node) of the open bullets under the current heading

    def base(self) -> dict:
        return self.headings[-1]

    def depth_of(self, node: dict) -> int:
        return node.get("_depth", 0)

    def add(self, parent: dict, text: str, colour: int | None = None) -> dict | None:
        if not text or self.nodes >= MAX_NODES:
            return None
        while self.depth_of(parent) >= MAX_DEPTH and "_parent" in parent:
            parent = parent["_parent"]
        child = {**_node(text, colour), "_depth": self.depth_of(parent) + 1, "_parent": parent}
        parent["children"].append(child)
        self.nodes += 1
        return child

    def heading(self, level: int, text: str, colour: int | None = None) -> None:
        if level == 1 and not self.root["text"] and not self.root["children"]:
            self.root["text"] = text
            return
        level = max(2, level)
        del self.headings[level - 1:]
        parent = self.headings[-1]
        node = self.add(parent, text, colour)
        if node is not None:
            self.headings.append(node)
        self.stack = []

    def bullet(self, indent: int, text: str, colour: int | None = None) -> None:
        while self.stack and self.stack[-1][0] >= indent:
            self.stack.pop()
        parent = self.stack[-1][1] if self.stack else self.base()
        node = self.add(parent, text, colour)
        if node is not None:
            self.stack.append((indent, node))


def _strip(node: dict) -> dict:
    stripped = _node(node["text"], node.get("colour"))
    stripped["children"] = [_strip(child) for child in node["children"]]
    return stripped


def parse(text: str) -> dict:
    """conceptmap.md read into the data (module docstring)."""
    built = _Builder()
    title = ""
    for raw in str(text or "").splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped or stripped.startswith(("<!--", "```")):
            continue
        setting = _SETTING.match(stripped)
        started = bool(built.root["text"] or built.root["children"])
        if setting and (setting.group(1).lower() == "layout" or not started):
            key, value = setting.group(1).lower(), clean(setting.group(2))
            if key == "layout":
                built.layout = LAYOUTS.get(value.lower(), built.layout)
            elif key in ("title", "titolo"):
                title = value
            elif value:
                built.heading(1, value)
            continue
        heading = _HEADING.match(stripped)
        if heading:
            words, colour = split_colour(heading.group(2))
            built.heading(len(heading.group(1)), clean(words), colour)
            continue
        bullet = _BULLET.match(stripped)
        words, colour = split_colour(stripped[bullet.end():] if bullet else stripped)
        words = clean(words)
        if not bullet and not built.root["text"] and not built.root["children"]:
            built.root["text"] = words                     # a first plain line: the centre
            continue
        built.bullet(_indent(line), words, colour)
    root = _strip(built.root)
    if not root["text"] and len(root["children"]) == 1:     # one top bullet holding everything: the centre
        root = root["children"][0]
    root.pop("colour", None)                                # the centre keeps the page's own colour
    root["text"] = root["text"] or title
    return {"title": title or root["text"], "layout": built.layout, "root": root}


def _from_json(value, depth: int, budget: list[int]) -> dict | None:
    if budget[0] <= 0:
        return None
    if isinstance(value, str):
        text, children = clean(value), []
    elif isinstance(value, dict):
        text = clean(next((value[key] for key in ("text", "label", "name", "title", "topic", "idea") if key in value), ""))
        children = next((value[key] for key in ("children", "branches", "nodes", "items", "sub", "subtopics")
                         if isinstance(value.get(key), list)), [])
    else:
        return None
    if not text:
        return None
    budget[0] -= 1
    colour = colour_of(value.get("colour", value.get("color"))) if isinstance(value, dict) and depth else None
    node = _node(text, colour)
    for child in children if depth < MAX_DEPTH else []:
        found = _from_json(child, depth + 1, budget)
        if found is not None:
            node["children"].append(found)
    return node


def normalize(value) -> dict:
    """The data from what a model writes as JSON (module docstring)."""
    if isinstance(value, list):
        value = {"children": value}
    if not isinstance(value, dict):
        value = {}
    centre = next((value[key] for key in ("root", "center", "centre", "topic", "central") if key in value), None)
    budget = [MAX_NODES + 1]
    if isinstance(centre, dict):
        root = _from_json(centre, 0, budget) or _node("")
    else:
        root = _node(clean(centre) or clean(value.get("title")))
        budget[0] -= 1
        for child in next((value[key] for key in ("children", "branches", "nodes", "items", "ideas")
                           if isinstance(value.get(key), list)), []):
            found = _from_json(child, 1, budget)
            if found is not None:
                root["children"].append(found)
    layout = LAYOUTS.get(str(value.get("layout") or "auto").lower(), "auto")
    return {"title": clean(value.get("title")) or root["text"], "layout": layout, "root": root}


def to_markdown(data: dict) -> str:
    lines = [f"# {data['root']['text']}"] if data["root"]["text"] else []
    if data.get("layout", "auto") != "auto":
        lines.append(f"layout: {data['layout']}")

    def walk(node: dict, depth: int) -> None:
        for child in node["children"]:
            colour = f" {{colour: {COLOURS[child['colour'] - 1]}}}" if child.get("colour") else ""
            lines.append(f"{'  ' * depth}- {child['text']}{colour}")
            walk(child, depth + 1)

    walk(data["root"], 0)
    return "\n".join(lines).strip() + "\n"
