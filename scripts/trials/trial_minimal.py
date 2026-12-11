"""
Trial minimal-loop (scripts/trials/run_all.py, after the OpenHands comparison): the comparison against a minimal agent
loop that has not run (README "Not implemented yet", plan l3-coding's baseline (b)), reduced to the 4 tasks of the
OpenHands comparison: the same qwen3.5:9b through scripts/bench/minimal_loop.py (four tools, Ollama's native tool
calls, nothing else) via run_coding_bench.py --minimal, the same hidden checks, 240 s a task (the runner passes
--budget-s 180 to fit the 5 hours: less time than the two arms had, so a lower bound for the minimal loop).
CarlEgid's arm is the one the OpenHands trial just ran on the same tasks (its facts), so three arms are described side
by side. Four pairs detect nothing: described only, never a claim; no switch depends on it.
"""

from __future__ import annotations

import json
import statistics
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trial_common as common  # noqa: E402

ROOT = common.ROOT
TASKS = ("19_js_double_discount", "07_rename_customer_client", "12_failing_test_recurrence", "10_utcnow_migration")
BUDGET_S = 240


def describe(rows: list[dict], carlegid: dict) -> tuple[dict, str]:
    resolved = sum(1 for row in rows if row.get("passed"))
    seconds = [float(row.get("seconds") or 0) for row in rows]
    minimal = {"tasks": len(rows), "resolved": resolved,
               "seconds_median": round(statistics.median(seconds), 1) if seconds else None,
               "per_task": {str(row.get("task")): bool(row.get("passed")) for row in rows}}
    text = f"minimal loop {resolved}/{len(rows)} resolved, median {minimal['seconds_median']} s"
    if carlegid:
        text += f"; CarlEgid (the OpenHands trial's arm) {carlegid.get('resolved')}/{carlegid.get('tasks')}, median " \
                f"{carlegid.get('seconds_median')} s"
    return {"minimal": minimal, "carlegid": carlegid}, text


def main(argv: list[str] | None = None) -> int:
    parser = common.parser(__doc__.split("\n\n")[0], engine=False)
    parser.add_argument("--model", default="qwen3.5:9b")
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--openhands-facts", type=Path, required=True)
    parser.add_argument("--ollama", default="http://127.0.0.1:11434")
    parser.add_argument("--budget-s", type=int, default=BUDGET_S, help="per task (the runner: 180, a lower bound)")
    args = parser.parse_args(argv)
    common.finish_on_sigterm()
    status, text, numbers = "failed", "", {}
    try:
        results = args.work / "results"
        command = [sys.executable, str(ROOT / "scripts" / "bench" / "run_coding_bench.py"), "--suite", "v2",
                   "--minimal", "--model", args.model, "--ollama", args.ollama, "--timeout", str(args.budget_s),
                   "--results-dir", str(results), "--work-root", str(args.work / "copies"), "--label",
                   "trials-minimal-reduced", "--no-waste-report", "--allow-busy-gpu"]
        for task in TASKS:
            command += ["--task", task]
        done = subprocess.run(command, cwd=str(ROOT), capture_output=True, text=True, timeout=len(TASKS) * 420)
        path = results / "results.jsonl"
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()] \
            if path.is_file() else []
        facts = json.loads(args.openhands_facts.read_text(encoding="utf-8")) if args.openhands_facts.is_file() else {}
        carlegid = ((facts.get("numbers") or {}).get("descriptive") or {}).get("carlegid") or {}
        numbers, text = describe(rows, carlegid)
        status = "passed" if done.returncode == 0 and rows else "failed"
    except Exception as exc:                                # noqa: BLE001 - the trial records any failure
        text = f"{type(exc).__name__}: {exc}"
    finally:
        common.write_facts(args.facts, status, numbers, text)
    print(text, flush=True)
    return 0 if status == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
