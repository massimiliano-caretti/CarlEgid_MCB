"""
The benchmark of one iteration: every graded run read back from its folder, then per configuration the pass rate, the
seconds and the tokens with mean, sample standard deviation, min and max, and the delta of the primary configuration
(with_skill) over the baseline (without_skill or old_skill). benchmark.json keeps the skill-creator's field names
(runs[].configuration, runs[].result.pass_rate, run_summary.<config>.<metric>.mean / stddev, run_summary.delta);
benchmark.md is the same for a person.

A run that recorded no seconds or no tokens is left out of that metric (null when no run has it) and said so in the
notes, with the observations that need no model: a statement passed (or failed) by every run of both configurations
does not tell them apart; a case whose pass rate spreads widely between repetitions is flaky.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from engine.core.ids import utc_now_iso
from engine.memory.skill_evals import workspace
from engine.memory.skill_evals.workspace import OLD, WITH, WITHOUT

PRIMARY = (WITH,)
BASELINES = (WITHOUT, OLD)
FLAKY_STDDEV = 0.3


def stats(values: list[float]) -> dict[str, float] | None:
    """mean, stddev (sample, n - 1; 0 for one value), min, max; None for no value."""
    if not values:
        return None
    mean = sum(values) / len(values)
    spread = math.sqrt(sum((v - mean) ** 2 for v in values) / (len(values) - 1)) if len(values) > 1 else 0.0
    return {"mean": round(mean, 4), "stddev": round(spread, 4), "min": round(min(values), 4),
            "max": round(max(values), 4)}


def _signed(value: float, digits: int) -> str:
    return f"{value:+.{digits}f}"


def collect(folder: Path, cases: list[str], configs: list[str]) -> list[dict]:
    """The graded runs of an iteration, in case, configuration, repetition order."""
    runs = []
    for case in cases:
        for config in configs:
            for number, run in enumerate(workspace.run_dirs(folder, case, config), 1):
                grading = workspace.read_json(run / "grading.json")
                if not isinstance(grading, dict):
                    continue
                timing = workspace.read_json(run / "timing.json", {}) or {}
                summary = grading.get("summary") or {}
                tokens = timing.get("total_tokens")
                runs.append({"eval_id": case, "eval_name": case, "configuration": config, "run_number": number,
                             "result": {"pass_rate": float(summary.get("pass_rate") or 0.0),
                                        "passed": int(summary.get("passed") or 0),
                                        "failed": int(summary.get("failed") or 0),
                                        "total": int(summary.get("total") or 0),
                                        "time_seconds": timing.get("total_duration_seconds"),
                                        "tokens": tokens if isinstance(tokens, (int, float)) and tokens > 0 else None,
                                        "tool_calls": timing.get("tool_calls"),
                                        "errors": 1 if timing.get("status") not in (None, "finished") else 0},
                             "expectations": grading.get("expectations") or [],
                             "notes": [n for n in [timing.get("error") or ""] if n]})
    return runs


def summarize(runs: list[dict], configs: list[str]) -> tuple[dict, list[str]]:
    """(run_summary, notes) over the runs."""
    summary: dict[str, Any] = {}
    notes: list[str] = []
    for config in configs:
        mine = [run for run in runs if run["configuration"] == config]
        if not mine:
            continue
        times = [float(r["result"]["time_seconds"]) for r in mine if isinstance(r["result"]["time_seconds"], (int, float))]
        tokens = [float(r["result"]["tokens"]) for r in mine if isinstance(r["result"]["tokens"], (int, float))]
        summary[config] = {"pass_rate": stats([r["result"]["pass_rate"] for r in mine]),
                           "time_seconds": stats(times), "tokens": stats(tokens), "runs": len(mine)}
        for label, found in (("time", times), ("token count", tokens)):
            if len(found) < len(mine):
                notes.append(f"{config}: {len(mine) - len(found)} of {len(mine)} runs recorded no {label}")
    present = [config for config in configs if config in summary]
    primary = next((c for c in present if c in PRIMARY), None)
    baseline = next((c for c in present if c in BASELINES), None)
    delta: dict[str, str | None] = {"pass_rate": None, "time_seconds": None, "tokens": None}
    if primary and baseline:
        for metric, digits in (("pass_rate", 2), ("time_seconds", 1), ("tokens", 0)):
            a, b = summary[primary][metric], summary[baseline][metric]
            if a is not None and b is not None:
                delta[metric] = _signed(a["mean"] - b["mean"], digits)
        delta["of"] = f"{primary} - {baseline}"
    summary["delta"] = delta
    return summary, notes + _observations(runs, configs)


def _observations(runs: list[dict], configs: list[str]) -> list[str]:
    notes = []
    verdicts: dict[str, list[bool]] = {}
    for run in runs:
        for row in run["expectations"]:
            verdicts.setdefault(f"{run['eval_id']}: {row.get('text', '')}", []).append(bool(row.get("passed")))
    if len({run["configuration"] for run in runs}) > 1:
        for key, found in verdicts.items():
            if len(found) > 1 and len(set(found)) == 1:
                state = "passes" if found[0] else "fails"
                notes.append(f"'{key[:120]}' {state} in every run of every configuration: it does not tell them apart")
    for case in sorted({run["eval_id"] for run in runs}):
        for config in configs:
            rates = [r["result"]["pass_rate"] for r in runs if r["eval_id"] == case and r["configuration"] == config]
            found = stats(rates)
            if found and len(rates) > 1 and found["stddev"] > FLAKY_STDDEV:
                notes.append(f"{case} ({config}) varies widely between runs ({found['mean']:.0%} +/- "
                             f"{found['stddev']:.0%}): it may be flaky")
    return notes[:40]


def build(folder: Path, plan: dict) -> dict:
    """benchmark.json of the iteration (written with benchmark.md); the plan says what was run."""
    configs = list(plan.get("configs") or [WITH, WITHOUT])
    runs = collect(folder, list(plan.get("cases") or []), configs)
    run_summary, notes = summarize(runs, configs)
    data = {"metadata": {"skill_name": plan.get("skill_name", ""), "skill_path": plan.get("skill_path", ""),
                         "executor_model": plan.get("model", ""), "grader_model": plan.get("grader_model", ""),
                         "agent": plan.get("agent", ""), "timestamp": utc_now_iso(),
                         "evals_run": list(plan.get("cases") or []),
                         "runs_per_configuration": int(plan.get("repetitions") or 1),
                         "iteration": plan.get("iteration")},
            "runs": runs, "run_summary": run_summary, "notes": notes}
    workspace.write_json(folder / "benchmark.json", data)
    (folder / "benchmark.md").write_text(markdown(data), encoding="utf-8")
    return data


def _cell(found: dict | None, percent: bool = False, digits: int = 1) -> str:
    if not found:
        return "-"
    if percent:
        return f"{found['mean']:.0%} ± {found['stddev']:.0%}"
    return f"{found['mean']:.{digits}f} ± {found['stddev']:.{digits}f}"


def markdown(data: dict) -> str:
    meta, summary = data["metadata"], data["run_summary"]
    configs = [key for key in summary if key != "delta"]
    lines = [f"# Benchmark: {meta['skill_name']} (iteration {meta.get('iteration') or '-'})", "",
             f"Model: {meta['executor_model'] or '-'} · grader: {meta['grader_model'] or '-'} · "
             f"{meta['runs_per_configuration']} run(s) per configuration · {meta['timestamp']}", "",
             "| Configuration | Pass rate | Seconds | Tokens | Runs |", "|---|---|---|---|---|"]
    for config in configs:
        row = summary[config]
        lines.append(f"| {config} | {_cell(row['pass_rate'], True)} | {_cell(row['time_seconds'])} | "
                     f"{_cell(row['tokens'], digits=0)} | {row['runs']} |")
    delta = summary.get("delta") or {}
    if delta.get("of"):
        lines += ["", f"Delta ({delta['of']}): pass rate {delta['pass_rate'] or '-'}, seconds "
                      f"{delta['time_seconds'] or '-'}, tokens {delta['tokens'] or '-'}"]
    lines += ["", "## Per case", "", "| Case | Configuration | Run | Pass rate | Passed | Seconds | Tokens |",
              "|---|---|---|---|---|---|---|"]
    for run in data["runs"]:
        result = run["result"]
        lines.append(f"| {run['eval_name']} | {run['configuration']} | {run['run_number']} | "
                     f"{result['pass_rate']:.0%} | {result['passed']}/{result['total']} | "
                     f"{result['time_seconds'] if result['time_seconds'] is not None else '-'} | "
                     f"{result['tokens'] if result['tokens'] is not None else '-'} |")
    if data["notes"]:
        lines += ["", "## Notes", "", *[f"- {note}" for note in data["notes"]]]
    return "\n".join(lines) + "\n"
