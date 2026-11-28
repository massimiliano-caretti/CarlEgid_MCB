"""
Game and decision theory: Nash equilibria of bimatrix games (pure and mixed, by support enumeration), zero-sum games
by linear programming, iterated elimination of dominated strategies, decision trees (expected value by rollback).

Checks: every equilibrium verified by the no-profitable-deviation condition; the value of a zero-sum game by the
minimax LP of BOTH players (the two values must coincide: the minimax theorem); decision trees by enumerating every
path with its probability.
"""

from __future__ import annotations

import itertools

from carlegid_math import operation
from carlegid_math.core import MathLabError, Result


def _matrices(args: dict):
    import numpy as np

    A = np.array(args.get("A") or args.get("row_payoffs"), dtype=float)
    B = np.array(args["B"], dtype=float) if args.get("B") is not None else -A
    if A.shape != B.shape or A.ndim != 2:
        raise MathLabError("A and B: payoff matrices of the same shape (rows = player 1's strategies)")
    return A, B


def _deviation_gain(A, B, x, y) -> float:
    return max(float((A @ y).max() - x @ A @ y), float((x @ B).max() - x @ B @ y))


@operation("games", "Nash equilibria of a two-player game (pure and mixed, support enumeration); each one checked "
                    "for profitable deviations")
def nash(args: dict, ctx) -> Result:
    """A (payoffs of the row player), B (payoffs of the column player; default -A, zero-sum)"""
    import numpy as np

    A, B = _matrices(args)
    m, n = A.shape
    equilibria = []
    for size in range(1, min(m, n) + 1):
        for rows in itertools.combinations(range(m), size):
            for cols in itertools.combinations(range(n), size):
                # column player's mix y makes the row player indifferent on `rows` (and vice versa)
                try:
                    My = np.vstack([A[np.ix_(rows, cols)] - A[rows[0], list(cols)], np.ones(size)])
                    y_s = np.linalg.lstsq(My, np.r_[np.zeros(size), 1], rcond=None)[0]
                    Mx = np.vstack([(B[np.ix_(rows, cols)] - B[list(rows), cols[0]][:, None]).T, np.ones(size)])
                    x_s = np.linalg.lstsq(Mx, np.r_[np.zeros(size), 1], rcond=None)[0]
                except np.linalg.LinAlgError:
                    continue
                if (x_s < -1e-12).any() or (y_s < -1e-12).any():
                    continue
                x, y = np.zeros(m), np.zeros(n)
                x[list(rows)], y[list(cols)] = x_s, y_s
                if abs(x.sum() - 1) > 1e-9 or abs(y.sum() - 1) > 1e-9:
                    continue
                if _deviation_gain(A, B, x, y) <= 1e-9 and not any(np.allclose(x, e[0]) and np.allclose(y, e[1])
                                                                    for e in equilibria):
                    equilibria.append((x.round(12), y.round(12)))
    data = {"equilibria": [{"row_mix": x.tolist(), "column_mix": y.tolist(), "row_payoff": float(x @ A @ y),
                            "column_payoff": float(x @ B @ y)} for x, y in equilibria]}
    result = Result(value=data, method="support enumeration")
    # Not a verification: the enumeration keeps only the candidates that pass this very test
    result.check("no player gains by deviating (the enumeration's own filter: not a second method)", None,
                 f"{len(equilibria)} equilibria")
    if len(equilibria) % 2 == 0 and equilibria:
        result.notes.append("an even number of equilibria: the game is degenerate (Wilson's oddness theorem holds for "
                            "nondegenerate games)")
    return result


@operation("games", "zero-sum game: value and optimal mixed strategies by linear programming for BOTH players; "
                    "checked by the minimax theorem")
def zero_sum(args: dict, ctx) -> Result:
    """A (payoffs to the row player)"""
    import numpy as np
    from scipy.optimize import linprog

    A = np.array(args.get("A"), dtype=float)
    m, n = A.shape
    shift = 1 - A.min()
    M = A + shift                               # positive payoffs: the classic LP transformation
    row = linprog(np.ones(m), A_ub=-M.T, b_ub=-np.ones(n), bounds=[(0, None)] * m, method="highs")
    col = linprog(-np.ones(n), A_ub=M, b_ub=np.ones(m), bounds=[(0, None)] * n, method="highs")
    v_row = 1 / row.fun - shift
    v_col = 1 / -col.fun - shift
    x = row.x / row.x.sum()
    y = col.x / col.x.sum()
    result = Result(value={"value": v_row, "row_strategy": x.tolist(), "column_strategy": y.tolist()},
                    method="linear programming (HiGHS)")
    result.check("minimax theorem: max-min (row LP) = min-max (column LP)", abs(v_row - v_col) < 1e-9, f"{v_col:.10g}")
    result.check("the strategies guarantee the value", float((x @ A).min()) >= v_row - 1e-9 and
                 float((A @ y).max()) <= v_row + 1e-9, "")
    return result


@operation("games", "iterated elimination of strictly dominated strategies (pure dominance)")
def dominance(args: dict, ctx) -> Result:
    """A, B"""
    A, B = _matrices(args)
    rows, cols = list(range(A.shape[0])), list(range(A.shape[1]))
    steps = []
    changed = True
    while changed:
        changed = False
        for r in list(rows):
            if any(all(A[o, c] > A[r, c] for c in cols) for o in rows if o != r):
                rows.remove(r)
                steps.append(f"row {r} strictly dominated: removed")
                changed = True
        for c in list(cols):
            if any(all(B[r, o] > B[r, c] for r in rows) for o in cols if o != c):
                cols.remove(c)
                steps.append(f"column {c} strictly dominated: removed")
                changed = True
    result = Result(value={"remaining_rows": rows, "remaining_columns": cols, "eliminations": steps},
                    method="iterated strict dominance")
    remaining_ok = all(not any(all(A[o, c] > A[r, c] for c in cols) for o in rows if o != r) for r in rows)
    result.check("no remaining row is strictly dominated", remaining_ok, "")
    return result


def _rollback(node: dict, path: list, paths: list, probability: float = 1.0) -> float:
    kind = node.get("type", "terminal")
    if kind == "terminal":
        paths.append((list(path), probability, float(node["value"])))
        return float(node["value"])
    children = node.get("children") or []
    if kind == "chance":
        total = sum(float(c["p"]) for c in children)
        if abs(total - 1) > 1e-9:
            raise MathLabError(f"chance node '{node.get('name', '')}': probabilities add up to {total}")
        return sum(float(c["p"]) * _rollback(c["node"], path + [c.get("label", "")], paths, probability * float(c["p"]))
                   for c in children)
    if kind == "decision":
        if not children:
            raise MathLabError(f"decision node '{node.get('name', '')}' has no options")
        labels = [str(c.get("label", i)) for i, c in enumerate(children)]   # unlabelled options are 0, 1, ...
        values = [_rollback(c["node"], path + [label], [], probability) for c, label in zip(children, labels)]
        best = max(range(len(children)), key=values.__getitem__)
        node["_choice"] = labels[best]
        _rollback(children[best]["node"], path + [labels[best]], paths, probability)
        return values[best]
    raise MathLabError(f"node type: decision, chance or terminal (got {kind})")


@operation("games", "decision tree: expected value by rollback and the optimal decisions; checked by enumerating "
                    "every path of the optimal policy")
def decision_tree(args: dict, ctx) -> Result:
    """tree: {"type": "decision", "children": [{"label": "...", "node": {...}}]} with chance nodes
    {"type": "chance", "children": [{"p": 0.3, "label": "...", "node": {...}}]} and terminals {"value": 100}"""
    tree = args.get("tree")
    if not isinstance(tree, dict):
        raise MathLabError("give the tree as nested decision / chance / terminal nodes")
    paths: list = []
    value = _rollback(tree, [], paths)
    choices = []

    def collect(node):
        if node.get("_choice"):
            choices.append({"decision": node.get("name", ""), "choose": node["_choice"]})
        for c in node.get("children") or []:
            collect(c["node"])

    collect(tree)
    result = Result(value={"expected_value": value, "optimal_choices": choices,
                           "paths": [{"path": p, "probability": pr, "value": v} for p, pr, v in paths[:50]]},
                    method="rollback (expectation at chance nodes, maximum at decision nodes)")
    enumerated = sum(pr * v for _p, pr, v in paths)
    result.check("sum over the optimal policy's paths of probability x value", abs(enumerated - value) < 1e-9,
                 f"{enumerated:.10g}")
    return result
