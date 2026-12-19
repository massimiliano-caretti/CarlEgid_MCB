"""
The evaluation lab's release gate (LAB-1, engine/agents/lab/gate.py, docs/LAB.md): the conquered cases that run
offline and deterministically (the scripted cases of eval/lab/cases and <data>/lab/<user>/cases) run again on this
version, in an isolated engine with the scripted model (no model, no GPU, nothing of the live data written), and are
compared with their baselines by code. A lost case blocks; the pinned SG-4 cases (model-dependent) are listed "needs a
live run", never blocking.

    python scripts/ci/check_lab_gate.py                     the gate (exit 0 ok, 1 a lost case, 2 it could not run)
    python scripts/ci/check_lab_gate.py --json --save       the report as JSON, appended to <data>/lab/<user>/gates.jsonl
    python scripts/ci/check_lab_gate.py --task-smoke        + the task cases' offline smoke (LAB-1b: every untouched
                                                            repository fails its hidden tests, every reference
                                                            passes; no model; 22 min measured under load)
    python scripts/ci/check_lab_gate.py --record [ID ...]   records the baseline of these cases (default: the ones
                                                            without one) into their files
    python scripts/ci/check_lab_gate.py --live --save       the pinned SG-4 cases on their model in an isolated engine
                                                            (the owner's settings: uses the model and the GPU; the
                                                            unattended idle runs call this), results appended to
                                                            <data>/replay/<user>/results.jsonl (the metric's points)

--user ID picks whose cases and files (default: the guest folder), --data-dir the data folder (default: the one of the
settings). Not wired into .githooks/pre-push: the owner decides. An unseen case (EV-9, engine/agents/lab/case_sets.py)
runs like the others, but only its id, set and outcome are printed or saved.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from lab_engine import isolated_engine  # noqa: E402

OK, LOST, ERROR = 0, 1, 2


def _default_data_dir() -> Path:
    from engine.core.settings import get_settings

    return Path(get_settings().paths.data_dir)


def _scripted_cases(data_dir: Path, user: str | None):
    from engine.agents.lab import scripted as sc
    from engine.agents.lab.lab_files import LabFiles

    return sc.load([(sc.REPOSITORY_CASES, "repository"), (LabFiles(data_dir, user).cases_dir, "yours")])


# --------------------------------------------------------------------------- #
# The three commands
# --------------------------------------------------------------------------- #

def _tasks(smoke: bool) -> dict:
    """The task cases listed per set, the split checked, and (with --task-smoke) their offline smoke."""
    from engine.agents.lab import task_cases

    cases = task_cases.load()
    found = {**task_cases.listing(cases), "split_problems": task_cases.check()}
    if smoke:
        sys.path.insert(0, str(HERE.parent / "eval"))
        import lab_tasks

        found["smoke"] = lab_tasks.smoke(cases)
    return found


async def _gate(services, cases, broken, data_dir: Path, user: str | None, smoke: bool = False) -> dict:
    from engine.agents.chat.runner import ChatRunner
    from engine.agents.lab import gate
    from engine.agents.lab.lab_files import LabFiles
    from engine.agents.replay.records import ReplayFiles
    from engine.core import version
    from engine.core.ids import new_id, utc_now_iso

    started_at, started, run_id = utc_now_iso(), time.monotonic(), new_id()
    previous = gate.previous_results(LabFiles(data_dir, user).gates())
    results = await gate.run(services, ChatRunner(services), cases, previous, run_id)
    live = gate.live_cases(ReplayFiles(data_dir, user))
    tasks = await asyncio.to_thread(_tasks, smoke)
    return gate.report(results, live, broken, run_id=run_id, started_at=started_at,
                       seconds=time.monotonic() - started, version=version.current(), tasks=tasks)


async def _record(services, cases, wanted: list[str]) -> list[str]:
    from engine.agents.chat.runner import ChatRunner
    from engine.agents.lab import gate
    from engine.agents.lab import scripted as sc

    runner, done = ChatRunner(services), []
    for case in cases:
        if (case["id"] in wanted) if wanted else not case.get("baseline"):
            case["baseline"] = await gate.record_baseline(services, runner, case)
            sc.write_case(Path(case["file"]), case)
            done.append(case["id"])
    return done


async def _live(services, data_dir: Path, user: str | None) -> dict:
    from engine.agents.chat.runner import ChatRunner
    from engine.agents.lab import gate
    from engine.agents.replay import suite
    from engine.agents.replay.records import ReplayFiles, append_line
    from engine.api.replay_judge import make_judge
    from engine.core.ids import new_id

    files, run_id, runner = ReplayFiles(data_dir, user), new_id(), ChatRunner(services)
    previous, results = suite.last_results(files), []
    for case in suite.cases(files):
        result = await gate.run_live(services, runner, case, run_id, previous.get(case["id"]), make_judge(services), user)
        append_line(files.results_file, result)
        results.append(result)
    return {"suite_run": run_id, **suite.report(results)}


def _print(report: dict) -> None:
    status = "OK" if report["ok"] else "BLOCKED"
    numbers = report["deterministic"]
    print(f"Lab gate {status}: {numbers['passed']}/{numbers['cases']} deterministic cases passed "
          f"({numbers['verified']} verified) in {report['seconds']} s")
    for lost in report["lost"]:
        why = lost["error"] or ", ".join(lost["worse"]) or lost["verdict"]
        print(f"  LOST {lost['case_id']}: {lost['title'] or '(' + lost.get('set', '') + ')'} ({why})")
    for skipped in report["skipped"]:
        print(f"  skipped {skipped['case_id']}: {skipped['reason']} {skipped['detail']}".rstrip())
    for broken in report["broken_files"]:
        print(f"  unusable case file {broken['file']}: {broken['problem']}")
    if report["needs_live_run"]:
        print(f"  {len(report['needs_live_run'])} model-dependent case(s) need a live run (not blocking)")
    tasks = report.get("tasks")
    if tasks:
        sets = ", ".join(f"{name} {count}" for name, count in tasks["sets"].items())
        print(f"  {tasks['cases']} task cases ({sets}; {tasks['with_reference']} with a reference): they need a model "
              "run (scripts/eval/lab_ab.py --cases tasks)")
        for problem in tasks.get("split_problems") or []:
            print(f"  SPLIT {problem}")
        smoke = tasks.get("smoke")
        if smoke:
            print(f"  task smoke {'OK' if smoke['ok'] else 'WRONG'}: {smoke['ran']} ran, {smoke['skipped']} skipped "
                  f"(missing toolchain), {len(smoke['wrong'])} wrong in {smoke['seconds']} s")
            for case_id in smoke["wrong"]:
                print(f"  WRONG {case_id}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--user", default=None, help="whose cases and files (default: the guest folder)")
    parser.add_argument("--data-dir", default=None, help="the data folder (default: the settings' one)")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument("--save", action="store_true", help="append the report to <data>/lab/<user>/gates.jsonl")
    parser.add_argument("--record", nargs="*", default=None, metavar="ID", help="record baselines and exit")
    parser.add_argument("--live", action="store_true", help="run the pinned SG-4 cases on their model (GPU)")
    parser.add_argument("--task-smoke", action="store_true", help="also the task cases' offline smoke (LAB-1b)")
    args = parser.parse_args(argv)
    try:
        data_dir = Path(args.data_dir) if args.data_dir else _default_data_dir()
        cases, broken = _scripted_cases(data_dir, args.user)
        if args.live:
            with isolated_engine(offline=False) as services:
                summary = asyncio.run(_live(services, data_dir, args.user))
            print(json.dumps(summary, ensure_ascii=False) if args.json else
                  f"Live run: {summary['verified']}/{summary['cases']} verified, "
                  f"{summary['verified_per_hour']} verified per hour, regressions {summary['regressions']}")
            return LOST if summary["regressions"] else OK
        with isolated_engine(offline=True) as services:
            if args.record is not None:
                done = asyncio.run(_record(services, cases, args.record))
                print(f"Baselines recorded: {', '.join(done) or 'none'}")
                return OK
            report = asyncio.run(_gate(services, cases, broken, data_dir, args.user, args.task_smoke))
    except Exception as exc:                          # the gate could not run: never a silent pass
        print(f"Lab gate could not run: {type(exc).__name__}: {exc}", file=sys.stderr)
        return ERROR
    if args.save:
        from engine.agents.lab.lab_files import LabFiles

        LabFiles(data_dir, args.user).add_gate(report)
    if args.json:
        print(json.dumps(report, ensure_ascii=False))
    else:
        _print(report)
    return OK if report["ok"] else LOST


if __name__ == "__main__":
    sys.exit(main())

