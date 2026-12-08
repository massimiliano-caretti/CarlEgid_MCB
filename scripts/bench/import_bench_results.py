"""
Brings coding-bench rows measured in another copy (a staging copy, a measurement folder) into this installation's
data/bench/results.jsonl, where Settings > Models and engines reads them (engine/api/coding_model_proposal.py: a
coding model measured better on this computer is proposed there, never switched to by itself).

    python scripts/bench/import_bench_results.py SOURCE.jsonl [SOURCE.jsonl ...] [--label L]... [--run R]...
                                                 [--to DIR] [--with-run-folders] [--dry-run]

  SOURCE         a results.jsonl written by scripts/bench/run_coding_bench.py (its folder holds runs/<run>/)
  --label, --run only the rows of these labels / runs (both repeatable; none = every row)
  --to           the destination folder (default: data/bench of this installation, where the bench writes)
  --with-run-folders   also copies SOURCE's runs/<run>/ folders (events, traces, diffs: scripts/bench/profile_runs.py)
                 when the destination has no folder of that name; an existing folder is never touched
  --dry-run      says what would be added, writes nothing

Idempotent: a row already in the destination (the same row, field by field) is never added again, so running it twice
adds nothing. The rows are appended as they are, after the destination's own; nothing is ever removed. Prints, per
imported run: its label, model, graded tasks, passed, false done and median seconds.
"""

from __future__ import annotations

import argparse
import json
import shutil
import statistics
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[2]
DEFAULT_TO = PROJECT_DIR / "data" / "bench"


def read_rows(path: Path) -> list[dict]:
    rows = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            print(f"{path}:{number}: not a JSON row, skipped", file=sys.stderr)
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def identity(row: dict) -> str:
    return json.dumps(row, sort_keys=True, ensure_ascii=False)


def wanted(row: dict, labels: list[str], runs: list[str]) -> bool:
    return (not labels or row.get("label") in labels) and (not runs or row.get("run") in runs)


def summary(rows: list[dict]) -> list[str]:
    """One line per run: label, model, graded tasks, passed, false done, median seconds."""
    lines = []
    for run in sorted({str(row.get("run")) for row in rows}):
        mine = [row for row in rows if str(row.get("run")) == run]
        graded = [row for row in mine if not (row.get("skipped") or row.get("invalid") or row.get("check_not_run"))]
        models = sorted({str(row.get("resolved_model") or row.get("model")) for row in graded})
        median = statistics.median(float(row.get("seconds") or 0) for row in graded) if graded else 0
        lines.append(f"  run {run} ({mine[0].get('label') or '-'}): {', '.join(models) or '-'}: "
                     f"{sum(bool(row.get('passed')) for row in graded)}/{len(graded)} passed, "
                     f"{sum(bool(row.get('false_done')) for row in graded)} false done, median {median:.0f} s, "
                     f"{len(mine)} rows")
    return lines


def import_rows(sources: list[Path], destination: Path, labels: list[str], runs: list[str], with_folders: bool,
                dry_run: bool) -> tuple[list[dict], list[str]]:
    """(the rows added, the run folders copied)."""
    target = destination / "results.jsonl"
    present = {identity(row) for row in read_rows(target)} if target.is_file() else set()
    added, folders = [], []
    for source in sources:
        for row in read_rows(source):
            key = identity(row)
            if wanted(row, labels, runs) and key not in present:
                present.add(key)
                added.append(row)
        if with_folders:
            for run in sorted({str(row.get("run")) for row in read_rows(source) if wanted(row, labels, runs)}):
                folder, there = source.parent / "runs" / run, destination / "runs" / run
                if run and folder.is_dir() and not there.exists():
                    folders.append(run)
                    if not dry_run:
                        shutil.copytree(folder, there)
    if added and not dry_run:
        destination.mkdir(parents=True, exist_ok=True)
        text = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in added)
        with target.open("a", encoding="utf-8") as handle:
            handle.write(text)
    return added, folders


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("sources", nargs="+", type=Path, help="results.jsonl files of the bench")
    parser.add_argument("--label", action="append", default=[], help="only the rows of this label (repeatable)")
    parser.add_argument("--run", action="append", default=[], help="only the rows of this run (repeatable)")
    parser.add_argument("--to", type=Path, default=DEFAULT_TO, help="destination folder (default: data/bench)")
    parser.add_argument("--with-run-folders", action="store_true", help="also copy the runs/<run>/ folders")
    parser.add_argument("--dry-run", action="store_true", help="write nothing")
    args = parser.parse_args(argv)
    missing = [str(path) for path in args.sources if not path.is_file()]
    if missing:
        print(f"Not found: {', '.join(missing)}", file=sys.stderr)
        return 2
    destination = args.to.expanduser().resolve()
    added, folders = import_rows([path.expanduser().resolve() for path in args.sources], destination, args.label,
                                 args.run, args.with_run_folders, args.dry_run)
    verb = "Would add" if args.dry_run else "Added"
    print(f"{verb} {len(added)} row(s) to {destination / 'results.jsonl'}")
    print("\n".join(summary(added)) if added else "  nothing new")
    if folders:
        print(f"{'Would copy' if args.dry_run else 'Copied'} run folders: {', '.join(folders)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
