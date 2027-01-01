"""
Two versions compared on the same load, phase by phase (the performance analyst's tool, engine/agents/roles/phases.py):
GPU wait, inference, tools, tests and the rest, the medians and a bootstrap interval of their difference.

    python scripts/bench/phase_compare.py BASELINE CANDIDATE [--json]

BASELINE / CANDIDATE: a bench results.jsonl (rows with "phases"; --label keeps one label's rows), a turn trace .jsonl,
a JSON list of phase dicts, or a folder of trace files (one run each). Read only: nothing runs, no model is called.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.agents.roles.phases import BUCKETS, compare, read_runs  # noqa: E402


def runs_of(path: Path, label: str = "") -> list[dict]:
    if path.is_dir():
        return [run for file in sorted(path.glob("*.jsonl")) for run in read_runs(file)]
    if label and path.suffix == ".jsonl":
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        return [row["phases"] for row in rows if isinstance(row, dict) and row.get("label") == label
                and isinstance(row.get("phases"), dict)]
    return read_runs(path)


def render(result: dict) -> str:
    lines = [f"runs: baseline {result['runs'][0]}, candidate {result['runs'][1]}",
             f"uncertainty: {result['uncertainty']}",
             f"{'phase':<10} {'baseline s':>11} {'candidate s':>12} {'ratio':>7}  interval (candidate - baseline)"]
    for name in BUCKETS:
        row = result["phases"][name]
        interval = row.get("interval")
        lines.append(f"{name:<10} {row['baseline_s'] if row['baseline_s'] is not None else '-':>11} "
                     f"{row['candidate_s'] if row['candidate_s'] is not None else '-':>12} {row.get('ratio', '-'):>7}  "
                     + (f"[{interval[0]}, {interval[1]}] {row['verdict']}" if interval else "-"))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--baseline-label", default="", help="results.jsonl: only the rows of this label")
    parser.add_argument("--candidate-label", default="", help="results.jsonl: only the rows of this label")
    parser.add_argument("--json", action="store_true", help="print the comparison as JSON")
    args = parser.parse_args(argv)
    result = compare(runs_of(args.baseline, args.baseline_label), runs_of(args.candidate, args.candidate_label))
    print(json.dumps(result, indent=1) if args.json else render(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
