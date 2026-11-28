"""
Decision of the X1 experiment (engine/agents/loop/constrained_recovery.py): constrained recovery of invalid tool calls,
per model, from two coding-benchmark runs of the same tasks.

    python scripts/bench/run_coding_bench.py --suite v2 --repeat 3 --constrained-recovery off --label x1-off
    python scripts/bench/run_coding_bench.py --suite v2 --repeat 3 --constrained-recovery on  --label x1-on
    python scripts/bench/constrained_recovery_ab.py --off x1-off --on x1-on

For every model (the real one when the runs used "auto") only the tasks present in BOTH runs are compared:

  invalid calls reaching the tools   off: the invalid calls the model wrote; on: those the recovery did not fix
  pass rate                          share of the paired task rows that passed

Verdict "enable" only when the "on" run reaches the tools with FEWER invalid calls and its pass rate is not lower;
otherwise "keep off" with the reason (no invalid calls to recover, not enough paired tasks, worse pass rate...).
The enabled models are printed as the line for config/settings.yaml (agent.constrained_recovery_models). Rows of a
run made with another arm (or without the flag) are refused: the comparison would mean nothing.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[2]
RESULTS_DIR = PROJECT_DIR / "data" / "bench"
MIN_PAIRED_TASKS = 3              # fewer paired tasks than this: no verdict


def load_rows(results_dir: Path) -> list[dict]:
    path = Path(results_dir) / "results.jsonl"
    rows = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for line in lines:
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def latest_run(rows: list[dict], label: str) -> list[dict]:
    """The rows of the latest run with this label (skipped tasks left out)."""
    labelled = [row for row in rows if row.get("label") == label and row.get("run")]
    if not labelled:
        return []
    run = max(row["run"] for row in labelled)
    return [row for row in labelled if row["run"] == run and not row.get("skipped")]


def model_of(row: dict) -> str:
    return str((row.get("resolved_model") if row.get("model") in (None, "", "auto") else row.get("model")) or "?")


def task_key(row: dict) -> str:
    return f"{row.get('task')}#{row.get('repeat') or 1}"


def compare(off_rows: list[dict], on_rows: list[dict], min_paired: int = MIN_PAIRED_TASKS) -> dict[str, dict]:
    """Per model: paired tasks, pass rates, invalid calls reaching the tools in each arm, verdict and reason."""
    result: dict[str, dict] = {}
    for model in sorted({model_of(r) for r in off_rows} | {model_of(r) for r in on_rows}):
        off = {task_key(r): r for r in off_rows if model_of(r) == model}
        on = {task_key(r): r for r in on_rows if model_of(r) == model}
        paired = sorted(set(off) & set(on))
        row = {"paired": len(paired), "pass_off": None, "pass_on": None, "invalid_off": 0, "invalid_on": 0,
               "recovery_attempts": 0, "recovered": 0, "verdict": "keep off", "reason": ""}
        if len(paired) < min_paired:
            row["reason"] = f"only {len(paired)} paired task rows (at least {min_paired})"
            result[model] = row
            continue
        row["pass_off"] = round(sum(bool(off[k].get("passed")) for k in paired) / len(paired), 3)
        row["pass_on"] = round(sum(bool(on[k].get("passed")) for k in paired) / len(paired), 3)
        row["invalid_off"] = sum(int(off[k].get("invalid_calls") or 0) for k in paired)
        row["recovery_attempts"] = sum(int(on[k].get("recovery_attempts") or 0) for k in paired)
        row["recovered"] = sum(int(on[k].get("recovered_calls") or 0) for k in paired)
        row["invalid_on"] = max(0, sum(int(on[k].get("invalid_calls") or 0) for k in paired) - row["recovered"])
        if row["invalid_off"] == 0 and row["recovery_attempts"] == 0:
            row["reason"] = "no invalid tool calls to recover"
        elif row["invalid_on"] >= row["invalid_off"]:
            row["reason"] = "invalid calls reaching the tools did not drop"
        elif row["pass_on"] < row["pass_off"]:
            row["reason"] = "pass rate dropped"
        else:
            row["verdict"], row["reason"] = "enable", "fewer invalid calls, pass rate not lower"
        result[model] = row
    return result


def check_arms(off_rows: list[dict], on_rows: list[dict]) -> list[str]:
    """Problems with the two runs: a row made without the A/B flag, or with the other arm."""
    problems = []
    if any(row.get("constrained_recovery") is not False for row in off_rows):
        problems.append("the 'off' run has rows not made with --constrained-recovery off")
    if any(row.get("constrained_recovery") is not True for row in on_rows):
        problems.append("the 'on' run has rows not made with --constrained-recovery on")
    return problems


def format_report(table: dict[str, dict], off_label: str, on_label: str) -> str:
    lines = [f"# Constrained recovery A/B: '{off_label}' (off) vs '{on_label}' (on)", "",
             "| Model | Paired | Pass off | Pass on | Invalid off | Invalid on | Recovered | Verdict |",
             "|---|---:|---:|---:|---:|---:|---:|---|"]
    pct = lambda value: "-" if value is None else f"{value:.0%}"   # noqa: E731
    for model, row in table.items():
        lines.append(f"| {model} | {row['paired']} | {pct(row['pass_off'])} | {pct(row['pass_on'])} | {row['invalid_off']} "
                     f"| {row['invalid_on']} | {row['recovered']}/{row['recovery_attempts']} | {row['verdict']}: {row['reason']} |")
    enabled = [model for model, row in table.items() if row["verdict"] == "enable"]
    lines += ["", "For config/settings.yaml (agent):",
              f"  constrained_recovery_models: {json.dumps(enabled)}" if enabled
              else "  nothing to enable: keep constrained_recovery_models as it is"]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verdict of the constrained-recovery A/B (X1) per model")
    parser.add_argument("--off", required=True, help="label of the run made with --constrained-recovery off")
    parser.add_argument("--on", required=True, help="label of the run made with --constrained-recovery on")
    parser.add_argument("--results-dir", default=str(RESULTS_DIR))
    parser.add_argument("--min-paired", type=int, default=MIN_PAIRED_TASKS)
    parser.add_argument("--json", metavar="FILE", help="also write the table as JSON")
    args = parser.parse_args(argv)
    rows = load_rows(Path(args.results_dir))
    off_rows, on_rows = latest_run(rows, args.off), latest_run(rows, args.on)
    if not off_rows or not on_rows:
        print(f"No run found for {'--off' if not off_rows else '--on'} label", file=sys.stderr)
        return 2
    problems = check_arms(off_rows, on_rows)
    if problems:
        print("Refused: " + "; ".join(problems), file=sys.stderr)
        return 2
    table = compare(off_rows, on_rows, args.min_paired)
    print(format_report(table, args.off, args.on))
    if args.json:
        Path(args.json).write_text(json.dumps(table, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
