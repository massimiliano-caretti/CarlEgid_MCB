"""
Shared pieces of CarlEgid's own diagram layout (layout.py): text measuring, the layout records (Box, Route, Frame,
Layout), node sizes, and the steps every layout ends with (group boxes, end labels, border points, the final move
onto a positive canvas with the title).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache

from engine.formats.diagrams.model import Graph

FONT_SIZE = 14
LINE_H = 18
NODE_SEP = 30.0                 # between two nodes of a layer
DUMMY_SEP = 14.0                # next to an edge passing through a layer
RANK_SEP = 46.0                 # between two layers
CLUSTER_PAD = 12.0
MARGIN = 20.0
MAX_LAYOUT_VERTICES = 60000     # real + dummy vertices
SWEEP_BUDGET_S = 3.0
SWEEPS = 24


@lru_cache(maxsize=1)
def _font():
    try:
        from PIL import ImageFont

        try:
            return ImageFont.load_default(size=FONT_SIZE)
        except TypeError:                          # Pillow < 10.1: no scalable bundled font
            return None
    except ImportError:
        return None


@lru_cache(maxsize=20000)
def text_width(line: str) -> float:
    font = _font()
    if font is not None:
        try:
            return float(font.getlength(line)) * 1.06          # a little room for the SVG viewer's own font
        except Exception:
            pass
    return sum(FONT_SIZE * (1.0 if ord(ch) > 0x2E80 else 0.6) for ch in line)


def text_size(text: str) -> tuple[float, float]:
    lines = str(text).split("\n") if text else []
    if not lines:
        return 0.0, 0.0
    return max(text_width(line) for line in lines), len(lines) * LINE_H


@dataclass
class Box:
    x: float
    y: float
    w: float
    h: float

    @property
    def cx(self) -> float:
        return self.x + self.w / 2

    @property
    def cy(self) -> float:
        return self.y + self.h / 2

    def overlaps(self, other: "Box", tolerance: float = 0.5) -> bool:
        return (self.x + tolerance < other.x + other.w and other.x + tolerance < self.x + self.w and
                self.y + tolerance < other.y + other.h and other.y + tolerance < self.y + self.h)

    def moved(self, dx: float, dy: float) -> "Box":
        return Box(self.x + dx, self.y + dy, self.w, self.h)


@dataclass
class Route:
    """The drawing of one edge (or message): its polyline, label and end decorations."""
    points: list[tuple[float, float]]
    label: str = ""
    label_box: Box | None = None
    style: str = "solid"
    head: str = "arrow"
    tail: str = "none"
    head_label: str = ""
    tail_label: str = ""
    head_label_at: tuple[float, float] | None = None
    tail_label_at: tuple[float, float] | None = None
    index: int = -1                       # the edge's (message's) position in the graph


@dataclass
class Frame:
    box: Box
    kind: str
    label: str
    sections: list[tuple[float, str]] = field(default_factory=list)    # y of the dashed line, label


@dataclass
class Layout:
    width: float
    height: float
    kind: str
    nodes: dict[str, Box] = field(default_factory=dict)
    routes: list[Route] = field(default_factory=list)
    clusters: dict[str, Box] = field(default_factory=dict)
    lifelines: dict[str, tuple[float, float, float]] = field(default_factory=dict)   # x, top, bottom
    notes: list[tuple[Box, str]] = field(default_factory=list)
    frames: list[Frame] = field(default_factory=list)
    title: str = ""
    title_box: Box | None = None
    orthogonal: bool = True
    from_file: bool = False                # draw.io positions kept
    note: str = ""                         # how the layout was simplified (a graph too large for the layers)

    def shift(self, dx: float, dy: float) -> None:
        self.nodes = {k: b.moved(dx, dy) for k, b in self.nodes.items()}
        self.clusters = {k: b.moved(dx, dy) for k, b in self.clusters.items()}
        for route in self.routes:
            route.points = [(x + dx, y + dy) for x, y in route.points]
            route.label_box = route.label_box.moved(dx, dy) if route.label_box else None
            route.head_label_at = (route.head_label_at[0] + dx, route.head_label_at[1] + dy) if route.head_label_at else None
            route.tail_label_at = (route.tail_label_at[0] + dx, route.tail_label_at[1] + dy) if route.tail_label_at else None
        self.lifelines = {k: (x + dx, a + dy, b + dy) for k, (x, a, b) in self.lifelines.items()}
        self.notes = [(b.moved(dx, dy), t) for b, t in self.notes]
        self.frames = [Frame(f.box.moved(dx, dy), f.kind, f.label, [(y + dy, s) for y, s in f.sections])
                       for f in self.frames]


# ---------------------------------------------------------------------------
# Node sizes
# ---------------------------------------------------------------------------

def class_lines(node) -> tuple[list[str], list[str]]:
    """(header lines, member lines) of a class / entity box."""
    header = ([f"«{node.stereotype}»"] if node.stereotype else []) + node.text.split("\n")
    return header, list(node.members)


def node_size(node, direction: str = "TB") -> tuple[float, float]:
    tw, th = text_size(node.text if node.shape not in ("start", "end", "fork") else "")
    shape = node.shape
    if shape in ("class", "entity") or (node.members and shape not in ("start", "end", "fork")):
        header, members = class_lines(node)
        width = max([text_width(line) for line in header + members] + [60]) + 24
        height = len(header) * LINE_H + 12 + (len(members) * LINE_H + 10 if members else 8)
        return width, height
    if shape in ("start", "end"):
        return 22.0, 22.0
    if shape == "fork":
        return (80.0, 8.0) if direction in ("TB", "BT") else (8.0, 80.0)
    if shape == "diamond":
        return max(tw * 1.5 + 30, 70), max(th * 1.5 + 22, 50)
    if shape == "ellipse":
        return max(tw * 1.3 + 24, 60), max(th * 1.3 + 16, 36)
    if shape in ("circle", "doublecircle"):
        diameter = max(tw + 24, th + 24, 40)
        return diameter, diameter
    if shape == "text":
        return max(tw + 8, 20), max(th + 4, 20)
    if shape == "actor":
        return max(tw + 8, 34), 52 + max(th, LINE_H)
    if shape in ("hexagon", "parallelogram", "trapezoid", "flag"):
        return max(tw + 46, 60), max(th + 16, 36)
    if shape == "cylinder":
        return max(tw + 24, 60), max(th + 30, 50)
    return max(tw + 24, 60), max(th + 16, 36)


# ---------------------------------------------------------------------------
# Shared finishing steps
# ---------------------------------------------------------------------------

def _end_label_at(points: list[tuple[float, float]], at_end: bool) -> tuple[float, float]:
    """A spot for a cardinality / role text near one end of a polyline (beside the line)."""
    (x1, y1), (x2, y2) = (points[-1], points[-2]) if at_end else (points[0], points[1])
    dx, dy = x2 - x1, y2 - y1
    length = max(1.0, (dx * dx + dy * dy) ** 0.5)
    ux, uy = dx / length, dy / length
    return x1 + ux * 26 + abs(uy) * 8, y1 + uy * 26 - abs(ux) * 8 + (10 if uy > 0.5 else 0)


def _cluster_boxes(graph: Graph, layout: Layout) -> None:
    """Group boxes, innermost first: their members' boxes (and inner groups) plus padding and the title line."""
    depth = {cid: len(graph.cluster_chain(cid)) for cid in graph.clusters}
    for cid in sorted(graph.clusters, key=lambda c: -depth[c]):
        boxes = [layout.nodes[n.id] for n in graph.nodes.values() if n.parent == cid and n.id in layout.nodes]
        boxes += [layout.clusters[c] for c, item in graph.clusters.items() if item.parent == cid and c in layout.clusters]
        if not boxes:
            continue
        left = min(b.x for b in boxes) - CLUSTER_PAD
        right = max(b.x + b.w for b in boxes) + CLUSTER_PAD
        top = min(b.y for b in boxes) - CLUSTER_PAD - LINE_H
        bottom = max(b.y + b.h for b in boxes) + CLUSTER_PAD
        label_width = text_width(graph.clusters[cid].label or cid) + 2 * CLUSTER_PAD
        right = max(right, left + label_width)
        layout.clusters[cid] = Box(left, top, right - left, bottom - top)


def _finish(graph: Graph, layout: Layout) -> None:
    """Moves everything to a positive canvas with margins and the title on top."""
    xs: list[float] = []
    ys: list[float] = []
    for box in list(layout.nodes.values()) + list(layout.clusters.values()) + [b for b, _ in layout.notes] + \
            [f.box for f in layout.frames]:
        xs += [box.x, box.x + box.w]
        ys += [box.y, box.y + box.h]
    for route in layout.routes:
        xs += [x for x, _ in route.points]
        ys += [y for _, y in route.points]
        if route.label_box:
            xs += [route.label_box.x, route.label_box.x + route.label_box.w]
            ys += [route.label_box.y, route.label_box.y + route.label_box.h]
        for spot, text in ((route.head_label_at, route.head_label), (route.tail_label_at, route.tail_label)):
            if spot:
                xs += [spot[0] - 2, spot[0] + text_width(text) + 2]
                ys += [spot[1] - LINE_H, spot[1] + 4]
    if not xs:
        xs, ys = [0.0], [0.0]
    title_h = (text_size(graph.title)[1] + 12) if graph.title else 0.0
    layout.shift(MARGIN - min(xs), MARGIN + title_h - min(ys))
    layout.width = max(xs) - min(xs) + 2 * MARGIN
    layout.height = max(ys) - min(ys) + 2 * MARGIN + title_h
    if graph.title:
        tw, th = text_size(graph.title)
        layout.width = max(layout.width, tw + 2 * MARGIN)
        layout.title = graph.title
        layout.title_box = Box((layout.width - tw) / 2, MARGIN / 2, tw, th)


def _border_point(box: Box, toward: tuple[float, float]) -> tuple[float, float]:
    """Where the line from the box centre toward a point leaves the box."""
    dx, dy = toward[0] - box.cx, toward[1] - box.cy
    if abs(dx) < 1e-9 and abs(dy) < 1e-9:
        return box.cx, box.cy
    scale = min((box.w / 2) / abs(dx) if dx else float("inf"), (box.h / 2) / abs(dy) if dy else float("inf"))
    return box.cx + dx * scale, box.cy + dy * scale


def _midpoint(points: list[tuple[float, float]]) -> tuple[float, float]:
    lengths = [((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5 for a, b in zip(points, points[1:])]
    half = sum(lengths) / 2
    for (a, b), length in zip(zip(points, points[1:]), lengths):
        if half <= length and length > 0:
            t = half / length
            return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
        half -= length
    return points[len(points) // 2]
