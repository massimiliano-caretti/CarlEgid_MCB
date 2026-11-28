"""
Paired statistics of a harness comparison (scripts/bench/harness_compare.py): stdlib only, deterministic (seeded).

  wilson(k, n)            Wilson score interval of a pass rate
  mcnemar_exact(b, c)     two-sided exact McNemar test (binomial on the discordant pairs b, c)
  holm(p_values)          Holm step-down adjusted p-values (several pairwise comparisons)
  paired_bootstrap(...)   two-level cluster bootstrap over the TASKS both arms ran (seeds of a task stay together:
                          several seeds of one task are not independent problems), for
                            pass_diff     difference of pass rates (b - a)
                            time_ratio    ratio of the geometric mean seconds of the paired units (b / a), every
                                          attempt counted, failures and timeouts included
                            cost_ratio    ratio of the cost per accepted solution (sum of seconds / passes) of b and a
  verdict_of(lo, hi, null) "b better" / "b worse" / "no significant difference" from an interval and its null value

A unit is (task, seed) with {"passed": bool, "seconds": float}; an arm's units are a dict keyed by that pair.
"""

from __future__ import annotations

import math
import random
from typing import Callable

Units = dict[tuple[str, int], dict]


def wilson(passes: int, total: int, z: float = 1.96) -> tuple[float | None, float | None]:
    if total <= 0:
        return None, None
    rate = passes / total
    denominator = 1 + z * z / total
    centre = (rate + z * z / (2 * total)) / denominator
    half = z * math.sqrt(rate * (1 - rate) / total + z * z / (4 * total * total)) / denominator
    return max(0.0, centre - half), min(1.0, centre + half)


def mcnemar_exact(b: int, c: int) -> float:
    """Two-sided exact p-value of b vs c discordant pairs (1.0 with no discordant pair)."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def holm(p_values: list[float]) -> list[float]:
    """Holm-adjusted p-values, in the input order."""
    order = sorted(range(len(p_values)), key=lambda i: p_values[i])
    adjusted, running = [0.0] * len(p_values), 0.0
    for rank, index in enumerate(order):
        running = max(running, min(1.0, (len(p_values) - rank) * p_values[index]))
        adjusted[index] = running
    return adjusted


def percentile(sorted_values: list[float], share: float) -> float | None:
    if not sorted_values:
        return None
    position = share * (len(sorted_values) - 1)
    low, high = math.floor(position), math.ceil(position)
    return sorted_values[low] + (sorted_values[high] - sorted_values[low]) * (position - low)


def _by_task(keys: list[tuple[str, int]]) -> dict[str, list[tuple[str, int]]]:
    table: dict[str, list[tuple[str, int]]] = {}
    for key in keys:
        table.setdefault(key[0], []).append(key)
    return table


def pass_diff(a: Units, b: Units, keys: list[tuple[str, int]]) -> float | None:
    if not keys:
        return None
    return sum(bool(b[k]["passed"]) - bool(a[k]["passed"]) for k in keys) / len(keys)


def time_ratio(a: Units, b: Units, keys: list[tuple[str, int]]) -> float | None:
    logs = [math.log(b[k]["seconds"] / a[k]["seconds"]) for k in keys
            if (a[k].get("seconds") or 0) > 0 and (b[k].get("seconds") or 0) > 0]
    return math.exp(sum(logs) / len(logs)) if logs else None


def cost_per_pass(units: Units, keys: list[tuple[str, int]]) -> float | None:
    """Sum of the seconds of every attempt / attempts that passed (None without a pass)."""
    passes = sum(1 for k in keys if units[k]["passed"])
    return sum(float(units[k].get("seconds") or 0.0) for k in keys) / passes if passes else None


def cost_ratio(a: Units, b: Units, keys: list[tuple[str, int]]) -> float | None:
    cost_a, cost_b = cost_per_pass(a, keys), cost_per_pass(b, keys)
    return cost_b / cost_a if cost_a and cost_b else None


STATISTICS: dict[str, Callable[[Units, Units, list], float | None]] = {
    "pass_diff": pass_diff, "time_ratio": time_ratio, "cost_ratio": cost_ratio}


def paired_bootstrap(a: Units, b: Units, samples: int = 4000, confidence: float = 0.95, seed: int = 0) -> dict:
    """Point estimates and percentile intervals of STATISTICS over the paired units (module docstring)."""
    keys = sorted(set(a) & set(b))
    tasks = _by_task(keys)
    names = sorted(tasks)
    result: dict = {"tasks": len(names), "units": len(keys), "confidence": confidence}
    for name, statistic in STATISTICS.items():
        result[name] = statistic(a, b, keys)
    if not names:
        return result
    rng = random.Random(seed)
    drawn: dict[str, list[float]] = {name: [] for name in STATISTICS}
    for _ in range(max(200, samples)):
        chosen: list[tuple[str, int]] = []
        for _task in names:
            units = tasks[rng.choice(names)]
            chosen.extend(rng.choice(units) for _ in units)       # seeds resampled within the task
        for name, statistic in STATISTICS.items():
            value = statistic(a, b, chosen)
            if value is not None:
                drawn[name].append(value)
    alpha = (1 - confidence) / 2
    for name, values in drawn.items():
        values.sort()
        result[f"{name}_lo"], result[f"{name}_hi"] = percentile(values, alpha), percentile(values, 1 - alpha)
    return result


def task_outcomes(units: Units, keys: list[tuple[str, int]]) -> dict[str, float]:
    """Pass share of each task over its seeds."""
    table: dict[str, list[bool]] = {}
    for key in keys:
        table.setdefault(key[0], []).append(bool(units[key]["passed"]))
    return {task: sum(values) / len(values) for task, values in table.items()}


def discordant(a: Units, b: Units) -> tuple[int, int]:
    """McNemar's b, c at the TASK level (a task passes when most of its seeds passed; a tie is not discordant)."""
    keys = sorted(set(a) & set(b))
    share_a, share_b = task_outcomes(a, keys), task_outcomes(b, keys)
    only_a = only_b = 0
    for task in share_a:
        pa, pb = share_a[task] > 0.5, share_b[task] > 0.5
        tie = share_a[task] == 0.5 or share_b[task] == 0.5
        if not tie and pa != pb:
            only_a, only_b = only_a + pa, only_b + pb
    return only_a, only_b


def verdict_of(lo: float | None, hi: float | None, null: float, better_above: bool = True) -> str:
    """'better' / 'worse' (for b against a) when the interval excludes `null`, else 'no significant difference'."""
    if lo is None or hi is None:
        return "not enough data"
    if lo > null:
        return "better" if better_above else "worse"
    if hi < null:
        return "worse" if better_above else "better"
    return "no significant difference"
