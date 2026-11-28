"""
CarlEgid's own diagram layout (no Graphviz needed): positions for every node, edge, label and group.

Graphs (flowcharts, class / ER / state diagrams, DOT graphs) get a layered layout in the Sugiyama style:
  1. cycles broken by reversing the back edges of a depth-first search (they are drawn pointing back afterwards);
  2. layers by longest path from the sources, sources then pulled down next to their successors; when any edge
     has a label every edge spans at least two layers, so the label gets a place of its own in between (as dot
     does): labels never sit on a node;
  3. edges longer than one layer get dummy vertices (the label one sized like the label);
  4. crossing reduction: barycenter sweeps down and up, keeping the best order seen (crossings counted exactly by
     inversions); the members of a group stay contiguous in every layer, so group boxes do not interleave;
  5. coordinates along each layer: the order is fixed and every vertex wants the mean position of its neighbours
     in the previous (then next) layer; the closest positions that keep the minimum separation are found exactly
     by weighted isotonic regression (pool adjacent violators) — no two vertices of a layer ever overlap, long
     edges (dummy chains) pull harder so they stay straight;
  6. edges as straight polylines through the dummies or orthogonal (vertical-horizontal-vertical, each horizontal
     run on its own track in the gap between two layers), ports spread along the node side, self loops beside the
     node; group boxes around their members with room for their title;
  7. the direction (TB, BT, LR, RL) is a final rotation of the TB drawing (node sizes swapped first).
Sequence diagrams get a column layout: participants with lifelines, messages top to bottom (self messages as
loops), notes, and loop / alt / opt... frames with their else sections.
draw.io pages whose nodes all carry a position keep the file's own positions (and edge waypoints).

Text is measured with Pillow's bundled font at FONT_SIZE (an estimate when Pillow cannot), the same widths for the
SVG and the PNG drawing. Everything is bounded: the crossing sweeps stop after SWEEP_BUDGET_S.
"""

from __future__ import annotations

from engine.formats.diagrams.layout_common import (  # noqa: F401  (re-exported: the layout's import path)
    CLUSTER_PAD, DUMMY_SEP, FONT_SIZE, LINE_H, MARGIN, MAX_LAYOUT_VERTICES, NODE_SEP, RANK_SEP, SWEEP_BUDGET_S, SWEEPS,
    Box, Frame, Layout, Route, _border_point, _cluster_boxes, _end_label_at, _finish, _font, _midpoint, class_lines,
    node_size, text_size, text_width)
from engine.formats.diagrams.layout_layered import (  # noqa: F401  (re-exported: the layout's import path)
    _inversions, _Layered, _pava, _rotate, _rotate_box, _simplify, layered)
from engine.formats.diagrams.layout_sequence import _close_frame, sequence  # noqa: F401  (re-exported)
from engine.formats.diagrams.model import DiagramError, Graph

# ---------------------------------------------------------------------------
# draw.io positions
# ---------------------------------------------------------------------------


def positioned(graph: Graph) -> Layout:
    layout = Layout(0, 0, graph.kind, orthogonal=False, from_file=True)
    for node in graph.nodes.values():
        x, y, w, h = node.geometry
        layout.nodes[node.id] = Box(x, y, max(w, 4), max(h, 4))
    for cid, cluster in graph.clusters.items():
        if cluster.geometry:
            layout.clusters[cid] = Box(*cluster.geometry)
    for number, edge in enumerate(graph.edges):
        if edge.source not in layout.nodes or edge.target not in layout.nodes:
            continue
        source, target = layout.nodes[edge.source], layout.nodes[edge.target]
        middle = list(edge.points)
        start = _border_point(source, middle[0] if middle else (target.cx, target.cy))
        end = _border_point(target, middle[-1] if middle else (source.cx, source.cy))
        points = [start] + middle + [end]
        label_box = None
        if edge.label:
            lw, lh = text_size(edge.label)
            mx, my = _midpoint(points)
            label_box = Box(mx - lw / 2 - 4, my - lh / 2 - 2, lw + 8, lh + 4)
        route = Route(points, edge.label, label_box, edge.style, edge.head, edge.tail, edge.head_label,
                      edge.tail_label, index=number)
        if route.head_label:
            route.head_label_at = _end_label_at(points, True)
        if route.tail_label:
            route.tail_label_at = _end_label_at(points, False)
        layout.routes.append(route)
    missing = [cid for cid in graph.clusters if cid not in layout.clusters]
    if missing:
        _cluster_boxes(graph, layout)
    _finish(graph, layout)
    return layout


def layout_graph(graph: Graph, orthogonal: bool = True) -> Layout:
    """The layout of any diagram: sequence columns, the file's own positions, or the layered layout."""
    graph.check_nesting()                    # the layouts walk every group chain (review 2026-10-29)
    if graph.kind == "sequence":
        return sequence(graph)
    if graph.nodes and all(node.geometry for node in graph.nodes.values()):
        return positioned(graph)
    try:
        return layered(graph, orthogonal)
    except DiagramError as exc:
        if "too large" not in str(exc):
            raise
        layout = grid(graph)
        layout.note = (f"{exc}: the nodes are drawn on a grid with straight edges (diagrams.layout_engine: graphviz "
                       "lays out large graphs when Graphviz is installed)")
        return layout


def grid(graph: Graph) -> Layout:
    """Nodes on a square grid in file order, straight edges: the fallback for graphs too large for the layers."""
    import math

    layout = Layout(0, 0, graph.kind, orthogonal=False)
    ids = list(graph.nodes)
    columns = max(1, math.ceil(math.sqrt(len(ids))))
    sizes = {node_id: node_size(graph.nodes[node_id]) for node_id in ids}
    cell_w = max(w for w, _ in sizes.values()) + NODE_SEP * 2
    cell_h = max(h for _, h in sizes.values()) + RANK_SEP
    for i, node_id in enumerate(ids):
        w, h = sizes[node_id]
        cx, cy = (i % columns + 0.5) * cell_w, (i // columns + 0.5) * cell_h
        layout.nodes[node_id] = Box(cx - w / 2, cy - h / 2, w, h)
    for number, edge in enumerate(graph.edges):
        if edge.source == edge.target or edge.source not in layout.nodes or edge.target not in layout.nodes:
            continue
        a, b = layout.nodes[edge.source], layout.nodes[edge.target]
        points = [_border_point(a, (b.cx, b.cy)), _border_point(b, (a.cx, a.cy))]
        layout.routes.append(Route(points, "", None, edge.style, edge.head, edge.tail, index=number))
    _finish(graph, layout)
    return layout


def overlapping_nodes(layout: Layout) -> list[tuple[str, str]]:
    """Pairs of node boxes that overlap (none in a layered layout); used by the tests and the checks."""
    items = sorted(layout.nodes.items(), key=lambda item: item[1].x)
    found = []
    for i, (a, box_a) in enumerate(items):
        for b, box_b in items[i + 1:]:
            if box_b.x >= box_a.x + box_a.w:
                break
            if box_a.overlaps(box_b):
                found.append((a, b))
    return found
