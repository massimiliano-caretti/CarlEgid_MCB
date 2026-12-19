"""
Solvers of the reasoning method library (RSN-2, engine/agents/reasoning/methods/) that the laboratory did not have:
plain functions, standard library only, each returning a laboratory result (core.Result.to_dict(): value, status,
checks) whose checks are an independent second way to the value. They are not math_lab operations (no schema grows):
run_python reaches them (pylib is on its path):

    from carlegid_math import methods
    methods.queue_mmc(arrival_rate=12, service_rate=5, servers=3)["result"]

  knapsack           0/1 knapsack by dynamic programming (checked by brute force up to 16 items)
  csp_solve          finite-domain constraint satisfaction by backtracking with forward checking (re-verified)
  arc_consistency    AC-3 domain reduction: forced values, impossible ones, an empty domain (checked by csp_solve)
  master_theorem     T(n) = a T(n/b) + n^d log^k n: the growth class (checked by evaluating the recurrence)
  monotone_search    the smallest x in [low, high] where a monotone predicate turns true (boundary re-checked)
  queue_mmc          M/M/c queue: utilisation, P(wait), Lq, Wq, W, L (Little's law; M/M/1 closed form)
  pareto_front       the non-dominated options, and a weighted pick among them (dominance re-checked)
  bayes_update       posterior over exclusive hypotheses (batch against sequential updating)
  most_informative   expected information gain of each measurement (mutual information computed both ways)
  state_machine      reachable / unreachable / dead-end states and the shortest input sequence to each target
  bin_packing        bounded batches: first-fit decreasing, a lower bound, the exact optimum up to EXACT_ITEMS items
  reuse_by_key       repeated keys of one immutable snapshot: each distinct key once, the input order rebuilt
  widest_path        the route whose weakest link is strongest (max-min; min-max with sense="min")
"""

from __future__ import annotations

import heapq
import itertools
import math
from collections import deque
from typing import Any, Callable

from carlegid_math.core import MathLabError, Result

BRUTE_ITEMS = 16
SEARCH_SAMPLES = 8
OPS: dict[str, Callable[[Any, Any], bool]] = {
    "!=": lambda a, b: a != b, "==": lambda a, b: a == b, "<": lambda a, b: a < b, "<=": lambda a, b: a <= b,
    ">": lambda a, b: a > b, ">=": lambda a, b: a >= b, "adjacent": lambda a, b: abs(a - b) == 1,
    "not_adjacent": lambda a, b: abs(a - b) != 1}


# --------------------------------------------------------------------------- #
# Dynamic programming
# --------------------------------------------------------------------------- #

def knapsack(weights: list[int], values: list[float], capacity: int, labels: list[str] | None = None) -> dict:
    """0/1 knapsack: the most value within an integer capacity, by a table over (items, capacity)."""
    n = len(weights)
    if n != len(values) or any(int(w) != w or w < 0 for w in weights) or capacity < 0:
        raise MathLabError("weights (non-negative integers), values and capacity must match")
    labels = labels or [str(i) for i in range(n)]
    table = [[0.0] * (capacity + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        w, v = int(weights[i - 1]), values[i - 1]
        for c in range(capacity + 1):
            table[i][c] = max(table[i - 1][c], table[i - 1][c - w] + v) if w <= c else table[i - 1][c]
    chosen, c = [], capacity
    for i in range(n, 0, -1):
        if table[i][c] != table[i - 1][c]:
            chosen.append(i - 1)
            c -= int(weights[i - 1])
    chosen.reverse()
    best = table[n][capacity]
    result = Result(value={"value": best, "items": [labels[i] for i in chosen],
                           "weight": sum(weights[i] for i in chosen)}, method="dynamic programming table")
    result.check("the chosen items fit and add up to the value",
                 sum(weights[i] for i in chosen) <= capacity and abs(sum(values[i] for i in chosen) - best) < 1e-9)
    if n <= BRUTE_ITEMS:
        brute = max(sum(values[i] for i in pick) for r in range(n + 1) for pick in itertools.combinations(range(n), r)
                    if sum(weights[i] for i in pick) <= capacity)
        result.check("brute force over every subset", abs(brute - best) < 1e-9, f"{brute:g}")
    return result.to_dict()


# --------------------------------------------------------------------------- #
# Constraint satisfaction and propagation
# --------------------------------------------------------------------------- #

def _constraint(c: list, variables: dict) -> tuple[Callable, list[str]]:
    """A constraint [op, a, b] (a, b: variable names or constants) or ["all_different", [names]] as (test, scope)."""
    if not isinstance(c, (list, tuple)) or not c:
        raise MathLabError(f"a constraint is [op, a, b]: {c}")
    if c[0] == "all_different":
        scope = list(c[1])
        return (lambda values: len(set(values)) == len(values)), scope
    if c[0] not in OPS or len(c) != 3:
        raise MathLabError(f"unknown constraint {c}: ops {', '.join(OPS)} or all_different")
    op = OPS[c[0]]
    a, b = c[1], c[2]
    a_var, b_var = isinstance(a, str) and a in variables, isinstance(b, str) and b in variables
    if a_var and b_var:
        return (lambda values: op(values[0], values[1])), [a, b]
    if a_var:
        return (lambda values: op(values[0], b)), [a]
    if b_var:
        return (lambda values: op(a, values[0])), [b]
    raise MathLabError(f"constraint {c} names no variable")


def _compile(variables: dict, constraints: list) -> list[tuple[Callable, list[str]]]:
    if not variables or not all(isinstance(v, list) and v for v in variables.values()):
        raise MathLabError("variables: {name: [possible values]} with at least one value each")
    return [_constraint(c, variables) for c in constraints]


def _search(variables: dict, compiled: list, limit: int) -> list[dict]:
    names = sorted(variables, key=lambda n: len(variables[n]))
    found: list[dict] = []
    assignment: dict = {}

    def consistent() -> bool:
        return all(test([assignment[s] for s in scope]) for test, scope in compiled
                   if all(s in assignment for s in scope))

    def walk(index: int) -> None:
        if len(found) >= limit:
            return
        if index == len(names):
            found.append(dict(assignment))
            return
        for value in variables[names[index]]:
            assignment[names[index]] = value
            if consistent():
                walk(index + 1)
            del assignment[names[index]]

    walk(0)
    return found


def csp_solve(variables: dict, constraints: list, limit: int = 2) -> dict:
    """Assignments keeping every constraint (at most `limit`; 2 tells a unique solution from several)."""
    compiled = _compile(variables, constraints)
    solutions = _search(variables, compiled, max(1, int(limit)))
    result = Result(value={"solutions": solutions, "count": len(solutions),
                           "unique": len(solutions) == 1 if limit >= 2 else None}, method="backtracking")
    result.check("every solution re-checked against every constraint",
                 all(test([s[v] for v in scope]) for s in solutions for test, scope in compiled), f"{len(solutions)}")
    return result.to_dict()


def arc_consistency(variables: dict, constraints: list) -> dict:
    """AC-3 on the binary constraints: the values each variable can still take (forced ones, impossible ones)."""
    compiled = _compile(variables, constraints)
    domains = {name: list(values) for name, values in variables.items()}
    for test, scope in compiled:                       # unary constraints first
        if len(scope) == 1:
            domains[scope[0]] = [v for v in domains[scope[0]] if test([v])]
    arcs = [(test, scope) for test, scope in compiled if len(scope) == 2]
    queue = deque(arcs + [(lambda vs, t=t: t([vs[1], vs[0]]), [s[1], s[0]]) for t, s in arcs])
    every = list(queue)
    while queue:
        test, (x, y) = queue.popleft()
        kept = [vx for vx in domains[x] if any(test([vx, vy]) for vy in domains[y])]
        if len(kept) < len(domains[x]):
            domains[x] = kept
            queue.extend(arc for arc in every if arc[1][1] == x and arc[1][0] != y)
    empty = sorted(name for name, values in domains.items() if not values)
    result = Result(value={"domains": domains, "forced": {n: v[0] for n, v in domains.items() if len(v) == 1},
                           "removed": {n: [x for x in variables[n] if x not in domains[n]] for n in variables},
                           "unsatisfiable": bool(empty)}, method="AC-3")
    if math.prod(len(v) for v in variables.values()) <= 200_000:
        solutions = _search(variables, compiled, 200_000)
        lost = [s for s in solutions if any(s[n] not in domains[n] for n in s)]
        result.check("no solution is lost by the reduction (exhaustive search)", not lost, f"{len(solutions)}")
    return result.to_dict()


# --------------------------------------------------------------------------- #
# Divide and conquer, search
# --------------------------------------------------------------------------- #

def master_theorem(a: float, b: float, d: float, log_power: int = 0) -> dict:
    """T(n) = a T(n/b) + n^d (log n)^k with a >= 1, b > 1: the growth class of the three cases."""
    if a < 1 or b <= 1 or d < 0 or log_power < 0:
        raise MathLabError("needs a >= 1, b > 1, d >= 0, log_power >= 0")
    critical = math.log(a, b)
    if abs(d - critical) < 1e-12:
        growth, case = f"n^{d:g} log^{log_power + 1} n", 2
        model = lambda n: n ** d * math.log(n) ** (log_power + 1)  # noqa: E731
    elif d < critical:
        growth, case = f"n^{critical:.4g}", 1
        model = lambda n: n ** critical  # noqa: E731
    else:
        growth, case = f"n^{d:g}" + (f" log^{log_power} n" if log_power else ""), 3
        model = lambda n: n ** d * (math.log(n) ** log_power if log_power else 1)  # noqa: E731
    memo: dict[int, float] = {}

    def T(k: int) -> float:                            # n = b^k, T(1) = 1
        if k == 0:
            return 1.0
        if k not in memo:
            n = b ** k
            memo[k] = a * T(k - 1) + n ** d * (math.log(n) ** log_power)
        return memo[k]

    ratios = [T(k) / model(b ** k) for k in (12, 16, 20, 24)]
    result = Result(value={"case": case, "growth": f"Theta({growth})", "critical_exponent": critical},
                    method="master theorem")
    result.check("T(n) / predicted growth settles as n grows (recurrence evaluated at n = b^12 .. b^24)",
                 ratios[-1] > 0 and abs(ratios[-1] / ratios[-2] - 1) < 0.15, ", ".join(f"{r:.3g}" for r in ratios))
    return result.to_dict()


def monotone_search(predicate: Callable[[int], bool], low: int, high: int) -> dict:
    """The smallest integer x in [low, high] with predicate(x) true, for a predicate false ... false true ... true;
    None when predicate(high) is false. Every probe and a few extra sampled points are checked for order: a
    non-monotone predicate they see is reported (a narrow bump between them cannot be seen)."""
    calls = 0
    seen: dict[int, bool] = {}

    def test(x: int) -> bool:
        nonlocal calls
        calls += 1
        seen[x] = bool(predicate(x))
        return seen[x]

    if low > high:
        raise MathLabError("low must not exceed high")
    if not test(high):
        found = None
    else:
        lo, hi = low, high
        while lo < hi:
            mid = (lo + hi) // 2
            if test(mid):
                hi = mid
            else:
                lo = mid + 1
        found = lo
    search_calls = calls
    result = Result(value={"smallest": found, "calls": search_calls}, method="binary search")
    if found is not None:
        result.check("the boundary: true at x, false at x - 1", test(found) and (found == low or not test(found - 1)))
    step = max(1, (high - low) // SEARCH_SAMPLES)
    for x in range(low, high + 1, step):
        test(x)
    ordered = [seen[x] for x in sorted(seen)]
    monotone = all(not (s1 and not s2) for s1, s2 in zip(ordered, ordered[1:]))
    result.check("monotone at every probed and sampled point (never true then false)", monotone, f"{len(seen)} points")
    return result.to_dict()


# --------------------------------------------------------------------------- #
# Queues
# --------------------------------------------------------------------------- #

def queue_mmc(arrival_rate: float, service_rate: float, servers: int = 1) -> dict:
    """M/M/c in steady state (Poisson arrivals, exponential service, c identical servers); rates per the same time
    unit. Unstable (utilisation >= 1) is refused: the queue grows without bound."""
    lam, mu, c = float(arrival_rate), float(service_rate), int(servers)
    if lam <= 0 or mu <= 0 or c < 1:
        raise MathLabError("arrival_rate and service_rate must be positive, servers at least 1")
    rho = lam / (c * mu)
    if rho >= 1:
        raise MathLabError(f"unstable: utilisation {rho:.3f} >= 1 (arrivals faster than {c} server(s) can serve)")
    a = lam / mu
    tail = a ** c / (math.factorial(c) * (1 - rho))
    p_wait = tail / (sum(a ** k / math.factorial(k) for k in range(c)) + tail)       # Erlang C
    lq = p_wait * rho / (1 - rho)
    wq = lq / lam
    w = wq + 1 / mu
    length = lam * w
    result = Result(value={"utilisation": rho, "p_wait": p_wait, "Lq": lq, "Wq": wq, "W": w, "L": length},
                    method="Erlang C")
    result.check("Little's law: L = lambda W and L = Lq + lambda / mu", abs(length - (lq + a)) < 1e-9)
    if c == 1:
        result.check("M/M/1 closed form Lq = rho^2 / (1 - rho)", abs(lq - rho * rho / (1 - rho)) < 1e-9)
    return result.to_dict()


# --------------------------------------------------------------------------- #
# Several objectives
# --------------------------------------------------------------------------- #

def _dominates(x: dict, y: dict, senses: dict) -> bool:
    better = [(x[k] < y[k]) if s == "min" else (x[k] > y[k]) for k, s in senses.items()]
    worse = [(x[k] > y[k]) if s == "min" else (x[k] < y[k]) for k, s in senses.items()]
    return any(better) and not any(worse)


def pareto_front(options: dict, senses: dict, weights: dict | None = None) -> dict:
    """options {name: {objective: value}}, senses {objective: min | max}; weights (optional): the pick among the
    non-dominated options by the weighted sum of objectives scaled to 0..1."""
    if not options or not senses or any(s not in ("min", "max") for s in senses.values()):
        raise MathLabError("options {name: {objective: value}} and senses {objective: min | max}")
    names = sorted(options)
    front = [n for n in names if not any(_dominates(options[m], options[n], senses) for m in names if m != n)]
    pick = None
    if weights:
        span = {k: (min(options[n][k] for n in names), max(options[n][k] for n in names)) for k in senses}

        def score(name: str) -> float:
            total = 0.0
            for k, s in senses.items():
                lo, hi = span[k]
                scaled = 0.0 if hi == lo else (options[name][k] - lo) / (hi - lo)
                total += float(weights.get(k, 0)) * (1 - scaled if s == "min" else scaled)
            return total
        pick = max(front, key=lambda n: (score(n), n))
    result = Result(value={"front": front, "dominated": [n for n in names if n not in front], "pick": pick},
                    method="pairwise dominance")
    result.check("every dominated option has a dominator on the front, no front option is dominated",
                 all(any(_dominates(options[f], options[n], senses) for f in front) for n in names if n not in front)
                 and not any(_dominates(options[m], options[f], senses) for f in front for m in names))
    return result.to_dict()


# --------------------------------------------------------------------------- #
# Uncertainty and information
# --------------------------------------------------------------------------- #

def bayes_update(priors: dict, likelihoods: dict) -> dict:
    """Posterior over exclusive, exhaustive hypotheses: priors {h: p}, likelihoods {h: p(evidence | h)} or
    {h: [p(e1 | h), p(e2 | h), ...]} for independent pieces of evidence."""
    total = sum(priors.values())
    if not priors or abs(total - 1) > 1e-6 or any(p < 0 for p in priors.values()):
        raise MathLabError(f"priors must be non-negative and add up to 1 (they add up to {total:g})")
    if set(likelihoods) != set(priors):
        raise MathLabError("likelihoods must give every hypothesis of the priors")
    lists = {h: (v if isinstance(v, list) else [v]) for h, v in likelihoods.items()}
    joint = {h: priors[h] * math.prod(lists[h]) for h in priors}
    evidence = sum(joint.values())
    if evidence <= 0:
        raise MathLabError("the evidence is impossible under every hypothesis")
    posterior = {h: joint[h] / evidence for h in priors}
    sequential = dict(priors)
    for i in range(max(len(v) for v in lists.values())):
        step = {h: sequential[h] * (lists[h][i] if i < len(lists[h]) else 1.0) for h in sequential}
        norm = sum(step.values())
        sequential = {h: v / norm for h, v in step.items()}
    result = Result(value={"posterior": posterior, "evidence": evidence,
                           "most_probable": max(posterior, key=lambda h: (posterior[h], h))}, method="Bayes' rule")
    result.check("one piece of evidence at a time gives the same posterior",
                 all(abs(sequential[h] - posterior[h]) < 1e-9 for h in priors))
    return result.to_dict()


def _entropy(probabilities) -> float:
    return -sum(p * math.log2(p) for p in probabilities if p > 0)


def most_informative(priors: dict, tests: dict) -> dict:
    """The measurement whose outcome is expected to tell the hypotheses apart best: tests {name: {h: outcome}}
    (deterministic outcomes) or {name: {h: {outcome: probability}}}; the expected information gain in bits."""
    if not priors or abs(sum(priors.values()) - 1) > 1e-6:
        raise MathLabError("priors must add up to 1")
    gains, checks = {}, []
    for name, table in tests.items():
        if set(table) != set(priors):
            raise MathLabError(f"test {name} must give an outcome for every hypothesis")
        rows = {h: (o if isinstance(o, dict) else {o: 1.0}) for h, o in table.items()}
        joint = {(h, o): priors[h] * p for h, row in rows.items() for o, p in row.items()}
        outcomes = {o for _h, o in joint}
        p_out = {o: sum(v for (_h, oo), v in joint.items() if oo == o) for o in outcomes}
        h_given_o = sum(p_out[o] * _entropy([joint.get((h, o), 0) / p_out[o] for h in priors])
                        for o in outcomes if p_out[o] > 0)
        o_given_h = sum(priors[h] * _entropy(rows[h].values()) for h in priors)
        gain, other = _entropy(priors.values()) - h_given_o, _entropy(p_out.values()) - o_given_h
        gains[name] = gain
        checks.append(abs(gain - other) < 1e-9 and -1e-12 <= gain <= _entropy(priors.values()) + 1e-12)
    best = max(gains, key=lambda n: (gains[n], n)) if gains else None
    result = Result(value={"gains_bits": gains, "best": best, "prior_entropy_bits": _entropy(priors.values())},
                    method="expected information gain")
    result.check("mutual information both ways (H(H) - H(H|O) = H(O) - H(O|H)), within 0 and the prior entropy",
                 all(checks), f"{len(checks)} tests")
    return result.to_dict()


# --------------------------------------------------------------------------- #
# State machines
# --------------------------------------------------------------------------- #

def state_machine(transitions: dict, start: str, targets: list[str] | None = None) -> dict:
    """transitions {state: {input: next_state}}: reachable and unreachable states, dead ends (no way out) and the
    shortest input sequence from start to each target (None when unreachable)."""
    states = set(transitions) | {s for row in transitions.values() for s in row.values()} | {start}
    paths: dict[str, list[str]] = {start: []}
    queue = deque([start])
    while queue:
        state = queue.popleft()
        for symbol, nxt in sorted((transitions.get(state) or {}).items()):
            if nxt not in paths:
                paths[nxt] = paths[state] + [symbol]
                queue.append(nxt)
    targets = list(targets or [])
    routes = {t: paths.get(t) for t in targets}
    result = Result(value={"reachable": sorted(paths), "unreachable": sorted(states - set(paths)),
                           "dead_ends": sorted(s for s in states if not transitions.get(s)), "routes": routes},
                    method="breadth-first search")

    def replay(sequence: list[str]) -> str | None:
        state = start
        for symbol in sequence:
            state = (transitions.get(state) or {}).get(symbol)
            if state is None:
                return None
        return state
    result.check("every route replayed from the start reaches its target",
                 all(replay(r) == t for t, r in routes.items() if r is not None), f"{len(routes)} targets")
    return result.to_dict()


# --------------------------------------------------------------------------- #
# Batches and bottlenecks
# --------------------------------------------------------------------------- #

EXACT_ITEMS = 12


def _exact_bins(sizes: list[float], capacity: float, upper: int) -> list[list[int]] | None:
    """The fewest bins (fewer than upper) by branch and bound over the items in decreasing order; None if none."""
    order = sorted(range(len(sizes)), key=lambda i: -sizes[i])
    best: list[list[int]] | None = None
    limit = upper

    def place(k: int, bins: list[list[int]], loads: list[float]) -> None:
        nonlocal best, limit
        if len(bins) >= limit:
            return
        if k == len(order):
            best, limit = [list(b) for b in bins], len(bins)
            return
        item, seen = order[k], set()
        for b in range(len(bins)):
            if loads[b] + sizes[item] <= capacity + 1e-12 and loads[b] not in seen:
                seen.add(loads[b])                      # two bins with the same load are the same choice
                bins[b].append(item)
                loads[b] += sizes[item]
                place(k + 1, bins, loads)
                loads[b] -= sizes[item]
                bins[b].pop()
        bins.append([item])
        loads.append(sizes[item])
        place(k + 1, bins, loads)
        bins.pop()
        loads.pop()

    place(0, [], [])
    return best


def bin_packing(sizes: list[float], capacity: float, labels: list[str] | None = None) -> dict:
    """Items of the given sizes into the fewest batches of at most `capacity` (bin packing). First-fit decreasing;
    the lower bound max(ceil(total / capacity), items above half the capacity); up to EXACT_ITEMS items the exact
    optimum by branch and bound. Unit sizes are plain bounded batches: ceil(n / capacity), in the input order."""
    n, cap = len(sizes), float(capacity)
    if cap <= 0 or any(s < 0 for s in sizes) or any(s > cap for s in sizes):
        raise MathLabError("sizes must be non-negative and none above the capacity, the capacity positive")
    labels = labels or [str(i) for i in range(n)]
    if len(labels) != n:
        raise MathLabError("one label per item")
    if all(s == 1 for s in sizes) and float(int(cap)) == cap:        # equal unit items: batches in the input order
        width = int(cap)
        packed = [list(range(i, min(i + width, n))) for i in range(0, n, width)]
        method = "bounded batches in the input order"
    else:
        packed, loads = [], []
        for i in sorted(range(n), key=lambda i: (-sizes[i], i)):
            spot = next((b for b, load in enumerate(loads) if load + sizes[i] <= cap + 1e-12), None)
            if spot is None:
                packed.append([i])
                loads.append(sizes[i])
            else:
                packed[spot].append(i)
                loads[spot] += sizes[i]
        method = "first-fit decreasing"
    bound = max(math.ceil(sum(sizes) / cap - 1e-12) if n else 0, sum(1 for s in sizes if s > cap / 2))
    exact = None
    if bound < len(packed) and n <= EXACT_ITEMS:
        exact = _exact_bins(list(sizes), cap, len(packed))
        if exact is not None:
            packed, method = exact, method + ", then exact branch and bound"
    proven = len(packed) == bound or n <= EXACT_ITEMS
    result = Result(value={"count": len(packed), "lower_bound": bound, "proven_optimal": proven,
                           "batches": [[labels[i] for i in b] for b in packed],
                           "loads": [sum(sizes[i] for i in b) for b in packed]}, method=method)
    result.check("every item in exactly one batch", sorted(i for b in packed for i in b) == list(range(n)))
    result.check("no batch above the capacity", all(sum(sizes[i] for i in b) <= cap + 1e-9 for b in packed))
    result.check("the count is not below the lower bound", len(packed) >= bound, f"bound {bound}")
    return result.to_dict()


def reuse_by_key(keys: list) -> dict:
    """Repeated keys read from ONE immutable snapshot: each distinct key fetched once (first-seen order) and the
    answers given back in the input order by index (valid only when equal keys always give equal answers)."""
    distinct: list = []
    where: dict = {}
    for key in keys:
        if key not in where:
            where[key] = len(distinct)
            distinct.append(key)
    index = [where[key] for key in keys]
    result = Result(value={"distinct": distinct, "fetches": len(distinct), "saved": len(keys) - len(distinct),
                           "index": index}, method="reuse by key")
    result.check("the input order rebuilt from the distinct keys", [distinct[i] for i in index] == list(keys))
    return result.to_dict()


def _bottleneck_tree_value(edges: list, source: str, target: str, maximise: bool) -> float | None:
    """The weakest (strongest) link on the source-target path of a maximum (minimum) spanning tree (Kruskal)."""
    parent: dict = {}

    def root(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    tree: dict = {}
    for u, v, w in sorted(edges, key=lambda e: -e[2] if maximise else e[2]):
        if root(u) != root(v):
            parent[root(u)] = root(v)
            tree.setdefault(u, []).append((v, w))
            tree.setdefault(v, []).append((u, w))
    stack, seen = [(source, None)], {source}
    while stack:
        node, value = stack.pop()
        if node == target:
            return value
        for nxt, w in tree.get(node, []):
            if nxt not in seen:
                seen.add(nxt)
                stack.append((nxt, w if value is None else (min(value, w) if maximise else max(value, w))))
    return None


def widest_path(edges: list, source: str, target: str, sense: str = "max") -> dict:
    """edges [[u, v, w], ...] undirected: sense "max" the route whose smallest w is largest (widest / bottleneck
    path: the heaviest load under the weakest bridge); "min" the route whose largest w is smallest (min-max)."""
    if sense not in ("max", "min"):
        raise MathLabError('sense is "max" (widest path) or "min" (min-max path)')
    maximise = sense == "max"
    graph: dict = {}
    for u, v, w in edges:
        graph.setdefault(u, []).append((v, float(w)))
        graph.setdefault(v, []).append((u, float(w)))
    if source not in graph or target not in graph:
        raise MathLabError("source and target must be on an edge")
    best = {source: math.inf if maximise else -math.inf}
    before: dict = {}
    heap = [(-best[source] if maximise else best[source], source)]
    done: set = set()
    while heap:
        _key, node = heapq.heappop(heap)
        if node in done:
            continue
        done.add(node)
        for nxt, w in graph[node]:
            value = min(best[node], w) if maximise else max(best[node], w)
            if nxt not in best or (value > best[nxt] if maximise else value < best[nxt]):
                best[nxt], before[nxt] = value, node
                heapq.heappush(heap, (-value if maximise else value, nxt))
    if target not in best:
        result = Result(value={"value": None, "path": None}, method="modified Dijkstra")
        result.check("no route: source and target are not connected", _bottleneck_tree_value(
            [(u, v, float(w)) for u, v, w in edges], source, target, maximise) is None)
        return result.to_dict()
    path = [target]
    while path[-1] != source:
        path.append(before[path[-1]])
    path.reverse()
    value = best[target]
    result = Result(value={"value": value, "path": path}, method="modified Dijkstra (bottleneck)")
    weights = {frozenset((u, v)): float(w) for u, v, w in edges}
    links = [weights[frozenset(pair)] for pair in zip(path, path[1:])]
    result.check("the path's weakest (strongest) link is the value", (min(links) if maximise else max(links)) == value)
    result.check("the same value on the spanning-tree path (Kruskal)", _bottleneck_tree_value(
        [(u, v, float(w)) for u, v, w in edges], source, target, maximise) == value)
    return result.to_dict()
