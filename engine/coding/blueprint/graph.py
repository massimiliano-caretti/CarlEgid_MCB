"""
The steps' graph: which must wait for which, which may run side by side, and where that is unsafe.

Ancestors are kept as integer bit sets (one bit per step), so "is there a path between a and b" is one AND and the
whole analysis of a 200-step blueprint stays well under a millisecond per step. No marker in the text says that two
steps are parallel: it follows from the graph (no path either way), and two such steps touching the same file are a
conflict to settle by ordering them.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from engine.coding.blueprint.model import Step


@dataclass
class StepGraph:
    ids: list[str]
    index: dict[str, int]
    parents: list[list[int]]                 # known dependencies only (unknown ids are the audit's finding)
    cycle: list[str]                         # one cycle found, as step ids in order ([] = none)
    ancestors: list[int]                     # bit set of every step before each one (empty when there is a cycle)

    def ordered(self, a: int, b: int) -> bool:
        """A path between the two steps, either way."""
        return bool(self.ancestors[a] >> b & 1 or self.ancestors[b] >> a & 1)


def build(steps: list[Step]) -> StepGraph:
    ids = [step.id for step in steps]
    index: dict[str, int] = {}
    for position, step_id in enumerate(ids):
        index.setdefault(step_id, position)
    parents = [sorted({index[item] for item in step.after if item in index and index[item] != position})
               for position, step in enumerate(steps)]
    cycle = _cycle(ids, parents)
    ancestors = [] if cycle else _ancestors(parents)
    return StepGraph(ids, index, parents, cycle, ancestors)


def _cycle(ids: list[str], parents: list[list[int]]) -> list[str]:
    """One dependency cycle (iterative depth-first search, no recursion limit), [] when the graph is acyclic."""
    WHITE, GREY, BLACK = 0, 1, 2
    colour = [WHITE] * len(ids)
    for start in range(len(ids)):
        if colour[start] != WHITE:
            continue
        stack, path = [(start, iter(parents[start]))], [start]
        colour[start] = GREY
        while stack:
            node, children = stack[-1]
            child = next(children, None)
            if child is None:
                colour[node] = BLACK
                stack.pop()
                path.pop()
            elif colour[child] == GREY:
                loop = path[path.index(child):]
                return [ids[item] for item in loop] + [ids[child]]
            elif colour[child] == WHITE:
                colour[child] = GREY
                stack.append((child, iter(parents[child])))
                path.append(child)
    return []


def _ancestors(parents: list[list[int]]) -> list[int]:
    found = [0] * len(parents)
    for node in _topological(parents):
        bits = 0
        for parent in parents[node]:
            bits |= found[parent] | (1 << parent)
        found[node] = bits
    return found


def _topological(parents: list[list[int]]) -> list[int]:
    waiting = [len(items) for items in parents]
    children: list[list[int]] = [[] for _ in parents]
    for node, items in enumerate(parents):
        for parent in items:
            children[parent].append(node)
    ready = deque(node for node, count in enumerate(waiting) if count == 0)
    order = []
    while ready:
        node = ready.popleft()
        order.append(node)
        for child in children[node]:
            waiting[child] -= 1
            if waiting[child] == 0:
                ready.append(child)
    return order


def layers(graph: StepGraph) -> list[list[str]]:
    """The steps in waves: every step of a wave may start once the earlier waves are done ([] with a cycle)."""
    if graph.cycle:
        return []
    depth = [0] * len(graph.ids)
    for node in _topological(graph.parents):
        depth[node] = max((depth[parent] + 1 for parent in graph.parents[node]), default=0)
    waves: dict[int, list[str]] = {}
    for node, level in enumerate(depth):
        waves.setdefault(level, []).append(graph.ids[node])
    return [waves[level] for level in sorted(waves)]


def shared_files(graph: StepGraph, steps: list[Step]) -> list[tuple[str, str, list[str]]]:
    """Pairs of steps with no order between them that touch the same file: (a, b, files), in a stable order."""
    if graph.cycle:
        return []
    owners: dict[str, list[int]] = {}
    for position, step in enumerate(steps):
        for path in dict.fromkeys(step.files):
            owners.setdefault(path, []).append(position)
    clashes: dict[tuple[int, int], list[str]] = {}
    for path, positions in owners.items():
        for i, a in enumerate(positions):
            for b in positions[i + 1:]:
                if not graph.ordered(a, b):
                    clashes.setdefault((a, b), []).append(path)
    return [(steps[a].id, steps[b].id, sorted(files)) for (a, b), files in sorted(clashes.items())]


__all__ = ["StepGraph", "build", "layers", "shared_files"]
