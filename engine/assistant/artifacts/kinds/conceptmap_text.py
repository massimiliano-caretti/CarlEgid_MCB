"""
The concept map kind's data: its simple source and the forgiving reader of a JSON one (kinds/conceptmap.py draws it).

  conceptmap.md   '# Topic' (the centre), then one '- branch' line per idea, nested by indentation (two spaces a
                  level, but any consistent indent works: tabs, four spaces). Forgiven: '*', '+', '•', '–' or numbers
                  ('1.', '1)', 'a)') instead of '-', no bullet at all, '## Branch' / '### Sub-branch' headings (the
                  lines under a heading hang from it), **bold** marks, a trailing ':', 'topic: ...' instead of '#',
                  a first plain line as the centre, a single top bullet holding everything (it becomes the centre).
                  An optional line 'layout: radial' or 'layout: tree' (left to right) picks the layout.
  normalize(value)  the same data from JSON: {"title" | "topic" | "center", "children" | "branches"}, nodes as
                    {"text" | "label" | "name", "children"}, or plain strings
  parse(text)       {"title", "layout": "auto" | "radial" | "tree", "root": {"text", "children": [...]}}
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


def clean(text) -> str:
    """One node's text: marks and outer punctuation removed, spaces folded, at most MAX_TEXT characters."""
    if text is None or isinstance(text, (dict, list)):
        return ""
    value = " ".join(_MARKS.sub("", str(text)).split()).strip()
    value = value.rstrip(":;,").strip()
    return value[:MAX_TEXT]


def _node(text: str) -> dict:
    return {"text": text, "children": []}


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

    def add(self, parent: dict, text: str) -> dict | None:
        if not text or self.nodes >= MAX_NODES:
            return None
        while self.depth_of(parent) >= MAX_DEPTH and "_parent" in parent:
            parent = parent["_parent"]
        child = {**_node(text), "_depth": self.depth_of(parent) + 1, "_parent": parent}
        parent["children"].append(child)
        self.nodes += 1
        return child

    def heading(self, level: int, text: str) -> None:
        if level == 1 and not self.root["text"] and not self.root["children"]:
            self.root["text"] = text
            return
        level = max(2, level)
        del self.headings[level - 1:]
        parent = self.headings[-1]
        node = self.add(parent, text)
        if node is not None:
            self.headings.append(node)
        self.stack = []

    def bullet(self, indent: int, text: str) -> None:
        while self.stack and self.stack[-1][0] >= indent:
            self.stack.pop()
        parent = self.stack[-1][1] if self.stack else self.base()
        node = self.add(parent, text)
        if node is not None:
            self.stack.append((indent, node))


def _strip(node: dict) -> dict:
    return {"text": node["text"], "children": [_strip(child) for child in node["children"]]}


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
            built.heading(len(heading.group(1)), clean(heading.group(2)))
            continue
        bullet = _BULLET.match(stripped)
        words = clean(stripped[bullet.end():] if bullet else stripped)
        if not bullet and not built.root["text"] and not built.root["children"]:
            built.root["text"] = words                     # a first plain line: the centre
            continue
        built.bullet(_indent(line), words)
    root = _strip(built.root)
    if not root["text"] and len(root["children"]) == 1:     # one top bullet holding everything: the centre
        root = root["children"][0]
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
    node = _node(text)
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
            lines.append(f"{'  ' * depth}- {child['text']}")
            walk(child, depth + 1)

    walk(data["root"], 0)
    return "\n".join(lines).strip() + "\n"
