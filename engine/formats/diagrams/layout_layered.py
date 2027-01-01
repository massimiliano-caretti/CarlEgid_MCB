"""
Layered (Sugiyama style) layout of CarlEgid's own diagram drawing (layout.py): layers, dummy vertices, crossing
reduction, coordinates by weighted isotonic regression, straight or orthogonal edge routes, the final rotation.
"""

from __future__ import annotations

import time
from collections import Counter

from engine.formats.diagrams.layout_common import (CLUSTER_PAD, DUMMY_SEP, LINE_H, MAX_LAYOUT_VERTICES, NODE_SEP,
                                                   RANK_SEP, SWEEP_BUDGET_S, SWEEPS, Box, Layout, Route,
                                                   _cluster_boxes, _end_label_at, _finish, node_size, text_size)
from engine.formats.diagrams.model import DiagramError, Graph

# ---------------------------------------------------------------------------
# Layered layout
# ---------------------------------------------------------------------------

def _inversions(values: list[int]) -> int:
    """Number of pairs i < j with values[i] > values[j] (merge sort)."""
    if len(values) < 2:
        return 0
    middle = len(values) // 2
    left, right = values[:middle], values[middle:]
    count = _inversions(left) + _inversions(right)
    left.sort()
    right.sort()
    i = j = 0
    while i < len(left) and j < len(right):
        if left[i] <= right[j]:
            i += 1
        else:
            count += len(left) - i
            j += 1
    return count


def _pava(targets: list[float], weights: list[float]) -> list[float]:
    """The non-decreasing sequence closest to `targets` (weighted least squares)."""
    blocks: list[list[float]] = []            # [value, weight, count]
    for target, weight in zip(targets, weights):
        blocks.append([target, weight, 1])
        while len(blocks) > 1 and blocks[-2][0] > blocks[-1][0]:
            value, w, n = blocks.pop()
            previous = blocks[-1]
            total = previous[1] + w
            previous[0] = (previous[0] * previous[1] + value * w) / total
            previous[1] = total
            previous[2] += n
    result: list[float] = []
    for value, _, count in blocks:
        result += [value] * int(count)
    return result


class _Layered:
    def __init__(self, graph: Graph, orthogonal: bool):
        self.graph = graph
        self.orthogonal = orthogonal
        self.vertical = graph.direction in ("TB", "BT")
        self.ids = list(graph.nodes)
        self.index = {node_id: i for i, node_id in enumerate(self.ids)}
        sizes = [node_size(graph.nodes[i], graph.direction) for i in self.ids]
        self.real_sizes = sizes
        # (along the layer, across the layers) of every vertex
        self.order_size = [w if self.vertical else h for w, h in sizes]
        self.rank_size = [h if self.vertical else w for w, h in sizes]
        self.cluster_index = {cid: n for n, cid in enumerate(graph.clusters)}
        self.chains_of = [tuple(reversed([self.cluster_index[c] for c in graph.cluster_chain(graph.nodes[i].parent)]))
                          for i in self.ids]                         # outermost first
        self.dummy = [False] * len(self.ids)
        self.weight = [1.0] * len(self.ids)
        self.self_loops: list[int] = []
        self.label_of: dict[int, int] = {}                             # label vertex -> edge number

    # -- 1-3: acyclic, layers, dummies ------------------------------------
    def build(self) -> None:
        graph = self.graph
        count = len(self.ids)
        self.edges: list[tuple[int, int, int, bool]] = []               # (u, v, edge number, reversed)
        outgoing: list[list[tuple[int, int]]] = [[] for _ in range(count)]
        for number, edge in enumerate(graph.edges):
            if edge.source not in self.index or edge.target not in self.index:
                continue
            u, v = self.index[edge.source], self.index[edge.target]
            if u == v:
                self.self_loops.append(number)
                continue
            outgoing[u].append((v, number))
        # depth-first search (iterative): edges to a vertex on the stack are reversed
        state = [0] * count                                             # 0 new, 1 on stack, 2 done
        reversed_edges: set[int] = set()
        for root in range(count):
            if state[root]:
                continue
            stack = [(root, iter(outgoing[root]))]
            state[root] = 1
            while stack:
                vertex, children = stack[-1]
                advanced = False
                for target, number in children:
                    if state[target] == 1:
                        reversed_edges.add(number)
                    elif state[target] == 0:
                        state[target] = 1
                        stack.append((target, iter(outgoing[target])))
                        advanced = True
                        break
                if not advanced:
                    state[vertex] = 2
                    stack.pop()
        seen_pairs: set[tuple[int, int, int]] = set()
        for u in range(count):
            for v, number in outgoing[u]:
                flipped = number in reversed_edges
                a, b = (v, u) if flipped else (u, v)
                self.edges.append((a, b, number, flipped))
                seen_pairs.add((a, b, number))
        minimum = 2 if any(graph.edges[n].label for _, _, n, _ in self.edges) else 1
        self.minimum = minimum
        # longest path layering in topological order
        indegree = [0] * count
        succ: list[list[int]] = [[] for _ in range(count)]
        pred: list[list[int]] = [[] for _ in range(count)]
        for a, b, _, _ in self.edges:
            succ[a].append(b)
            pred[b].append(a)
            indegree[b] += 1
        order = [v for v in range(count) if indegree[v] == 0]
        cursor = 0
        while cursor < len(order):
            vertex = order[cursor]
            cursor += 1
            for target in succ[vertex]:
                indegree[target] -= 1
                if indegree[target] == 0:
                    order.append(target)
        rank = [0] * count
        for vertex in order:
            for target in succ[vertex]:
                rank[target] = max(rank[target], rank[vertex] + minimum)
        # pull vertices with more successors than predecessors (sources first) down next to their successors
        for vertex in reversed(order):
            if succ[vertex] and len(succ[vertex]) >= len(pred[vertex]):
                lowest = min(rank[t] for t in succ[vertex]) - minimum
                if lowest > rank[vertex]:
                    rank[vertex] = lowest
        top = min(rank) if rank else 0
        rank = [r - top for r in rank]
        self.rank = rank
        # dummies
        self.up: list[list[int]] = [[] for _ in range(count)]
        self.down: list[list[int]] = [[] for _ in range(count)]
        self.chains: list[tuple[int, list[int], bool]] = []            # edge number, vertex chain, reversed
        for a, b, number, flipped in self.edges:
            chain = [a]
            span = rank[b] - rank[a]
            label = graph.edges[number].label
            lca = self._common(self.chains_of[a], self.chains_of[b])
            for step in range(1, span):
                vertex = self._new_dummy(rank[a] + step, lca)
                if label and step == span // 2:
                    lw, lh = text_size(label)
                    self.order_size[vertex] = (lw + 10) if self.vertical else (lh + 6)
                    self.rank_size[vertex] = (lh + 6) if self.vertical else (lw + 10)
                    self.label_of[vertex] = number
                chain.append(vertex)
            chain.append(b)
            for x, y in zip(chain, chain[1:]):
                self.down[x].append(y)
                self.up[y].append(x)
            self.chains.append((number, chain, flipped))
            if len(self.rank) > MAX_LAYOUT_VERTICES:
                raise DiagramError(f"diagram too large for the built-in layout ({MAX_LAYOUT_VERTICES} vertices)")

    @staticmethod
    def _common(first: tuple, second: tuple) -> tuple:
        common = []
        for x, y in zip(first, second):
            if x != y:
                break
            common.append(x)
        return tuple(common)

    def _new_dummy(self, rank: int, chain: tuple) -> int:
        self.rank.append(rank)
        self.order_size.append(0.0)
        self.rank_size.append(0.0)
        self.chains_of.append(chain)
        self.dummy.append(True)
        self.weight.append(8.0)
        self.up.append([])
        self.down.append([])
        return len(self.rank) - 1

    # -- 4: crossing reduction --------------------------------------------
    def order(self) -> None:
        layers_count = max(self.rank) + 1 if self.rank else 0
        layers: list[list[int]] = [[] for _ in range(layers_count)]
        placed = [False] * len(self.rank)
        # initial order: depth-first from the vertices in the file's order
        for root in range(len(self.rank)):
            if placed[root] or self.up[root]:
                continue
            stack = [root]
            while stack:
                vertex = stack.pop()
                if placed[vertex]:
                    continue
                placed[vertex] = True
                layers[self.rank[vertex]].append(vertex)
                stack.extend(reversed(self.down[vertex]))
        for vertex in range(len(self.rank)):
            if not placed[vertex]:
                layers[self.rank[vertex]].append(vertex)
        self.layers = layers
        self.position = [0] * len(self.rank)
        for layer in layers:
            self._group(layer, {v: float(i) for i, v in enumerate(layer)})
        best = [list(layer) for layer in self.layers]
        best_crossings = self.crossings()
        started = time.monotonic()
        for sweep in range(SWEEPS):
            if best_crossings == 0 or time.monotonic() - started > SWEEP_BUDGET_S:
                break
            downward = sweep % 2 == 0
            sequence = range(1, layers_count) if downward else range(layers_count - 2, -1, -1)
            for number in sequence:
                layer = self.layers[number]
                values = {}
                for vertex in layer:
                    neighbours = self.up[vertex] if downward else self.down[vertex]
                    values[vertex] = (sum(self.position[n] for n in neighbours) / len(neighbours)) if neighbours \
                        else float(self.position[vertex])
                self._group(layer, values)
            crossings = self.crossings()
            if crossings < best_crossings:
                best_crossings = crossings
                best = [list(layer) for layer in self.layers]
        self.layers = best
        for layer in self.layers:
            for i, vertex in enumerate(layer):
                self.position[vertex] = i
        self.crossing_count = best_crossings

    def _group(self, layer: list[int], values: dict[int, float]) -> None:
        """Sorts a layer by value, the members of a group kept together (ordered by their mean value)."""
        sums: dict[int, list[float]] = {}
        for vertex in layer:
            for cluster in self.chains_of[vertex]:
                entry = sums.setdefault(cluster, [0.0, 0])
                entry[0] += values[vertex]
                entry[1] += 1

        def key(vertex: int) -> tuple:
            # one (value, id) pair per group level, outermost first, then the vertex itself (a negative id): the
            # members of a group share their prefix and stay together
            levels = [(sums[c][0] / sums[c][1], c) for c in self.chains_of[vertex]]
            return tuple(levels) + ((values[vertex], -1 - vertex),)

        layer.sort(key=key)
        for i, vertex in enumerate(layer):
            self.position[vertex] = i

    def crossings(self) -> int:
        total = 0
        for layer in self.layers[:-1]:
            pairs = sorted((self.position[u], self.position[v]) for u in layer for v in self.down[u])
            total += _inversions([v for _, v in pairs])
        return total

    # -- 5: coordinates -----------------------------------------------------
    def separation(self, a: int, b: int) -> float:
        gap = NODE_SEP if not (self.dummy[a] or self.dummy[b]) else DUMMY_SEP
        gap += self.loop_room.get(a, 0.0)
        chain_a, chain_b = self.chains_of[a], self.chains_of[b]
        common = len(self._common(chain_a, chain_b))
        boundaries = (len(chain_a) - common) + (len(chain_b) - common)
        return (self.order_size[a] + self.order_size[b]) / 2 + gap + boundaries * CLUSTER_PAD

    def coordinates(self) -> None:
        # room for the self loops beside their node, on the side along the layer (right in TB, below in LR)
        self.loop_room: dict[int, float] = {}
        loops_of: dict[int, list[int]] = {}
        for number in self.self_loops:
            loops_of.setdefault(self.index[self.graph.edges[number].source], []).append(number)
        for vertex, numbers in loops_of.items():
            sizes = [text_size(self.graph.edges[n].label) for n in numbers if self.graph.edges[n].label]
            if self.vertical:
                labels = max((w + 10 for w, _ in sizes), default=0.0)
            else:
                labels = sum(h + 6 for _, h in sizes)
            self.loop_room[vertex] = 26 + 10 * (len(numbers) - 1) + labels
        x = [0.0] * len(self.rank)
        offsets: list[list[float]] = []
        for layer in self.layers:
            running, row = 0.0, []
            for i, vertex in enumerate(layer):
                if i:
                    running += self.separation(layer[i - 1], vertex)
                row.append(running)
                x[vertex] = running
            offsets.append(row)
        # centre the layers on each other before the sweeps
        widest = max((row[-1] for row in offsets if row), default=0.0)
        for layer, row in zip(self.layers, offsets):
            if row:
                for vertex in layer:
                    x[vertex] += (widest - row[-1]) / 2

        def place(number: int, neighbours_of) -> None:
            layer = self.layers[number]
            if not layer:
                return
            targets, weights = [], []
            for i, vertex in enumerate(layer):
                neighbours = neighbours_of(vertex)
                wanted = (sum(x[n] for n in neighbours) / len(neighbours)) if neighbours else x[vertex]
                targets.append(wanted - offsets[number][i])
                weights.append(self.weight[vertex] * (1.0 if neighbours else 0.05) *
                               (2.0 if neighbours and all(self.dummy[n] for n in neighbours) and self.dummy[vertex]
                                else 1.0))
            fitted = _pava(targets, weights)
            for i, vertex in enumerate(layer):
                x[vertex] = fitted[i] + offsets[number][i]

        count = len(self.layers)
        for _ in range(6):
            for number in range(1, count):
                place(number, lambda v: self.up[v])
            for number in range(count - 2, -1, -1):
                place(number, lambda v: self.down[v])
        for number in range(count):
            place(number, lambda v: self.up[v] + self.down[v])
        lowest = min(x[v] - self.order_size[v] / 2 for v in range(len(x))) if x else 0.0
        self.x = [value - lowest for value in x]
        # across the layers: each gap gets room for the group borders that end above it and the group titles that
        # start below it; a gap next to a layer of edges only (dummies, labels) is narrower
        first: dict[int, int] = {}
        last: dict[int, int] = {}
        for vertex, chain in enumerate(self.chains_of):
            if not self.dummy[vertex]:
                for cluster in chain:
                    first[cluster] = min(first.get(cluster, self.rank[vertex]), self.rank[vertex])
                    last[cluster] = max(last.get(cluster, self.rank[vertex]), self.rank[vertex])
        thickness = [max((self.rank_size[v] for v in layer), default=0.0) for layer in self.layers]
        has_nodes = [any(not self.dummy[v] for v in layer) for layer in self.layers]
        self.reserve: list[tuple[int, int]] = []
        centres, running = [], 0.0
        for number, size in enumerate(thickness):
            if number:
                upper, lower = self.layers[number - 1], self.layers[number]
                bottoms = max((sum(1 for c in self.chains_of[v] if last[c] == number - 1) for v in upper
                               if not self.dummy[v]), default=0)
                titles = max((sum(1 for c in self.chains_of[v] if first[c] == number) for v in lower
                              if not self.dummy[v]), default=0)
                self.reserve.append((bottoms, titles))
                base = RANK_SEP if has_nodes[number - 1] and has_nodes[number] else RANK_SEP / 2
                sep = base + (12 if self.orthogonal else 0) + bottoms * CLUSTER_PAD + titles * (LINE_H + CLUSTER_PAD)
                running += thickness[number - 1] / 2 + sep + size / 2
            else:
                running = size / 2
            centres.append(running)
        self.thickness = thickness
        self.centres = centres
        self.y = [centres[self.rank[v]] for v in range(len(self.rank))]

    # -- 6: edges -----------------------------------------------------------
    def routes(self) -> list[tuple[int, list[tuple[float, float]], Box | None]]:
        """(edge number, points in TB coordinates, label box) of every edge."""
        ports_out: dict[int, list[tuple[float, int]]] = {}
        ports_in: dict[int, list[tuple[float, int]]] = {}
        for k, (_, chain, _) in enumerate(self.chains):
            ports_out.setdefault(chain[0], []).append((self.x[chain[1]], k))
            ports_in.setdefault(chain[-1], []).append((self.x[chain[-2]], k))
        port_x: dict[tuple[int, int, str], float] = {}
        for ports, side in ((ports_out, "out"), (ports_in, "in")):
            for vertex, items in ports.items():
                items.sort()
                width = self.order_size[vertex] * 0.6
                step = min(16.0, width / max(1, len(items) - 1)) if len(items) > 1 else 0.0
                for i, (_, k) in enumerate(items):
                    port_x[(vertex, k, side)] = self.x[vertex] + (i - (len(items) - 1) / 2) * step
        segments_by_gap: dict[int, list[list]] = {}
        drafts = []
        for k, (number, chain, flipped) in enumerate(self.chains):
            points = [(port_x[(chain[0], k, "out")], self.y[chain[0]] + self.rank_size[chain[0]] / 2)]
            for vertex in chain[1:-1]:
                points.append((self.x[vertex], self.y[vertex]))
            points.append((port_x[(chain[-1], k, "in")], self.y[chain[-1]] - self.rank_size[chain[-1]] / 2))
            # small jogs (a few pixels between a port and the next dummy) are straightened
            for i in range(len(points) - 1):
                if 0 < abs(points[i][0] - points[i + 1][0]) < 8:
                    last = i + 1 == len(points) - 1
                    if not last or abs(points[i][0] - self.x[chain[-1]]) <= self.order_size[chain[-1]] / 2 - 2:
                        points[i + 1] = (points[i][0], points[i + 1][1])
            label_box = None
            for vertex in chain[1:-1]:
                if vertex in self.label_of:
                    w, h = self.order_size[vertex], self.rank_size[vertex]
                    label_box = Box(self.x[vertex] - w / 2, self.y[vertex] - h / 2, w, h)
            drafts.append([number, points, label_box, flipped, chain])
            if self.orthogonal:
                for i in range(len(points) - 1):
                    if abs(points[i][0] - points[i + 1][0]) > 1.0:
                        gap = self.rank[chain[i]]
                        segments_by_gap.setdefault(gap, []).append([k, i, min(points[i][0], points[i + 1][0])])
        tracks: dict[tuple[int, int], float] = {}
        for gap, items in segments_by_gap.items():
            items.sort(key=lambda item: item[2])
            bottom = self.centres[gap] + self.thickness[gap] / 2
            top = self.centres[gap + 1] - self.thickness[gap + 1] / 2
            # keep the horizontal runs out of the group borders and titles around the two layers
            below, above = self.reserve[gap]
            if top - bottom - below * CLUSTER_PAD - above * (LINE_H + CLUSTER_PAD) >= 12:
                bottom += below * CLUSTER_PAD
                top -= above * (LINE_H + CLUSTER_PAD)
            span = max(4.0, top - bottom)
            for n, (k, i, _) in enumerate(items):
                tracks[(k, i)] = bottom + span * (n + 1) / (len(items) + 1)
        result = []
        for k, (number, points, label_box, flipped, chain) in enumerate(drafts):
            if self.orthogonal:
                routed = [points[0]]
                for i in range(len(points) - 1):
                    (x1, _), (x2, y2) = points[i], points[i + 1]
                    if abs(x1 - x2) > 1.0:
                        mid = tracks[(k, i)]
                        routed += [(x1, mid), (x2, mid)]
                    routed.append((x2, y2))
                points = _simplify(routed)
            if flipped:
                points = list(reversed(points))
            result.append((number, points, label_box))
        return result


def _simplify(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    cleaned: list[tuple[float, float]] = []
    for point in points:
        if cleaned and abs(cleaned[-1][0] - point[0]) < 0.01 and abs(cleaned[-1][1] - point[1]) < 0.01:
            continue
        cleaned.append(point)
    result = cleaned[:2]
    for point in cleaned[2:]:
        (ax, ay), (bx, by) = result[-2], result[-1]
        if (abs(ax - bx) < 0.01 and abs(bx - point[0]) < 0.01) or (abs(ay - by) < 0.01 and abs(by - point[1]) < 0.01):
            result[-1] = point
        else:
            result.append(point)
    return result


def _rotate(layout_points, direction: str):
    """TB coordinates (x along the layer, y across) -> the graph's direction."""
    if direction == "TB":
        return layout_points
    if direction == "BT":
        return [(x, -y) for x, y in layout_points]
    if direction == "LR":
        return [(y, x) for x, y in layout_points]
    return [(-y, x) for x, y in layout_points]


def _rotate_box(box: Box, direction: str) -> Box:
    corners = _rotate([(box.x, box.y), (box.x + box.w, box.y + box.h)], direction)
    (x1, y1), (x2, y2) = corners
    return Box(min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1))


def layered(graph: Graph, orthogonal: bool = True) -> Layout:
    graph.check_nesting()                    # every vertex keeps its group chain (review 2026-10-29)
    engine = _Layered(graph, orthogonal)
    engine.build()
    engine.order()
    engine.coordinates()
    raw_routes = engine.routes()
    direction = graph.direction
    layout = Layout(0, 0, graph.kind, orthogonal=orthogonal)
    for i, node_id in enumerate(engine.ids):
        w, h = engine.order_size[i], engine.rank_size[i]
        layout.nodes[node_id] = _rotate_box(Box(engine.x[i] - w / 2, engine.y[i] - h / 2, w, h), direction)
    for number, points, label_box in raw_routes:
        edge = graph.edges[number]
        route = Route(_rotate(points, direction), edge.label,
                      _rotate_box(label_box, direction) if label_box else None, edge.style, edge.head, edge.tail,
                      edge.head_label, edge.tail_label, index=number)
        layout.routes.append(route)
    loops_drawn: dict[str, list] = {}
    totals = Counter(graph.edges[n].source for n in engine.self_loops)   # once, not per loop (review 2026-10-29)
    for number in engine.self_loops:
        edge = graph.edges[number]
        box = layout.nodes[edge.source]
        drawn = loops_drawn.setdefault(edge.source, [0, 0.0])     # loops so far, label offset so far
        reach = 22 + 10 * drawn[0]
        total = totals[edge.source]
        label_box = None
        lw, lh = text_size(edge.label) if edge.label else (0.0, 0.0)
        if engine.vertical:
            right = box.x + box.w
            points = [(right, box.cy - 8), (right + reach, box.cy - 8), (right + reach, box.cy + 8), (right, box.cy + 8)]
            if edge.label:
                label_box = Box(right + 26 + 10 * (total - 1), box.cy - 8 + drawn[1], lw + 10, lh + 6)
                drawn[1] += lh + 8
        else:
            bottom = box.y + box.h
            points = [(box.cx + 8, bottom), (box.cx + 8, bottom + reach), (box.cx - 8, bottom + reach), (box.cx - 8, bottom)]
            if edge.label:
                label_box = Box(box.cx - lw / 2 - 5, bottom + 26 + 10 * (total - 1) + drawn[1], lw + 10, lh + 6)
                drawn[1] += lh + 6
        drawn[0] += 1
        layout.routes.append(Route(points, edge.label, label_box, edge.style, edge.head, edge.tail,
                                   edge.head_label, edge.tail_label, index=number))
    for route in layout.routes:
        if route.head_label and len(route.points) > 1:
            route.head_label_at = _end_label_at(route.points, True)
        if route.tail_label and len(route.points) > 1:
            route.tail_label_at = _end_label_at(route.points, False)
    _cluster_boxes(graph, layout)
    _finish(graph, layout)
    return layout
