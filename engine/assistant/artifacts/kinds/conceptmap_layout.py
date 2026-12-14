"""
The concept map's layout: where every idea goes, with no two boxes overlapping. Its twin in the page is
assets/conceptmap_layout.js (the page lays the map out again when a branch is folded or the layout changes): the two
compute the same numbers, checked by tests/unit/assistant/artifacts/kinds/test_conceptmap.py with node.

  layout(root, mode, folded)   {"nodes": [{id, parent, depth, branch, x, y (centre), w, h, lines, font, kids,
                               hidden}], "edges": [{from, to, branch, depth, d (an SVG path)}], "box": [x, y, w, h]}
                               mode "radial" (the centre in the middle, branches around it) or "tree" (left to right);
                               folded: the ids whose branches are closed. Ids are paths: "0", "0.2", "0.2.1"
  choose(root)                 the "auto" layout: radial for a broad, shallow map, else the tree

Text is measured by an estimate both sides share (no font metrics in Python): 0.56 em a character, 1 em a wide
(CJK, Hangul, full-width) one; text wraps at a box's maximum width, a word too long is cut by characters.
"""

from __future__ import annotations

import math

FONT, LINE, MAX_W, PAD_X, PAD_Y = 14, 19, 190, 14, 9
ROOT_FONT, ROOT_LINE, ROOT_MAX_W, ROOT_PAD_X, ROOT_PAD_Y = 18, 24, 240, 20, 14
H_GAP, V_GAP, BRANCH_GAP, MARGIN, SEP = 64, 12, 26, 32, 16
RADIAL_MAX_DEPTH, RADIAL_MIN_BRANCHES, RADIAL_MAX_NODES = 3, 3, 70
MAX_PASSES = 40


def _wide(char: str) -> bool:
    code = ord(char)
    return code >= 0x1100 and (code <= 0x115F or 0x2E80 <= code <= 0xA4CF or 0xAC00 <= code <= 0xD7A3
                               or 0xF900 <= code <= 0xFAFF or 0xFF00 <= code <= 0xFF60)


def width(text: str, font: float) -> float:
    total = 0.0
    for char in text:
        total += font if _wide(char) else font * 0.56
    return total


def wrap(text: str, limit: float, font: float) -> list[str]:
    lines: list[str] = []
    line = ""
    for word in text.split(" "):
        if not word:
            continue
        candidate = word if not line else line + " " + word
        if width(candidate, font) <= limit:
            line = candidate
            continue
        if line:
            lines.append(line)
            line = ""
        chars = list(word)
        while width("".join(chars), font) > limit and len(chars) > 1:
            cut = 1
            while cut < len(chars) and width("".join(chars[:cut + 1]), font) <= limit:
                cut += 1
            lines.append("".join(chars[:cut]))
            chars = chars[cut:]
        line = "".join(chars)
    if line:
        lines.append(line)
    return lines or [""]


def r1(value: float) -> float:
    """Rounded to 0.1 the same way in JS (Math.floor(v * 10 + 0.5) / 10)."""
    return math.floor(value * 10 + 0.5) / 10


def _measure(node: dict, depth: int) -> dict:
    root = depth == 0
    font, line_h = (ROOT_FONT, ROOT_LINE) if root else (FONT, LINE)
    lines = wrap(node["text"], ROOT_MAX_W if root else MAX_W, font)
    pad_x, pad_y = (ROOT_PAD_X, ROOT_PAD_Y) if root else (PAD_X, PAD_Y)
    longest = max(width(line, font) for line in lines)
    return {"w": max(48.0, longest + 2 * pad_x), "h": len(lines) * line_h + 2 * pad_y, "lines": lines, "font": font}


def _flatten(root: dict, folded) -> list[dict]:
    """The visible nodes, parents before children, with their measures."""
    out: list[dict] = []

    def walk(node: dict, node_id: str, parent: str | None, depth: int, branch: int) -> dict:
        item = {"id": node_id, "parent": parent, "depth": depth, "branch": branch, "kids": len(node["children"]),
                "hidden": 0, "children": [], **_measure(node, depth)}
        out.append(item)
        if node_id in folded:
            item["hidden"] = sum(_count(child) for child in node["children"])
            return item
        for index, child in enumerate(node["children"]):
            item["children"].append(walk(child, f"{node_id}.{index}", node_id, depth + 1,
                                         index if depth == 0 else branch))
        return item

    walk(root, "0", None, 0, -1)
    return out


def _count(node: dict) -> int:
    return 1 + sum(_count(child) for child in node["children"])


def _tree(nodes: list[dict]) -> None:
    columns: dict[int, float] = {}
    for item in nodes:
        columns[item["depth"]] = max(columns.get(item["depth"], 0.0), item["w"])
    left = [0.0]
    for depth in range(1, max(columns) + 1):
        left.append(left[-1] + columns[depth - 1] + H_GAP)
    extent: dict[str, float] = {}

    def size(item: dict) -> float:
        gap = BRANCH_GAP if item["depth"] == 0 else V_GAP
        inner = sum(size(child) for child in item["children"]) + gap * max(0, len(item["children"]) - 1)
        extent[item["id"]] = max(item["h"], inner)
        return extent[item["id"]]

    def place(item: dict, top: float) -> None:
        item["x"] = left[item["depth"]] + item["w"] / 2
        item["y"] = top + extent[item["id"]] / 2
        gap = BRANCH_GAP if item["depth"] == 0 else V_GAP
        inner = sum(extent[child["id"]] for child in item["children"]) + gap * max(0, len(item["children"]) - 1)
        cursor = top + (extent[item["id"]] - inner) / 2
        for child in item["children"]:
            place(child, cursor)
            cursor += extent[child["id"]] + gap

    size(nodes[0])
    place(nodes[0], 0.0)


def _leaves(item: dict) -> int:
    return 1 if not item["children"] else sum(_leaves(child) for child in item["children"])


def _ring_need(ring: list[dict], radius: float) -> float:
    """The smallest radius at which neighbours on one ring (by angle, the last next to the first) do not touch."""
    if len(ring) < 2:
        return radius
    ordered = sorted(ring, key=lambda item: item["angle"])
    need = radius
    for index, item in enumerate(ordered):
        other = ordered[(index + 1) % len(ordered)]
        if other is item:
            continue
        dx = abs(math.cos(item["angle"]) - math.cos(other["angle"]))
        dy = abs(math.sin(item["angle"]) - math.sin(other["angle"]))
        by_x = ((item["w"] + other["w"]) / 2 + SEP) / dx if dx > 1e-9 else math.inf
        by_y = ((item["h"] + other["h"]) / 2 + SEP) / dy if dy > 1e-9 else math.inf
        need = max(need, min(by_x, by_y))
    return need


def overlaps(nodes: list[dict], gap: float = 0.0) -> list[tuple[dict, dict]]:
    """The pairs of boxes closer than gap (a sweep along x)."""
    ordered = sorted(nodes, key=lambda item: item["x"] - item["w"] / 2)
    found = []
    for index, item in enumerate(ordered):
        right = item["x"] + item["w"] / 2 + gap
        for other in ordered[index + 1:]:
            if other["x"] - other["w"] / 2 >= right:
                break
            if abs(item["y"] - other["y"]) < (item["h"] + other["h"]) / 2 + gap:
                found.append((item, other))
    return found


def _radial(nodes: list[dict]) -> None:
    root = nodes[0]
    total = _leaves(root)

    def spread(item: dict, start: float, span: float) -> None:
        item["angle"] = start + span / 2
        cursor = start
        for child in item["children"]:
            share = span * _leaves(child) / _leaves(item)
            spread(child, cursor, share)
            cursor += share

    first = root["children"][0] if root["children"] else root
    spread(root, -math.pi / 2 - math.pi * _leaves(first) / total, 2 * math.pi)
    depth_max = max(item["depth"] for item in nodes)
    widest = [max(item["w"] for item in nodes if item["depth"] == depth) for depth in range(depth_max + 1)]
    tallest = [max(item["h"] for item in nodes if item["depth"] == depth) for depth in range(depth_max + 1)]
    radius = [0.0]
    for depth in range(1, depth_max + 1):
        gap = math.hypot((widest[depth - 1] + widest[depth]) / 2 + SEP, (tallest[depth - 1] + tallest[depth]) / 2 + SEP)
        ring = [item for item in nodes if item["depth"] == depth]
        radius.append(_ring_need(ring, radius[-1] + gap))

    def put() -> None:
        for item in nodes:
            item["x"] = radius[item["depth"]] * math.cos(item["angle"])
            item["y"] = radius[item["depth"]] * math.sin(item["angle"])

    put()
    for _ in range(MAX_PASSES):
        clash = overlaps(nodes, SEP / 2)
        if not clash:
            break
        depth = max(max(a["depth"], b["depth"]) for a, b in clash)
        grow = radius[depth] * 0.08 + 8
        for outer in range(depth, depth_max + 1):
            radius[outer] += grow
        put()


def _edge(parent: dict, child: dict, mode: str) -> str:
    if mode == "tree":
        x1, y1 = parent["x"] + parent["w"] / 2, parent["y"]
        x2, y2 = child["x"] - child["w"] / 2, child["y"]
        mid = (x1 + x2) / 2
        points = (x1, y1, mid, y1, mid, y2, x2, y2)
    else:
        rp, rc = math.hypot(parent["x"], parent["y"]), math.hypot(child["x"], child["y"])
        middle = (rp + rc) / 2
        angle_p = parent["angle"] if parent["depth"] else child["angle"]
        points = (parent["x"], parent["y"], middle * math.cos(angle_p), middle * math.sin(angle_p),
                  middle * math.cos(child["angle"]), middle * math.sin(child["angle"]), child["x"], child["y"])
    a, b, c, d, e, f, g, h = (fmt(r1(value)) for value in points)
    return f"M{a} {b}C{c} {d} {e} {f} {g} {h}"


def fmt(value: float) -> str:
    """A number as JS String() writes it (the paths match the page's)."""
    if value == 0:
        return "0"
    return str(int(value)) if value == int(value) else repr(value)


def choose(root: dict) -> str:
    def depth(node: dict) -> int:
        return 1 + max((depth(child) for child in node["children"]), default=0)
    broad = len(root["children"]) >= RADIAL_MIN_BRANCHES
    return "radial" if broad and depth(root) - 1 <= RADIAL_MAX_DEPTH and _count(root) <= RADIAL_MAX_NODES else "tree"


def layout(root: dict, mode: str = "tree", folded=()) -> dict:
    folded = set(folded or ())
    nodes = _flatten(root, folded)
    (_radial if mode == "radial" else _tree)(nodes)
    by_id = {item["id"]: item for item in nodes}
    edges = [{"from": item["parent"], "to": item["id"], "branch": item["branch"], "depth": item["depth"],
              "d": _edge(by_id[item["parent"]], item, mode)} for item in nodes if item["parent"] is not None]
    left = min(item["x"] - item["w"] / 2 for item in nodes) - MARGIN
    top = min(item["y"] - item["h"] / 2 for item in nodes) - MARGIN
    right = max(item["x"] + item["w"] / 2 for item in nodes) + MARGIN
    bottom = max(item["y"] + item["h"] / 2 for item in nodes) + MARGIN
    placed = [{key: (r1(value) if key in ("x", "y", "w", "h") else value) for key, value in item.items()
               if key not in ("children", "angle")} for item in nodes]
    return {"nodes": placed, "edges": edges, "box": [r1(left), r1(top), r1(right - left), r1(bottom - top)]}
