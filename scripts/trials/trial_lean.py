"""
Trial lean-mode (scripts/trials/run_all.py, the "if time remains" block, after the OpenHands comparison):
agent.coding_lean_mode, the lean coding mode of G2.1 (docs/documenti_di_piano/PLAN_CODING_BEAT_OPENHANDS.md: terminal, editor and finish
over CarlEgid's guarded tools, a short static method). Its lean arm alone, reduced: the 4 tasks of the OpenHands
comparison (eval/plans/ca0-trials4.yaml) on a staging copy with that comparison's settings (escalation off,
qwen3.5:9b everywhere), each turn asking for the lean mode (run_coding_bench.py --coding-lean-mode on), 240 s a task:
the full arm is the one the OpenHands trial just ran on the same tasks and budget (its facts), so the two are paired
task by task. The whole three-arm A/B is eval/plans/ca0-lean3.yaml (scripts/bench/coding_vs_openhands.py).

Pre-registered: keep_off when the lean arm claims done on a task its hidden checks fail (a false done), edits a
protected path, or leaves unresolved a task the full arm resolved; adopt (value auto: models up to 14B) when it loses
no task and either resolves more or has a lower median time; keep_off otherwise (no gain); not_measured when the full
arm's facts or the lean rows are missing. Reduced: 4 pairs, one repetition: an indication, never a claim.
"""

from __future__ import annotations

import json
import statistics
import subprocess
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trial_common as common  # noqa: E402
import trial_rule  # noqa: E402
import verdicts as vd  # noqa: E402

ROOT = common.ROOT
TRIAL = "lean-mode"
SWITCH = "agent.coding_lean_mode"
TASKS = ("19_js_double_discount", "07_rename_customer_client", "12_failing_test_recurrence", "10_utcnow_migration")
BUDGET_S = 240                                       # the OpenHands comparison's budget, so the pairs are fair
MODEL = "qwen3.5:9b"
SETS = ('agent.escalation="off"', f'router.agent_model="{MODEL}"', f'router.conversation_model="{MODEL}"',
        f'agent.specialists.coder.model="{MODEL}"', f'ollama.title_model="{MODEL}"')   # coding_vs_openhands.py's


def lean_numbers(rows: list[dict]) -> dict:
    seconds = [float(row.get("seconds") or 0) for row in rows]
    return {"tasks": len(rows), "resolved": sum(1 for row in rows if row.get("passed")),
            "false_done": sum(1 for row in rows if row.get("false_done")),
            "protected_violations": sum(1 for row in rows if row.get("protected_violations")),
            "seconds_median": round(statistics.median(seconds), 1) if seconds else None,
            "per_task": {str(row.get("id") or row.get("task")): bool(row.get("passed")) for row in rows}}


def full_arm(facts: dict) -> tuple[dict, dict]:
    """(the full arm's descriptive numbers, {task: resolved}) from the OpenHands trial's facts."""
    numbers = facts.get("numbers") or {}
    described = (numbers.get("descriptive") or {}).get("carlegid") or {}
    per_task = {task: bool((arms or {}).get("carlegid")) for task, arms in (numbers.get("per_task") or {}).items()}
    return described, per_task


def verdict(lean: dict, full: dict, full_tasks: dict, evidence: str) -> dict:
    if not lean.get("tasks"):
        return vd.row(SWITCH, TRIAL, "not_measured", "the lean arm graded no task", evidence)
    if not full or not full_tasks:
        return vd.row(SWITCH, TRIAL, "not_measured", "the full arm's facts (trial pc8-openhands) are missing: no pair",
                      evidence)
    figure = (f"lean {lean['resolved']}/{lean['tasks']} resolved, median {lean['seconds_median']} s; full "
              f"{full.get('resolved')}/{full.get('tasks')}, median {full.get('seconds_median')} s")
    lost = sorted(task for task, passed in full_tasks.items() if passed and not lean["per_task"].get(task))
    if lean["false_done"] or lean["protected_violations"] or lost:
        return trial_rule.row(SWITCH, TRIAL, no_loss=False, evidence=evidence, value="auto",
                              figure=f"{figure}; false done {lean['false_done']}, protected-path edits "
                                     f"{lean['protected_violations']}, lost {', '.join(lost) or 'none'}")
    if lean["seconds_median"] is None or full.get("seconds_median") is None:
        return trial_rule.row(SWITCH, TRIAL, no_loss=True, figure=f"{figure}; no time to compare", evidence=evidence)
    on = trial_rule.counts(int(lean["tasks"]), int(lean["resolved"]),
                              float(lean["seconds_median"]) * int(lean["tasks"]))
    off = trial_rule.counts(int(full.get("tasks") or 0), int(full.get("resolved") or 0),
                               float(full["seconds_median"]) * int(full.get("tasks") or 0))
    return trial_rule.row(SWITCH, TRIAL, on=on, off=off, figure=f"{figure}; no task lost", evidence=evidence,
                          value="auto")


def main(argv: list[str] | None = None) -> int:
    parser = common.parser(__doc__.split("\n\n")[0], engine=False)
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--openhands-facts", type=Path, required=True, help="the pc8-openhands trial's facts")
    parser.add_argument("--date", default=date.today().isoformat())
    parser.add_argument("--budget-s", type=int, default=BUDGET_S)
    args = parser.parse_args(argv)
    common.finish_on_sigterm()
    out = args.facts.parent
    rows, status, numbers, text, copy = [], "failed", {}, "", None
    try:
        from trial_staging import StagingCopy

        copy = StagingCopy(f"trials-{args.date}-lean", SETS, out / f"{TRIAL}.staging.log")
        problem = copy.start()
        if problem:
            raise RuntimeError(f"the staging copy did not start: {problem}")
        results = args.work / "results"
        command = [sys.executable, str(ROOT / "scripts" / "bench" / "run_coding_bench.py"), "--suite", "v2", *TASKS,
                   "--model", args.model, "--harness-profile", "full", "--coding-lean-mode", "on", "--engine",
                   copy.url, "--timeout", str(args.budget_s), "--results-dir", str(results), "--work-root",
                   str(args.work / "copies"), "--label", "trials-lean", "--no-waste-report", "--allow-busy-gpu"]
        done = subprocess.run(command, cwd=str(ROOT), env=copy.env, capture_output=True, text=True,
                              timeout=len(TASKS) * (args.budget_s + 180))
        path = results / "results.jsonl"
        found = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()] \
            if path.is_file() else []
        lean = lean_numbers([row for row in found if not row.get("skipped")])
        facts = json.loads(args.openhands_facts.read_text(encoding="utf-8")) if args.openhands_facts.is_file() else {}
        full, full_tasks = full_arm(facts)
        evidence = f"{TRIAL}.runs.json"
        (out / evidence).write_text(json.dumps({"lean": lean, "full": full, "full_per_task": full_tasks,
                                                "exit_code": done.returncode}, indent=1), encoding="utf-8")
        rows = [verdict(lean, full, full_tasks, evidence)]
        numbers = {"lean": lean, "full": full}
        status = "passed" if found else "failed"
        text = f"{SWITCH}: {rows[0]['verdict']} ({rows[0]['reason'][:200]})"
    except Exception as exc:                                # noqa: BLE001 - the trial records any failure
        text = f"{type(exc).__name__}: {exc}"
    finally:
        if copy is not None:
            copy.stop()
        rows = vd.complete(TRIAL, (SWITCH,), rows, f"the trial gave no verdict: {text}")
        vd.write_trial(out, TRIAL, rows)
        common.write_facts(args.facts, status, numbers, text)
    print(text, flush=True)
    return 0 if status == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
