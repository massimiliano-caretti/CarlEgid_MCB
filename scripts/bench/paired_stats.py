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
  mcnemar_power(...)      power of the task-level exact McNemar test (Holm over `comparisons` pairs) for N tasks x
                          seeds under an explicit model (below); min_detectable_difference(...) the smallest pass-rate
                          difference it detects with the wanted power; interval_half_width / equivalence_margin
                          the pass-difference interval's expected width and the margin it rules out; power_table /
                          chosen_size those numbers per tasks x seeds (harness_compare.py power)
  repeat_spread(rows)     T2: the spread between repeats of the same tasks (pass share, flaky tasks, time range)
  noise_margins(...)      the pass-rate margin and the time thresholds that spread implies for an A/B on the same
                          tasks (CLI: python scripts/bench/paired_stats.py spread --results F --label L ...)

Power model (exact, no simulation). Each task has a true outcome per arm: both pass with probability base - harm,
only b passes with delta + harm, only a passes with harm, neither the rest (so the arms' pass rates are base and
base + delta). Each seed shows the true outcome, flipped with probability `flip` (a run that fails a task it
usually solves, or the reverse), independently. As in discordant(), a task passes when most of its seeds passed and a
tie (an even number of seeds split evenly) is no evidence. The test rejects when b-only > a-only and
comparisons x p < alpha: Holm's first, strictest step (a conservative bound for every pair). The report also needs
the bootstrap interval to exclude 0, so the real protocol detects slightly less: these numbers are a floor.

A unit is (task, seed) with {"passed": bool, "seconds": float}; an arm's units are a dict keyed by that pair.
"""

from __future__ import annotations

import argparse
import json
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


def seed_flip(units: Units) -> tuple[float | None, int]:
    """(estimated flip, tasks used): the power model's chance that a seed shows the other outcome, from how often two
    seeds of the same task disagree (expected 2 f (1 - f) when the task's true outcome is fixed); None without a
    task of two or more seeds. Feeds `harness_compare.py power --flip` after a first run."""
    by_task: dict[str, list[bool]] = {}
    for (task, _), unit in units.items():
        by_task.setdefault(task, []).append(bool(unit["passed"]))
    rates = []
    for outcomes in by_task.values():
        n = len(outcomes)
        if n >= 2:
            passed = sum(outcomes)
            rates.append(passed * (n - passed) / (n * (n - 1) / 2))
    if not rates:
        return None, 0
    disagree = min(0.5, sum(rates) / len(rates))
    return round((1 - math.sqrt(1 - 2 * disagree)) / 2, 4), len(rates)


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


# --------------------------------------------------------------------------- #
# Power of the task-level McNemar test (module docstring: the model)
# --------------------------------------------------------------------------- #

def _log_comb(n: int, k: int) -> float:
    return math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)


def _binom_pmf(n: int, k: int, p: float) -> float:
    if p <= 0.0:
        return 1.0 if k == 0 else 0.0
    if p >= 1.0:
        return 1.0 if k == n else 0.0
    return math.exp(_log_comb(n, k) + k * math.log(p) + (n - k) * math.log(1 - p))


def seed_outcome(seeds: int, flip: float, true_pass: bool) -> tuple[float, float, float]:
    """(observed pass, tie, observed fail) of a task over `seeds` runs, each showing the true outcome flipped with
    probability `flip`; pass = most seeds passed (discordant())."""
    p = 1.0 - flip if true_pass else flip
    passed = sum(_binom_pmf(seeds, k, p) for k in range(seeds + 1) if 2 * k > seeds)
    tie = _binom_pmf(seeds, seeds // 2, p) if seeds % 2 == 0 else 0.0
    return passed, tie, max(0.0, 1.0 - passed - tie)


def discordant_probabilities(base: float, delta: float, seeds: int, flip: float, harm: float = 0.0) -> tuple[float, float]:
    """(P(a-only), P(b-only)) of one task under the power model (module docstring)."""
    cells = {(True, True): base - harm, (False, True): delta + harm, (True, False): harm,
             (False, False): 1.0 - base - delta - harm}
    if any(value < -1e-12 for value in cells.values()):
        raise ValueError("base, delta and harm give a negative share of tasks")
    observed = {truth: seed_outcome(seeds, flip, truth) for truth in (True, False)}
    only_a = only_b = 0.0
    for (true_a, true_b), share in cells.items():
        pass_a, _, fail_a = observed[true_a]
        pass_b, _, fail_b = observed[true_b]
        only_a += max(0.0, share) * pass_a * fail_b
        only_b += max(0.0, share) * fail_a * pass_b
    return only_a, only_b


def rejection_bounds(tasks: int, alpha: float, comparisons: int) -> dict[int, int]:
    """For d discordant tasks, the largest a-only count that still rejects (b-only = d - a-only larger); d absent =
    no split of d rejects."""
    bounds: dict[int, int] = {}
    for d in range(1, tasks + 1):
        best = -1
        for only_a in range(0, (d + 1) // 2):
            if comparisons * mcnemar_exact(only_a, d - only_a) < alpha:
                best = only_a
            else:
                break
        if best >= 0:
            bounds[d] = best
    return bounds


def min_discordant(tasks: int, alpha: float, comparisons: int) -> int | None:
    """The fewest discordant tasks (all one way) that can ever be significant; None = not with `tasks` tasks."""
    bounds = rejection_bounds(tasks, alpha, comparisons)
    return min(bounds) if bounds else None


def mcnemar_power(tasks: int, seeds: int, delta: float, base: float = 0.5, flip: float = 0.1, harm: float = 0.0,
                  alpha: float = 0.05, comparisons: int = 1, bounds: dict[int, int] | None = None) -> float:
    """Probability that the protocol's McNemar test calls b better (module docstring: the model)."""
    p_a, p_b = discordant_probabilities(base, delta, seeds, flip, harm)
    discord = p_a + p_b
    if discord <= 0:
        return 0.0
    share_a = p_a / discord
    bounds = rejection_bounds(tasks, alpha, comparisons) if bounds is None else bounds
    power = 0.0
    for d, best in bounds.items():
        weight = _binom_pmf(tasks, d, discord)
        if weight > 0:
            power += weight * sum(_binom_pmf(d, k, share_a) for k in range(best + 1))
    return min(1.0, power)


def min_detectable_difference(tasks: int, seeds: int, base: float = 0.5, flip: float = 0.1, harm: float = 0.0,
                              alpha: float = 0.05, comparisons: int = 1, power: float = 0.8,
                              step: float = 0.01) -> float | None:
    """The smallest pass-rate difference (a multiple of `step`) detected with at least `power`; None = none within
    the possible differences (up to 1 - base - harm)."""
    bounds = rejection_bounds(tasks, alpha, comparisons)
    if not bounds:
        return None
    top = 1.0 - base - harm
    steps = int(round(top / step))
    for index in range(1, steps + 1):
        delta = min(top, index * step)
        if mcnemar_power(tasks, seeds, delta, base, flip, harm, alpha, comparisons, bounds) >= power:
            return round(delta, 6)
    return None


def _task_difference_sd(seeds: int, base: float, flip: float, harm: float, delta: float) -> float:
    """Standard deviation of one task's pass difference b - a (averaged over its seeds) under the power model."""
    cells = {(True, True): base - harm, (False, True): delta + harm, (True, False): harm,
             (False, False): 1.0 - base - delta - harm}
    rate = {True: 1.0 - flip, False: flip}
    mean = sum(share * (rate[b] - rate[a]) for (a, b), share in cells.items())
    second = 0.0
    for (a, b), share in cells.items():
        expected = rate[b] - rate[a]
        within = (rate[a] * (1 - rate[a]) + rate[b] * (1 - rate[b])) / seeds
        second += share * (within + expected * expected)
    return math.sqrt(max(0.0, second - mean * mean))


def interval_half_width(tasks: int, seeds: int, base: float = 0.5, flip: float = 0.1, harm: float = 0.0,
                        delta: float = 0.0, confidence: float = 0.95) -> float:
    """Expected half-width of the pass-difference interval of paired_bootstrap() under the power model: the normal
    approximation z x sd(task difference) / sqrt(tasks), each task's difference averaged over its seeds."""
    from statistics import NormalDist

    z = NormalDist().inv_cdf(1 - (1 - confidence) / 2)
    return z * _task_difference_sd(seeds, base, flip, harm, delta) / math.sqrt(max(1, tasks))


def equivalence_margin(tasks: int, seeds: int, base: float = 0.5, flip: float = 0.1, harm: float = 0.0,
                       confidence: float = 0.95, power: float = 0.8) -> float:
    """The smallest margin m such that, with no true difference, the interval lies inside +-m (the report's
    'differences beyond +-m ruled out') with probability `power`: (z_confidence + z_power) x sd / sqrt(tasks), the
    estimate itself being normal around 0 (P(|estimate| <= m - half-width) = power)."""
    from statistics import NormalDist

    normal = NormalDist()
    z = normal.inv_cdf(1 - (1 - confidence) / 2) + normal.inv_cdf((1 + power) / 2)
    return z * _task_difference_sd(seeds, base, flip, harm, 0.0) / math.sqrt(max(1, tasks))


def power_table(tasks: list[int], seeds: list[int], comparisons: int, alpha: float = 0.05, power: float = 0.8,
                base: float = 0.5, flip: float = 0.1, harm: float = 0.0) -> list[dict]:
    """Per (tasks, seeds): the minimum detectable pass-rate difference of the report's McNemar test (None = none),
    the fewest discordant tasks (all one way) it needs, the expected half-width of the pass-difference interval at the
    report's decision confidence (Bonferroni over the pairs) and the margin such a run rules out with `power` when
    the arms are truly equal."""
    level = 1 - alpha / max(1, comparisons)
    rows = []
    for n in tasks:
        floor = min_discordant(n, alpha, comparisons)
        for s in seeds:
            rows.append({"tasks": n, "seeds": s, "units": n * s, "min_discordant": floor,
                         "mde": min_detectable_difference(n, s, base, flip, harm, alpha, comparisons, power),
                         "half_width": round(interval_half_width(n, s, base, flip, harm, 0.0, level), 4),
                         "margin": round(equivalence_margin(n, s, base, flip, harm, level, power), 4)})
    return rows


def chosen_size(rows: list[dict], margin: float) -> dict | None:
    """The cheapest row (fewest units, then fewest tasks) that rules out differences beyond `margin`."""
    fitting = [r for r in rows if r["margin"] <= margin]
    return min(fitting, key=lambda r: (r["units"], r["tasks"])) if fitting else None


# --------------------------------------------------------------------------- #
# Repeat variance (T2): how much the same tasks move between repeats, and the margins it implies
# --------------------------------------------------------------------------- #

Z95 = 1.959964
MEDIAN_EFFICIENCY = math.sqrt(math.pi / 2)        # SD of a median of normal values / SD of their mean (large n)


def graded_row(row: dict) -> bool:
    """A row that measures the harness (as harness_compare.classify == "graded"): not skipped, not an infrastructure
    failure (invalid run, hidden tests not run, other GPU jobs, engine error, unanswered turn)."""
    return not (row.get("skipped") or row.get("invalid") or row.get("check_not_run") or row.get("gpu_busy")
                or row.get("stop_reason") in ("error", "read_timeout"))


def _sd(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    mean = sum(values) / len(values)
    return math.sqrt(sum((v - mean) ** 2 for v in values) / (len(values) - 1))


def _median(values: list[float]) -> float | None:
    return percentile(sorted(values), 0.5)


def repeat_spread(rows: list[dict]) -> dict:
    """
    The spread between repeats of the same tasks (run_coding_bench.py --repeat k; graded rows only, see graded_row).

    per task       attempts, passes, pass share, flaky (the attempts disagree), median / min / max seconds, the
                   relative half-range (max - min) / 2 / median and the SD of log seconds
    pooled         tasks with >= 2 attempts; flaky tasks; the pass rate of each repeat position (repeat 1, 2, 3 over
                   all tasks) and its range; the within-task pass variance sum_t p(1-p) k/(k-1); the pooled within-task
                   SD of log seconds (log_sigma); the median within-task time range in seconds
    """
    by_task: dict[str, list[dict]] = {}
    for row in rows:
        if graded_row(row):
            by_task.setdefault(str(row.get("task")), []).append(row)
    tasks: dict[str, dict] = {}
    pass_var, log_ss, log_df, ranges = 0.0, 0.0, 0, []
    positions: dict[int, list[bool]] = {}
    for task, attempts in sorted(by_task.items()):
        k = len(attempts)
        passes = sum(1 for a in attempts if a.get("passed"))
        seconds = [float(a["seconds"]) for a in attempts if (a.get("seconds") or 0) > 0]
        logs = [math.log(s) for s in seconds]
        median = _median(seconds)
        tasks[task] = {
            "attempts": k, "passes": passes, "pass_share": round(passes / k, 3), "flaky": 0 < passes < k,
            "category": attempts[-1].get("category") or attempts[-1].get("suite"),
            "median_s": median, "min_s": min(seconds) if seconds else None, "max_s": max(seconds) if seconds else None,
            "half_range": round((max(seconds) - min(seconds)) / 2 / median, 3) if len(seconds) > 1 and median else None,
            "log_sd": _sd(logs)}
        for index, attempt in enumerate(attempts, 1):
            positions.setdefault(int(attempt.get("repeat") or index), []).append(bool(attempt.get("passed")))
        if k >= 2:
            share = passes / k
            pass_var += share * (1 - share) * k / (k - 1)
        if len(logs) >= 2:
            log_ss += (tasks[task]["log_sd"] or 0.0) ** 2 * (len(logs) - 1)
            log_df += len(logs) - 1
            ranges.append(max(seconds) - min(seconds))
    rates = {r: sum(v) / len(v) for r, v in sorted(positions.items()) if v}
    return {"tasks": tasks, "task_count": len(tasks),
            "repeated_tasks": sum(1 for t in tasks.values() if t["attempts"] >= 2),
            "attempts": sum(t["attempts"] for t in tasks.values()),
            "flaky_tasks": sorted(name for name, t in tasks.items() if t["flaky"]),
            "repeat_pass_rates": {r: round(v, 3) for r, v in rates.items()},
            "repeat_pass_range": round(max(rates.values()) - min(rates.values()), 3) if len(rates) > 1 else None,
            "pass_variance_sum": round(pass_var, 4), "log_sigma": math.sqrt(log_ss / log_df) if log_df else None,
            "median_range_s": _median(ranges)}


def noise_margins(spread: dict, attempts_per_arm: int = 1) -> dict:
    """
    What a difference must exceed to be more than repeat noise, for an A/B on the SAME tasks with attempts_per_arm
    attempts per task in each arm (both arms as noisy as this run; a lower bound: a real change can add variance):

      pass_points       1.96 x SD of the difference of the two arms' pass rates = 1.96 sqrt(2 V / m) / N
                        (V = pass_variance_sum, N = repeated tasks): harness_compare.py report --margin
      task_regression_pct / task_investigate_pct
                        one task's median seconds slower by more than 1.96 / 1 SD of the log ratio of two medians of m
                        attempts (log_sigma sqrt(2/m), x sqrt(pi/2) for a median of m > 1):
                        run_coding_bench.py --regression-pct / --investigate-pct
      run_time_ratio    the whole run's geometric-mean time ratio outside exp(+-1.96 log_sigma sqrt(2/m) / sqrt(N))
      time_floor_s      the median within-task time range: run_coding_bench.py --time-floor-s
    """
    m = max(1, int(attempts_per_arm))
    n = spread.get("repeated_tasks") or 0
    sigma = spread.get("log_sigma")
    out: dict = {"attempts_per_arm": m, "tasks": n,
                 "pass_points": round(Z95 * math.sqrt(2 * spread["pass_variance_sum"] / m) / n, 3) if n else None,
                 "task_regression_pct": None, "task_investigate_pct": None, "run_time_ratio": None,
                 "time_floor_s": round(spread["median_range_s"]) if spread.get("median_range_s") is not None else None}
    if sigma is not None:
        task_sd = sigma * math.sqrt(2 / m) * (MEDIAN_EFFICIENCY if m > 1 else 1.0)
        out["task_regression_pct"] = round((math.exp(Z95 * task_sd) - 1) * 100, 1)
        out["task_investigate_pct"] = round((math.exp(task_sd) - 1) * 100, 1)
        out["run_time_ratio"] = round(math.exp(Z95 * sigma * math.sqrt(2 / m) / math.sqrt(n)), 3) if n else None
    return out


def format_spread(blocks: dict[str, dict], margins: dict[str, list[dict]], title: str) -> str:
    """Markdown of repeat_spread / noise_margins per block (a suite, or ALL)."""
    def num(value, digits: int = 0, suffix: str = "") -> str:
        return "-" if value is None else f"{value:.{digits}f}{suffix}"

    def pct(value, digits: int = 0, suffix: str = "") -> str:
        return "-" if value is None else f"{value * 100:.{digits}f}{suffix}"

    lines = [f"# {title}", ""]
    for name, spread in blocks.items():
        per_repeat = ", ".join(f"r{r} {v * 100:.0f}%" for r, v in spread["repeat_pass_rates"].items()) or "-"
        lines += [f"## {name}", "",
                  f"{spread['task_count']} task(s), {spread['attempts']} graded attempt(s), {spread['repeated_tasks']} "
                  f"repeated; flaky: {len(spread['flaky_tasks'])} ({', '.join(spread['flaky_tasks']) or 'none'}).",
                  f"Pass rate of each repeat: {per_repeat} (range {pct(spread['repeat_pass_range'], 0, ' points')}); "
                  f"within-task SD of log seconds {num(spread['log_sigma'], 3)}; median time range "
                  f"{num(spread['median_range_s'], 0, ' s')}.", "",
                  "| task | category | passed | median s | min s | max s | half-range |",
                  "|---|---|---:|---:|---:|---:|---:|"]
        for task, item in spread["tasks"].items():
            lines.append(f"| {task} | {item['category'] or '-'} | {item['passes']}/{item['attempts']}"
                         f"{' flaky' if item['flaky'] else ''} | {num(item['median_s'])} | {num(item['min_s'])} | "
                         f"{num(item['max_s'])} | {pct(item['half_range'], 0, '%')} |")
        lines += ["", "| attempts per arm | pass margin (points) | task regression % | task investigate % | "
                      "run time ratio | time floor s |", "|---:|---:|---:|---:|---:|---:|"]
        for margin in margins[name]:
            lines.append(f"| {margin['attempts_per_arm']} | {pct(margin['pass_points'], 1)} | "
                         f"{num(margin['task_regression_pct'], 1)} | {num(margin['task_investigate_pct'], 1)} | "
                         f"{num(margin['run_time_ratio'], 3)} | {num(margin['time_floor_s'])} |")
        lines.append("")
    return "\n".join(lines)


def _read_jsonl(path: str) -> list[dict]:
    rows = []
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return rows


def _latest_rows(rows: list[dict], label: str) -> list[dict]:
    runs = [str(r.get("run")) for r in rows if r.get("label") == label and r.get("run")]
    return [r for r in rows if r.get("label") == label and str(r.get("run")) == max(runs)] if runs else []


def main(argv: list[str] | None = None) -> int:
    """spread: the repeat variance of the latest run of each --label, per suite and ALL, with its margins."""
    parser = argparse.ArgumentParser(description="Repeat variance of coding-bench runs and the margins it implies")
    sub = parser.add_subparsers(dest="command", required=True)
    spread_cmd = sub.add_parser("spread", help="per-task pass and time spread between repeats (T2)")
    spread_cmd.add_argument("--results", required=True,
                            help="results.jsonl of the runs (e.g. <staging>/bench/results.jsonl)")
    spread_cmd.add_argument("--label", action="append", required=True,
                            help="label of a run made with --repeat k (repeatable: its latest run)")
    spread_cmd.add_argument("--attempts", type=int, action="append",
                            help="attempts per task in each arm of the A/B the margins are for (repeatable; default 1, 3)")
    spread_cmd.add_argument("--out", help="write the Markdown here (default: stdout)")
    spread_cmd.add_argument("--json", metavar="FILE", help="also write the numbers as JSON")
    args = parser.parse_args(argv)
    rows = _read_jsonl(args.results)
    chosen: list[dict] = []
    for label in args.label:
        found = _latest_rows(rows, label)
        if not found:
            print(f"No run with label '{label}' in {args.results}")
            return 2
        chosen.extend(found)
    suites: dict[str, list[dict]] = {}
    for row in chosen:
        suites.setdefault(str(row.get("suite") or "v1"), []).append(row)
    blocks = {f"suite {name}": repeat_spread(items) for name, items in sorted(suites.items())}
    if len(suites) > 1:
        blocks["ALL"] = repeat_spread(chosen)
    margins = {name: [noise_margins(spread, m) for m in (args.attempts or [1, 3])] for name, spread in blocks.items()}
    runs = sorted({f"{r.get('label')} ({r.get('run')})" for r in chosen})
    report = format_spread(blocks, margins, f"Repeat variance: {', '.join(runs)}")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(report)
        print(f"Report written to {args.out}")
    else:
        print(report)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as handle:
            json.dump({"runs": runs, "blocks": blocks, "margins": margins}, handle, indent=1)
    return 0 if any(block["repeated_tasks"] for block in blocks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
