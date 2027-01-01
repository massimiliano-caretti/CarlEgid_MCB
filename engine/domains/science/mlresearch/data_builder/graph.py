"""
The blocks as a graph: a block depends on every block its templates and expressions read. order() is the run order
(Kahn's algorithm, the author's order kept wherever the dependencies allow it, so a filter or a dedupe listed early
runs before the costly blocks listed after it); cycle() names one cycle when there is no order.
"""

from __future__ import annotations

import heapq


def order(ids: list[str], needs: dict[str, set[str]]) -> list[str] | None:
    """The run order, or None when the blocks form a cycle. needs: block -> the blocks it reads (all known ids)."""
    position = {block: index for index, block in enumerate(ids)}
    waiting = {block: len(needs.get(block, ())) for block in ids}
    users: dict[str, list[str]] = {block: [] for block in ids}
    for block in ids:
        for need in needs.get(block, ()):
            users[need].append(block)
    ready = [position[block] for block in ids if not waiting[block]]
    heapq.heapify(ready)
    done: list[str] = []
    while ready:
        block = ids[heapq.heappop(ready)]
        done.append(block)
        for user in users[block]:
            waiting[user] -= 1
            if not waiting[user]:
                heapq.heappush(ready, position[user])
    return done if len(done) == len(ids) else None


def cycle(ids: list[str], needs: dict[str, set[str]]) -> list[str]:
    """One cycle as a path that ends where it starts ([a, b, a]: a reads b, b reads a); [] when there is none."""
    state: dict[str, int] = {}                     # 1: on the current path, 2: finished
    path: list[str] = []

    def visit(block: str) -> list[str]:
        state[block] = 1
        path.append(block)
        for need in sorted(needs.get(block, ())):
            if state.get(need) == 1:
                return path[path.index(need):] + [need]
            if need not in state:
                found = visit(need)
                if found:
                    return found
        path.pop()
        state[block] = 2
        return []

    for block in ids:
        if block not in state:
            found = visit(block)
            if found:
                return found                       # in reading order: a reads b reads ... reads a
    return []

