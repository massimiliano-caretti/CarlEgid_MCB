"""
Ops on the lines of a Mermaid diagram (docs/ARTIFACTS.md §6 "Targeted edits"), addressed by a node id or an edge:

    text = apply(text, ops)        # Problem (one short line) when an op cannot be applied

  at = "B"            the node B: the line that gives it a shape / label (B[Label], B(Label), B{Label}...), else the
                      one line that names it; a label ("Start") finds the node written with it
  at = "A --> B"      the edge line from A to B (any arrow: -->, ---, -.->, ==>, --text-->)
  replace   text = the new line(s), in place of the line (its indentation kept)
  delete    a node: every line that names it (its definition, its edges, its style / class lines); an edge: its line
  add       text = new line(s) after the line named in at, or at the end of the diagram (no at)

Several lines defining the same node, or several edges between the same nodes, are refused with their line numbers.
"""

from __future__ import annotations

import re

from engine.assistant.artifacts.edits.common import Problem, label, text_of

EDGE_TARGET = re.compile(r"^\s*([\w-]+)(?:\s*[\[({>][^\n]*?[\])}])?\s*(?:<?[-=.~]{2,}[>ox]?|-\.+->?)\s*(?:\|[^|]*\|\s*)?"
                         r"([\w-]+)")
SHAPE = r"(?:\[|\(|\{|>|@\{)"
MAX_CANDIDATES = 6


def _token(name: str) -> re.Pattern:
    return re.compile(rf"(?<![\w-]){re.escape(name)}(?![\w-])")


def _edge_lines(lines: list[str], source: str, target: str) -> list[int]:
    arrow = r"(?:[^\n]*?)(?:<?[-=.~]{2,}[>ox]?|-\.+->?)(?:[^\n]*?)"
    pattern = re.compile(rf"(?<![\w-]){re.escape(source)}(?![\w-]){arrow}(?<![\w-]){re.escape(target)}(?![\w-])")
    return [index for index, line in enumerate(lines) if pattern.search(line)]


def _node_lines(lines: list[str], node: str) -> tuple[list[int], list[int]]:
    """(lines that define the node with a shape, every line that names it), 0-based, the diagram's first line aside."""
    token = _token(node)
    shaped = re.compile(rf"(?<![\w-]){re.escape(node)}\s*{SHAPE}")
    named = [index for index, line in enumerate(lines) if index > 0 and token.search(line)]
    return [index for index in named if shaped.search(lines[index])], named


def _by_label(lines: list[str], text: str) -> str | None:
    """The id of the one node written with this label (A[Start] for "Start")."""
    found = set()
    for line in lines[1:]:
        for match in re.finditer(rf"([\w-]+)\s*[\[({{>]+\s*\"?{re.escape(text)}\"?\s*[\])}}]+", line):
            found.add(match.group(1))
    return found.pop() if len(found) == 1 else None


def _named(numbers: list[int]) -> str:
    return ", ".join(str(number + 1) for number in numbers[:MAX_CANDIDATES])


def target(lines: list[str], at: str, head: str, every: bool = False) -> list[int]:
    """The 0-based line(s) `at` names (every: all the lines naming a node, for delete)."""
    at = at.strip()
    edge = EDGE_TARGET.match(at)
    if edge:
        hits = _edge_lines(lines, edge.group(1), edge.group(2))
        if not hits:
            raise Problem(f"{head}: there is no edge from {edge.group(1)} to {edge.group(2)}")
        if len(hits) > 1:
            raise Problem(f"{head}: {len(hits)} lines link {edge.group(1)} to {edge.group(2)} (lines "
                          f"{_named(hits)}): use edits with the line's text")
        return hits
    node = re.split(r"[\s\[({>]", at, 1)[0] if at else ""
    shaped, named = _node_lines(lines, node) if node else ([], [])
    if not named:
        found = _by_label(lines, at)
        if found is None:
            raise Problem(f"{head}: no node '{at}' in the diagram: give its id (the word before [label])")
        node = found
        shaped, named = _node_lines(lines, node)
    if every:
        return named
    if len(shaped) == 1:
        return shaped
    if not shaped and len(named) == 1:
        return named
    hits = shaped or named
    raise Problem(f"{head}: node {node} is on {len(hits)} lines ({_named(hits)}): name the edge (A --> B) or use edits")


def _indented(block: str, indent: str) -> list[str]:
    return [line if not line.strip() or line[:1].isspace() else indent + line
            for line in block.strip("\n").split("\n")]


def apply_one(text: str, item: dict, number: int) -> str:
    head = label(number, item)
    name = str(item.get("op") or "")
    lines = text.split("\n")
    at = str(item.get("at") or "").strip()
    if name == "add" and not at:
        body = text.rstrip("\n").split("\n")
        indent = next((re.match(r"\s*", line).group() for line in reversed(body[1:]) if line.strip()), "    ")
        return "\n".join(body + _indented(text_of(item, "the new lines"), indent)) + "\n"
    if not at:
        raise Problem(f"{head}: give at = a node id or an edge like A --> B")
    if name == "delete":
        gone = set(target(lines, at, head, every=not EDGE_TARGET.match(at)))
        return "\n".join(line for index, line in enumerate(lines) if index not in gone)
    hits = target(lines, at, head)
    index = hits[0]
    indent = re.match(r"\s*", lines[index]).group()
    if name in ("replace", "set", "rename"):
        return "\n".join(lines[:index] + _indented(text_of(item, "the new line"), indent) + lines[index + 1:])
    if name == "add":
        return "\n".join(lines[:index + 1] + _indented(text_of(item, "the new lines"), indent) + lines[index + 1:])
    raise Problem(f"{head}: unknown op; use replace, add or delete")


def apply(text: str, ops: list[dict]) -> str:
    for number, item in enumerate(ops, 1):
        text = apply_one(text, item, item.get("_n") or number)
    return text


__all__ = ["apply", "target"]
