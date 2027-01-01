"""
The cost of a layer, from two recorded coding-bench runs (T3): the per-phase profile (scripts/bench/profile_runs.py) of
an arm with the layer off against the standard run, on the tasks both ran.

    python scripts/bench/profile_compare.py --label t3-verif-off --baseline ca0-carlegid --results-dir D \
        [--run R] [--baseline-run R] [--out FILE.md] [--json FILE]

Per task (the mean of its repeats), then the mean over the common tasks: share of attempts passed, steps, wall
seconds, model calls, verification seconds (every verification:* phase) and the seconds of every phase, with the
difference and the ratio (current / baseline). Tasks run on one side only are named and left out, and so are the
turns that do not measure the harness (paired_stats.graded_row: skipped, invalid, hidden tests not run, other GPU
jobs, engine error, unanswered turn). Read only: no model, no engine.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import profile_runs as pr  # noqa: E402
from paired_stats import graded_row  # noqa: E402


def _task_of(profile: pr.Profile) -> str:
    return str(profile.meta.get("task") or profile.name.split("#", 1)[0])


def _side(table: dict[str, list[pr.Profile]], common: list[str]) -> dict:
    def mean_over_tasks(value) -> float | None:
        means = []
        for task in common:
            values = [v for v in (value(p) for p in table[task]) if v is not None]
            if values:
                means.append(sum(values) / len(values))
        return round(sum(means) / len(means), 2) if means else None

    phases = sorted({name for task in common for p in table[task] for name in p.phases}, key=pr._phase_key)
    return {"turns": sum(len(table[t]) for t in common),
            "passed": mean_over_tasks(lambda p: None if p.meta.get("passed") is None else float(bool(p.meta["passed"]))),
            "steps": mean_over_tasks(lambda p: p.meta.get("steps")),
            "wall_s": mean_over_tasks(lambda p: p.wall_s),
            "model_calls": mean_over_tasks(lambda p: p.model.get("calls")),
            "verification_s": mean_over_tasks(lambda p: sum(v for k, v in p.phases.items()
                                                            if k.split(":", 1)[0] == "verification")),
            "phases": {name: mean_over_tasks(lambda p, n=name: p.phases.get(n, 0.0)) for name in phases}}


def compare_profiles(current: list[pr.Profile], baseline: list[pr.Profile]) -> dict:
    """The numbers of the module docstring for the tasks both sides ran."""
    def per_task(profiles: list[pr.Profile]) -> dict[str, list[pr.Profile]]:
        table: dict[str, list[pr.Profile]] = {}
        for p in profiles:
            table.setdefault(_task_of(p), []).append(p)
        return table

    cur, base = per_task(current), per_task(baseline)
    common = sorted(set(cur) & set(base))
    return {"tasks": common, "current": _side(cur, common), "baseline": _side(base, common),
            "only_current": sorted(set(cur) - set(base)), "only_baseline": sorted(set(base) - set(cur))}


def format_comparison(result: dict, current_name: str, baseline_name: str) -> str:
    cur, base = result["current"], result["baseline"]

    def row(name: str, a, b) -> str:
        delta = "-" if a is None or b is None else f"{a - b:+.1f}"
        ratio = "-" if a is None or not b else f"{a / b:.2f}"
        return f"| {name} | {pr._fmt(b)} | {pr._fmt(a)} | {delta} | {ratio} |"

    lines = [f"# Layer cost: {current_name} vs {baseline_name}", "",
             f"{len(result['tasks'])} task(s) in both ({cur['turns']} turn(s) against {base['turns']}); per task the "
             "mean of its repeats, then the mean over the tasks."
             + (f" Only in {current_name}: {', '.join(result['only_current'])}." if result["only_current"] else "")
             + (f" Not run in {current_name}: {len(result['only_baseline'])} task(s)." if result["only_baseline"] else ""),
             "", f"| per task | {baseline_name} | {current_name} | delta | ratio |", "|---|---:|---:|---:|---:|"]
    for name in ("passed", "steps", "wall_s", "model_calls", "verification_s"):
        lines.append(row(name, cur[name], base[name]))
    for name in sorted(set(cur["phases"]) | set(base["phases"]), key=pr._phase_key):
        lines.append(row(f"phase {name} (s)", cur["phases"].get(name, 0.0), base["phases"].get(name, 0.0)))
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The cost of a layer: two benchmark runs' per-phase profiles")
    parser.add_argument("--label", required=True, help="the arm with the layer off (latest run with this label)")
    parser.add_argument("--baseline", required=True, help="the standard run (latest run with this label)")
    parser.add_argument("--run", help="this run of --label instead of the latest")
    parser.add_argument("--baseline-run", help="this run of --baseline instead of the latest")
    parser.add_argument("--results-dir", default=str(pr.RESULTS_DIR), help="folder of results.jsonl (both runs)")
    parser.add_argument("--out", help="write the Markdown here (default: stdout)")
    parser.add_argument("--json", metavar="FILE", help="also write the numbers as JSON")
    args = parser.parse_args(argv)
    results_dir = Path(args.results_dir)
    sides = {}
    for name, label, run in (("current", args.label, args.run), ("baseline", args.baseline, args.baseline_run)):
        turns = pr.load_label(label, run, results_dir)
        if not turns:
            print(f"No turn found for '{label}' in {results_dir / 'results.jsonl'}", file=sys.stderr)
            return 2
        graded = [t for t in turns if graded_row(t.meta)]
        if len(graded) < len(turns):
            print(f"{label}: {len(turns) - len(graded)} turn(s) left out (infrastructure failure, not graded)")
        sides[name] = [pr.profile_turn(t) for t in graded]
    result = compare_profiles(sides["current"], sides["baseline"])
    report = format_comparison(result, args.label, args.baseline)
    if args.out:
        Path(args.out).write_text(report, encoding="utf-8")
        print(f"Report written to {args.out}")
    else:
        print(report)
    if args.json:
        Path(args.json).write_text(json.dumps(result, indent=2), encoding="utf-8")
    return 0 if result["tasks"] else 1


if __name__ == "__main__":
    sys.exit(main())
