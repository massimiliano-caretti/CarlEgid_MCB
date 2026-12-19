"""
Exact, stdlib-only algorithms of the reasoning benchmark (RSN-BENCH, eval/reasoning/): the generators compute each
problem's reference answer with them, the checkers re-verify an answer with them. Small instances only (the
generators keep every search in milliseconds), so every optimum here is proven by exhaustive search or by an exact
algorithm, never estimated.
"""

from __future__ import annotations

import heapq
import itertools
from collections import deque
from math import gcd


# --------------------------------------------------------------------------- #
# Partitions into groups (colouring, with optional capacity / together rules)
# --------------------------------------------------------------------------- #

def _together_ok(groups: list[list[str]], together: list[tuple[str, str]]) -> bool:
    where = {item: index for index, group in enumerate(groups) for item in group}
    return all(where.get(a) == where.get(b) for a, b in together)


def min_partition(items: list[str], conflicts: list[tuple[str, str]], capacity: int | None = None,
                  together: list[tuple[str, str]] | None = None) -> tuple[int, list[list[str]]]:
    """The fewest groups with no conflicting pair inside a group (and at most `capacity` items per group, and each
    `together` pair in one group): exhaustive branch and bound, so the count is proven minimal."""
    clash = {frozenset(pair) for pair in conflicts}
    together = list(together or [])
    best: list = [len(items) + 1, None]
    groups: list[list[str]] = []

    def place(index: int) -> None:
        if len(groups) >= best[0]:
            return
        if index == len(items):
            if _together_ok(groups, together):
                best[0], best[1] = len(groups), [list(g) for g in groups]
            return
        item = items[index]
        for group in groups:
            if (capacity is None or len(group) < capacity) and all(frozenset((item, o)) not in clash for o in group):
                group.append(item)
                place(index + 1)
                group.pop()
        groups.append([item])
        place(index + 1)
        groups.pop()

    place(0)
    return best[0], best[1] or []


def partition_ok(groups, items: list[str], conflicts, capacity: int | None = None, together=None) -> bool:
    """A proper partition of exactly `items` (no conflict inside a group, capacity and together rules kept)."""
    if not isinstance(groups, list) or not all(isinstance(g, list) and g for g in groups):
        return False
    flat = [str(x) for g in groups for x in g]
    if sorted(flat) != sorted(items):
        return False
    clean = [[str(x) for x in g] for g in groups]
    clash = {frozenset(pair) for pair in conflicts}
    for group in clean:
        if capacity is not None and len(group) > capacity:
            return False
        if any(frozenset(pair) in clash for pair in itertools.combinations(group, 2)):
            return False
    return _together_ok(clean, [tuple(p) for p in together or []])


# --------------------------------------------------------------------------- #
# Paths
# --------------------------------------------------------------------------- #

def adjacency(edges: list[list]) -> dict[str, dict[str, int]]:
    graph: dict[str, dict[str, int]] = {}
    for a, b, w in edges:
        graph.setdefault(a, {})[b] = w
        graph.setdefault(b, {})[a] = w
    return graph


def shortest(edges: list[list], source: str, target: str) -> tuple[int | None, list[str]]:
    """Dijkstra on an undirected graph with non-negative integer weights: (cost, path) or (None, [])."""
    graph = adjacency(edges)
    queue, seen = [(0, source, [source])], set()
    while queue:
        cost, node, path = heapq.heappop(queue)
        if node in seen:
            continue
        if node == target:
            return cost, path
        seen.add(node)
        for other, weight in sorted(graph.get(node, {}).items()):
            if other not in seen:
                heapq.heappush(queue, (cost + weight, other, path + [other]))
    return None, []


def simple_paths(edges: list[list], source: str, target: str, limit: int = 4000) -> list[list[str]]:
    """Every simple path source -> target (bounded), in a deterministic order."""
    graph, found = adjacency(edges), []

    def walk(node: str, path: list[str]) -> None:
        if len(found) >= limit:
            return
        if node == target:
            found.append(list(path))
            return
        for other in sorted(graph.get(node, {})):
            if other not in path:
                path.append(other)
                walk(other, path)
                path.pop()

    walk(source, [source])
    return found


def path_cost(edges: list[list], path, metric: str = "sum") -> int | None:
    """The cost of a path along existing edges (sum of weights, or the smallest weight for "bottleneck")."""
    graph = adjacency(edges)
    if not isinstance(path, list) or len(path) < 2:
        return None
    weights = []
    for a, b in zip(path, path[1:]):
        weight = graph.get(str(a), {}).get(str(b))
        if weight is None:
            return None
        weights.append(weight)
    if len(set(map(str, path))) != len(path):
        return None
    return sum(weights) if metric == "sum" else min(weights)


def best_bottleneck(edges: list[list], source: str, target: str) -> tuple[int | None, list[str]]:
    """The path maximising its smallest edge weight (exhaustive over simple paths)."""
    best, chosen = None, []
    for path in simple_paths(edges, source, target):
        value = path_cost(edges, path, "bottleneck")
        if value is not None and (best is None or value > best):
            best, chosen = value, path
    return best, chosen


def max_flow(edges: list[list], source: str, sink: str) -> int:
    """Edmonds-Karp on a directed graph with integer capacities."""
    capacity: dict[str, dict[str, int]] = {}
    for a, b, c in edges:
        capacity.setdefault(a, {}).setdefault(b, 0)
        capacity[a][b] += c
        capacity.setdefault(b, {}).setdefault(a, 0)
    capacity.setdefault(source, {})
    flow = 0
    while True:
        parent = {source: None}
        queue = deque([source])
        while queue and sink not in parent:
            node = queue.popleft()
            for other, left in sorted(capacity[node].items()):
                if left > 0 and other not in parent:
                    parent[other] = node
                    queue.append(other)
        if sink not in parent:
            return flow
        push, node = None, sink
        while parent[node] is not None:
            left = capacity[parent[node]][node]
            push = left if push is None else min(push, left)
            node = parent[node]
        node = sink
        while parent[node] is not None:
            capacity[parent[node]][node] -= push
            capacity[node][parent[node]] += push
            node = parent[node]
        flow += push


# --------------------------------------------------------------------------- #
# Optimisation and counting
# --------------------------------------------------------------------------- #

def knapsack(weights: list[int], values: list[int], capacity: int) -> tuple[int, list[int]]:
    """0/1 knapsack by dynamic programming: (best value, chosen indices)."""
    n = len(weights)
    table = [[0] * (capacity + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        for c in range(capacity + 1):
            table[i][c] = table[i - 1][c]
            if weights[i - 1] <= c:
                table[i][c] = max(table[i][c], table[i - 1][c - weights[i - 1]] + values[i - 1])
    chosen, c = [], capacity
    for i in range(n, 0, -1):
        if table[i][c] != table[i - 1][c]:
            chosen.append(i - 1)
            c -= weights[i - 1]
    return table[n][capacity], sorted(chosen)


def greedy_knapsack(weights: list[int], values: list[int], capacity: int) -> tuple[int, list[int]]:
    """The value-per-weight greedy fill (the plausible wrong method)."""
    order = sorted(range(len(weights)), key=lambda i: (-values[i] / weights[i], i))
    chosen, left = [], capacity
    for i in order:
        if weights[i] <= left:
            chosen.append(i)
            left -= weights[i]
    return sum(values[i] for i in chosen), sorted(chosen)


def critical_path(durations: dict[str, int], needs: dict[str, list[str]]) -> int:
    """Earliest finish of every task with unlimited parallel workers."""
    finish: dict[str, int] = {}

    def end(task: str) -> int:
        if task not in finish:
            finish[task] = durations[task] + max((end(p) for p in needs.get(task, [])), default=0)
        return finish[task]

    return max(end(task) for task in durations)


def lcm(*numbers: int) -> int:
    value = 1
    for n in numbers:
        value = value * n // gcd(value, n)
    return value


def count_ways(total: int, steps: list[int]) -> int:
    ways = [1] + [0] * total
    for n in range(1, total + 1):
        ways[n] = sum(ways[n - s] for s in steps if s <= n)
    return ways[total]


def lis_length(values: list[int]) -> int:
    tails: list[int] = []
    for v in values:
        lo, hi = 0, len(tails)
        while lo < hi:
            mid = (lo + hi) // 2
            if tails[mid] < v:
                lo = mid + 1
            else:
                hi = mid
        tails[lo:lo + 1] = [v]
    return len(tails)


def divisible_subarrays(values: list[int], k: int) -> int:
    seen, prefix, count = {0: 1}, 0, 0
    for v in values:
        prefix = (prefix + v) % k
        count += seen.get(prefix, 0)
        seen[prefix] = seen.get(prefix, 0) + 1
    return count


def min_coins(amount: int, coins: list[int]) -> int | None:
    best = [0] + [None] * amount
    for a in range(1, amount + 1):
        options = [best[a - c] for c in coins if c <= a and best[a - c] is not None]
        best[a] = min(options) + 1 if options else None
    return best[amount]


def greedy_coins(amount: int, coins: list[int]) -> int | None:
    count = 0
    for c in sorted(coins, reverse=True):
        count += amount // c
        amount %= c
    return count if amount == 0 else None


def bfs_plan(start, target_test, moves, max_depth: int = 12):
    """Breadth-first search: the shortest list of move names from start to a state passing target_test.
    moves(state) -> [(name, next_state)]. None when unreachable within max_depth."""
    queue, seen = deque([(start, [])]), {start}
    while queue:
        state, plan = queue.popleft()
        if target_test(state):
            return plan
        if len(plan) >= max_depth:
            continue
        for name, nxt in moves(state):
            if nxt not in seen:
                seen.add(nxt)
                queue.append((nxt, plan + [name]))
    return None


def number_moves(ops: dict[str, tuple[str, int]], limit: int = 10_000):
    """Moves of the number machine: op name -> (kind add | mul | sub, amount), values kept in 0..limit."""
    def moves(value: int):
        found = []
        for name, (kind, amount) in sorted(ops.items()):
            nxt = value + amount if kind == "add" else value * amount if kind == "mul" else value - amount
            if 0 <= nxt <= limit:
                found.append((name, nxt))
        return found
    return moves


def jug_moves(capacity_a: int, capacity_b: int):
    def moves(state: tuple[int, int]):
        a, b = state
        pour_ab = min(a, capacity_b - b)
        pour_ba = min(b, capacity_a - a)
        return [("fill A", (capacity_a, b)), ("fill B", (a, capacity_b)), ("empty A", (0, b)), ("empty B", (a, 0)),
                ("pour A into B", (a - pour_ab, b + pour_ab)), ("pour B into A", (a + pour_ba, b - pour_ba))]
    return moves


def run_plan(start, plan, moves):
    """The state a plan of move names reaches (None when a name is not a legal move)."""
    state = start
    for name in plan:
        options = dict(moves(state))
        if name not in options:
            return None
        state = options[name]
    return state
