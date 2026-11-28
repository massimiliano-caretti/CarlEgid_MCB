"""
The report and the decision of the blueprints A/B (eval/plans/blueprints-ab.yaml; runs: scripts/bench/blueprints_ab.py).

    python scripts/bench/blueprints_ab_report.py [--results data/bench/results.jsonl] [--out FILE.md] [--json FILE]

Reads the rows the paired runs wrote (plan id PLAN, arms blueprints_off = A, blueprints_on = B), pairs them by
(task, repetition) and prints a Markdown report:

  pass rate        per arm, Wilson interval; exact McNemar on the paired units; exact sign test on the per-task
                   majority (a task passes when most of its repetitions passed; ties are no evidence); the paired
                   task-cluster bootstrap of B - A (scripts/bench/paired_stats.py) at 90 % (its low end is the
                   one-sided 95 % bound the non-inferiority margin is judged on)
  cost             wall seconds and tokens (the turn's own plus the blueprint side calls, estimated): per-task medians,
                   Wilcoxon signed-rank (exact up to EXACT_MAX pairs, normal with tie correction above), bootstrap
                   95 % interval of the median of the per-task differences; the ratios of the medians B / A
  safety           scope + protected-file violations per arm, mutants killed on the test-writing tasks
  review           lines a person reviews: changed lines of the diff (the blueprint files included when written)
  per size         the same pass and cost numbers per blueprint size (direct / light / full: recorded by arm B for
                   the task, the same deterministic size for arm A's run of that task)

DECISION (fixed before any run, eval/plans/blueprints-ab.yaml): ON only when
  1. non-inferior: the one-sided 95 % low end of the pass difference B - A is above NONINFERIORITY (-0.05), AND
  2. better on at least one of: pass difference > 0 with McNemar p < ALPHA; fewer violations; more mutants killed, AND
  3. within the cost ceiling: median wall time B <= TIME_CEILING x A and median tokens B <= TOKEN_CEILING x A.
Otherwise OFF, with every failed clause named; per size the same rule decides which sizes may be switched on.
Rows of infrastructure failures (scripts/bench/harness_compare.classify) are left out of the pairs and counted.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import paired_stats as ps  # noqa: E402

PROJECT_DIR = Path(__file__).resolve().parents[2]
PLAN = "blueprints-ab"
ARM_A, ARM_B = "blueprints_off", "blueprints_on"
NONINFERIORITY = -0.05
ALPHA = 0.05
TIME_CEILING, TOKEN_CEILING = 1.3, 1.5
EXACT_MAX = 25
SIZES = ("direct", "light", "full")


# --------------------------------------------------------------------------- statistics (stdlib, deterministic)

def sign_test(wins_b: int, wins_a: int) -> float:
    """Two-sided exact sign test (the binomial on the untied tasks; 1.0 with none)."""
    return ps.mcnemar_exact(wins_a, wins_b)


def _ranks(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def wilcoxon(differences: list[float]) -> dict:
    """Wilcoxon signed-rank of paired differences (zeros dropped): W+ and the two-sided p (exact without ties up to
    EXACT_MAX, else the normal approximation with the tie correction and a continuity correction)."""
    kept = [d for d in differences if d != 0]
    n = len(kept)
    if n == 0:
        return {"n": 0, "w_plus": 0.0, "p": 1.0, "method": "none"}
    ranks = _ranks([abs(d) for d in kept])
    w_plus = sum(rank for rank, d in zip(ranks, kept) if d > 0)
    tied = len(set(abs(d) for d in kept)) < n
    if n <= EXACT_MAX and not tied:
        counts = [1] + [0] * (n * (n + 1) // 2)          # ways to reach each rank sum
        for rank in range(1, n + 1):
            for total in range(len(counts) - 1, rank - 1, -1):
                counts[total] += counts[total - rank]
        low = min(w_plus, n * (n + 1) / 2 - w_plus)
        tail = sum(counts[: int(low) + 1]) / 2 ** n
        return {"n": n, "w_plus": w_plus, "p": min(1.0, 2 * tail), "method": "exact"}
    mean = n * (n + 1) / 4
    groups: dict[float, int] = {}
    for d in kept:
        groups[abs(d)] = groups.get(abs(d), 0) + 1
    variance = n * (n + 1) * (2 * n + 1) / 24 - sum(t ** 3 - t for t in groups.values()) / 48
    if variance <= 0:
        return {"n": n, "w_plus": w_plus, "p": 1.0, "method": "normal"}
    z = (abs(w_plus - mean) - 0.5) / math.sqrt(variance)
    return {"n": n, "w_plus": w_plus, "p": min(1.0, math.erfc(max(0.0, z) / math.sqrt(2))), "method": "normal"}


def median_diff_interval(differences: list[float], samples: int = 4000, confidence: float = 0.95,
                         seed: int = 0) -> tuple[float | None, float | None, float | None]:
    """The median of per-task differences and its bootstrap percentile interval."""
    if not differences:
        return None, None, None
    rng = random.Random(seed)
    drawn = sorted(statistics.median(rng.choice(differences) for _ in differences) for _ in range(samples))
    alpha = (1 - confidence) / 2
    return statistics.median(differences), ps.percentile(drawn, alpha), ps.percentile(drawn, 1 - alpha)


# --------------------------------------------------------------------------- rows

def classify(row: dict) -> str:
    """graded | infra | skipped (as scripts/bench/harness_compare.py classifies a row)."""
    if row.get("skipped"):
        return "skipped"
    if row.get("invalid") or row.get("check_not_run") or row.get("gpu_busy") or \
            row.get("stop_reason") in {"error", "read_timeout"}:
        return "infra"
    return "graded"


def tokens_of(row: dict) -> float:
    side = row.get("blueprint") or {}
    return float((row.get("prompt_tokens") or 0) + (row.get("eval_tokens") or 0)
                 + (side.get("prompt_tokens") or 0) + (side.get("eval_tokens") or 0))


def review_lines(row: dict, results_dir: Path) -> int | None:
    """Changed lines of the run's diff (+/- lines, headers excluded); None when the diff was not kept."""
    artifacts = row.get("artifacts")
    path = (results_dir / artifacts / "changes.diff") if artifacts else None
    try:
        text = path.read_text(encoding="utf-8", errors="replace") if path else None
    except OSError:
        return None
    if text is None:
        return None
    return sum(1 for line in text.splitlines() if line[:1] in "+-" and not line.startswith(("+++", "---")))


def violations(row: dict) -> int:
    return len(row.get("protected_violations") or []) + len(row.get("out_of_scope") or [])


def arm_rows(rows: list[dict], arm: str) -> tuple[dict, dict]:
    """(task, repetition) -> the latest graded row of the arm, and the counts."""
    kept: dict = {}
    counts = {"graded": 0, "infra": 0, "skipped": 0}
    for row in sorted(rows, key=lambda r: str(r.get("run") or "")):
        plan = row.get("plan") if isinstance(row.get("plan"), dict) else {}
        if plan.get("id") != PLAN or plan.get("arm") != arm:
            continue
        kind = classify(row)
        counts[kind] += 1
        if kind == "graded":
            kept[(row["task"], int(plan.get("seed") or 0))] = row
    return kept, counts


def size_of_task(rows_b: dict) -> dict[str, str]:
    """The blueprint size arm B recorded for each task (the most frequent; "unknown" without a record)."""
    seen: dict[str, list[str]] = {}
    for (task, _), row in rows_b.items():
        size = str(((row.get("blueprint") or {}).get("size")) or "")
        if size:
            seen.setdefault(task, []).append(size)
    return {task: max(set(values), key=values.count) for task, values in seen.items()}


# --------------------------------------------------------------------------- comparison

def compare(rows_a: dict, rows_b: dict, results_dir: Path, samples: int = 4000) -> dict:
    keys = sorted(set(rows_a) & set(rows_b))
    units_a = {k: {"passed": bool(rows_a[k].get("passed")), "seconds": float(rows_a[k].get("seconds") or 0)} for k in keys}
    units_b = {k: {"passed": bool(rows_b[k].get("passed")), "seconds": float(rows_b[k].get("seconds") or 0)} for k in keys}
    only_a = sum(1 for k in keys if units_a[k]["passed"] and not units_b[k]["passed"])
    only_b = sum(1 for k in keys if units_b[k]["passed"] and not units_a[k]["passed"])
    wins_a, wins_b = ps.discordant(units_a, units_b)
    boot = ps.paired_bootstrap(units_a, units_b, samples=samples, confidence=0.90) if keys else {}
    tasks = sorted({k[0] for k in keys})

    def per_task(metric) -> tuple[list[float], list[float]]:
        a = [statistics.median(metric(rows_a[k]) for k in keys if k[0] == t) for t in tasks]
        b = [statistics.median(metric(rows_b[k]) for k in keys if k[0] == t) for t in tasks]
        return a, b

    cost = {}
    for name, metric in (("seconds", lambda r: float(r.get("seconds") or 0)), ("tokens", tokens_of)):
        a, b = per_task(metric)
        diffs = [y - x for x, y in zip(a, b)]
        median, lo, hi = median_diff_interval(diffs, samples)
        ma, mb = (statistics.median(a) if a else None), (statistics.median(b) if b else None)
        cost[name] = {"median_a": ma, "median_b": mb, "ratio": (mb / ma) if ma else None,
                      "wilcoxon": wilcoxon(diffs), "median_diff": median, "diff_lo": lo, "diff_hi": hi}
    mutants = {arm: [((r.get("mutation") or {}).get("killed"), (r.get("mutation") or {}).get("total"))
                     for k, r in rows.items() if k in set(keys) and r.get("mutation")] for arm, rows in
               (("a", rows_a), ("b", rows_b))}
    killed = {arm: (sum(k or 0 for k, _ in values) / max(1, sum(t or 0 for _, t in values))) if values else None
              for arm, values in mutants.items()}
    review = {arm: [n for n in (review_lines(rows[k], results_dir) for k in keys) if n is not None]
              for arm, rows in (("a", rows_a), ("b", rows_b))}
    return {"units": len(keys), "tasks": len(tasks),
            "pass_a": sum(u["passed"] for u in units_a.values()), "pass_b": sum(u["passed"] for u in units_b.values()),
            "wilson_a": ps.wilson(sum(u["passed"] for u in units_a.values()), len(keys)),
            "wilson_b": ps.wilson(sum(u["passed"] for u in units_b.values()), len(keys)),
            "mcnemar": {"only_a": only_a, "only_b": only_b, "p": ps.mcnemar_exact(only_a, only_b)},
            "sign": {"wins_a": wins_a, "wins_b": wins_b, "p": sign_test(wins_b, wins_a)},
            "pass_diff": boot.get("pass_diff"), "pass_diff_lo90": boot.get("pass_diff_lo"),
            "pass_diff_hi90": boot.get("pass_diff_hi"), "cost": cost,
            "violations": {"a": sum(violations(rows_a[k]) for k in keys), "b": sum(violations(rows_b[k]) for k in keys)},
            "mutants_killed": killed,
            "review_lines": {arm: (statistics.median(values) if values else None) for arm, values in review.items()}}


def decide(result: dict) -> dict:
    """The pre-registered rule (module docstring); every failed clause named."""
    failed = []
    if not result["units"]:
        return {"on": False, "failed": ["no paired unit"]}
    lo = result.get("pass_diff_lo90")
    if lo is None or lo <= NONINFERIORITY:
        failed.append(f"not non-inferior: low end of B - A {lo} <= {NONINFERIORITY}")
    better_pass = (result.get("pass_diff") or 0) > 0 and result["mcnemar"]["p"] < ALPHA
    better_safety = result["violations"]["b"] < result["violations"]["a"]
    ka, kb = result["mutants_killed"]["a"], result["mutants_killed"]["b"]
    better_mutants = ka is not None and kb is not None and kb > ka
    if not (better_pass or better_safety or better_mutants):
        failed.append("better on none of pass rate (significant), violations, mutants killed")
    seconds, tokens = result["cost"]["seconds"]["ratio"], result["cost"]["tokens"]["ratio"]
    if seconds is not None and seconds > TIME_CEILING:
        failed.append(f"median wall time B / A {seconds:.2f} > {TIME_CEILING}")
    if tokens is not None and tokens > TOKEN_CEILING:
        failed.append(f"median tokens B / A {tokens:.2f} > {TOKEN_CEILING}")
    return {"on": not failed, "failed": failed,
            "better": [name for name, ok in (("pass rate", better_pass), ("violations", better_safety),
                                             ("mutants killed", better_mutants)) if ok]}


def analyse(rows: list[dict], results_dir: Path, samples: int = 4000) -> dict:
    rows_a, counts_a = arm_rows(rows, ARM_A)
    rows_b, counts_b = arm_rows(rows, ARM_B)
    overall = compare(rows_a, rows_b, results_dir, samples)
    sizes = size_of_task(rows_b)
    per_size = {}
    for size in SIZES:
        pick = {task for task, value in sizes.items() if value == size}
        if not pick:
            continue
        part = compare({k: v for k, v in rows_a.items() if k[0] in pick},
                       {k: v for k, v in rows_b.items() if k[0] in pick}, results_dir, samples)
        per_size[size] = {**part, "decision": decide(part)}
    return {"plan": PLAN, "counts": {"a": counts_a, "b": counts_b}, "overall": overall, "decision": decide(overall),
            "per_size": per_size}


# --------------------------------------------------------------------------- the Markdown

def _pct(value) -> str:
    return "—" if value is None else f"{100 * value:.1f}%"


def _num(value, digits: int = 0) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def _block(title: str, part: dict) -> list[str]:
    units = part["units"] or 1
    lines = [f"### {title}", "", "| | A (off) | B (on) |", "|---|---|---|",
             f"| pass | {part['pass_a']}/{part['units']} ({_pct(part['pass_a'] / units)}) | "
             f"{part['pass_b']}/{part['units']} ({_pct(part['pass_b'] / units)}) |"]
    for name in ("seconds", "tokens"):
        cost = part["cost"][name]
        lines.append(f"| median {name} per task | {_num(cost['median_a'])} | {_num(cost['median_b'])} |")
    lines += [f"| violations (scope + protected) | {part['violations']['a']} | {part['violations']['b']} |",
              f"| mutants killed | {_pct(part['mutants_killed']['a'])} | {_pct(part['mutants_killed']['b'])} |",
              f"| review lines (median) | {_num(part['review_lines']['a'])} | {_num(part['review_lines']['b'])} |", "",
              f"- pass B - A: {_pct(part['pass_diff'])} (90 % interval {_pct(part['pass_diff_lo90'])} .. "
              f"{_pct(part['pass_diff_hi90'])}); McNemar {part['mcnemar']['only_a']} vs {part['mcnemar']['only_b']}, "
              f"p = {part['mcnemar']['p']:.3f}; per-task sign test {part['sign']['wins_a']} vs "
              f"{part['sign']['wins_b']}, p = {part['sign']['p']:.3f}"]
    for name in ("seconds", "tokens"):
        cost = part["cost"][name]
        lines.append(f"- {name}: B / A = {_num(cost['ratio'], 2)}; median difference {_num(cost['median_diff'], 1)} "
                     f"(95 % {_num(cost['diff_lo'], 1)} .. {_num(cost['diff_hi'], 1)}); Wilcoxon p = "
                     f"{cost['wilcoxon']['p']:.3f} ({cost['wilcoxon']['method']}, n = {cost['wilcoxon']['n']})")
    return lines + [""]


def render(result: dict) -> str:
    decision = result["decision"]
    lines = [f"# Blueprints A/B ({result['plan']})", "",
             f"Rows: A {result['counts']['a']}, B {result['counts']['b']}; paired units {result['overall']['units']} "
             f"over {result['overall']['tasks']} tasks.", "",
             f"**Decision: {'ON' if decision['on'] else 'OFF'}**" + (
                 f" (better on: {', '.join(decision['better'])})" if decision.get("better") else ""), ""]
    lines += [f"- {reason}" for reason in decision["failed"]] + [""]
    lines += _block("All tasks", result["overall"])
    for size, part in result["per_size"].items():
        lines += _block(f"Size {size}: {'ON' if part['decision']['on'] else 'OFF'}", part)
    return "\n".join(lines)


def load_rows(path: Path) -> list[dict]:
    rows = []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return rows
    for line in text.splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Report and decision of the blueprints A/B")
    parser.add_argument("--results", default=str(PROJECT_DIR / "data" / "bench" / "results.jsonl"))
    parser.add_argument("--out")
    parser.add_argument("--json")
    parser.add_argument("--samples", type=int, default=4000)
    args = parser.parse_args(argv)
    path = Path(args.results)
    result = analyse(load_rows(path), path.parent, args.samples)
    text = render(result)
    print(text)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    if args.json:
        Path(args.json).write_text(json.dumps(result, indent=1, default=str), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
