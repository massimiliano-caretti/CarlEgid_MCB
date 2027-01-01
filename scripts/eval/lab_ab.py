"""
Propose -> A/B -> keep only if better (LAB-1, engine/agents/lab/ab.py, docs/LAB.md): a candidate change behind a
switch (an existing settings key) runs the lab's cases with the switch OFF and ON, each arm in its own isolated engine
(a child process: the switch is set before the engine is built), the same model, the same seeds; the two results of
each case are compared with SG-4's compare and the verdict is written to <data>/lab/<user>/ab/<id>.json.

    python scripts/eval/lab_ab.py --switch agent.finish_when_green                 scripted cases, offline (no model)
    python scripts/eval/lab_ab.py --switch agent.x --off 2 --on 3 --cases all --live   + the pinned SG-4 cases on
                                                                                   their model (GPU; the owner's go)
    python scripts/eval/lab_ab.py --switch agent.x --cases tasks [--live]          the task cases (LAB-1b): real
                         coding problems graded by their hidden tests, k = 3 seeded runs per arm (worse = passes fewer
                         of 3); offline the model is the reference agent (the plumbing), --live the real model (GPU)
    python scripts/eval/lab_ab.py --switch agent.lessons --cases pairs --live      LRN-R's 15 pairs only (task 1 then
                         task 2 of each pair, in one folder path per seed: the second encounter of the same project)

Before the first arm, the run is pre-registered (EV-9, engine/agents/lab/preregistration.py): the cases (ids, sets,
hashes), the metric, the stop rule and the criteria in <data>/lab/<user>/ab/plans/<id>.json; each arm runs exactly
the planned cases; after the run the plan and the cases are checked again.

Both arms read the same READ-ONLY copies of what the strategy selector (LAB-2) decides from: the user's
data/solution_costs.json (a snapshot file outside the isolated engine, chmod 444, read by the selector through
CARLEGID_SELECTOR_SNAPSHOT: the arms' own turns never change it), the lab's A/B verdicts and release gates (copied
into the isolated engine), and the verified fixes of LAB-4. So `--switch lab.strategy_selector` tests the selector's
real picks. Route, delegation, team and arena have pseudo-switches (LAB-2c): `--switch lab.strategy_force.route --off
'"normal"' --on '"deep"'`, `--switch lab.strategy_force.arena --off '""' --on '"unused"'`.

Decision: reject (a case worse on any quality dimension, or an unseen case lost), inconclusive (a case did not run on
one arm, an arm failed, or the plan or the cases changed), keep (none worse, one better), no_gain (all the same). Cost
apart. Exit 0 keep, 1 reject / no_gain / inconclusive, 2 an arm could not run (its verdict is written, inconclusive).
Tooling only: nothing is changed by itself; an unseen case's content is never printed.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CI = ROOT / "scripts" / "ci"
sys.path.insert(0, str(CI))
from lab_engine import isolated_engine  # noqa: E402

ARM_TIMEOUT_S = 6 * 3600


def _cases(kind: str, data_dir: Path, user: str | None) -> list[dict]:
    from engine.agents.lab import scripted as sc
    from engine.agents.lab.lab_files import LabFiles
    from engine.agents.replay import suite
    from engine.agents.replay.records import ReplayFiles

    scripted = [c for c in sc.load([(sc.REPOSITORY_CASES, "repository"), (LabFiles(data_dir, user).cases_dir, "yours")])[0]
                if c.get("baseline")]
    pinned = [{**c, "kind": sc.KIND_REPLAY} for c in suite.cases(ReplayFiles(data_dir, user))]
    if kind in ("tasks", "pairs"):
        from engine.agents.lab import task_cases

        return [c for c in task_cases.load() if kind == "tasks" or c["suite"] == task_cases.PAIRS]
    return {"scripted": scripted, "pinned": pinned, "all": scripted + pinned}[kind]


def _arm(args) -> int:
    """One arm in this process: the planned cases on an isolated engine with the switch set; the results as JSON."""
    from engine.agents.chat.runner import ChatRunner
    from engine.agents.lab import ab
    from engine.agents.lab.lab_files import LabFiles

    value = ab.parse_value(args.value)
    planned = {c["id"] for c in (LabFiles(args.data_dir, args.user).read_plan(args.plan) or {}).get("cases") or []}
    cases = [c for c in _cases(args.cases, Path(args.data_dir), args.user) if c["id"] in planned]
    with isolated_engine(offline=not args.live, overrides={args.switch: value}) as services, \
            snapshot_of(Path(args.data_dir)):                 # after the engine: nothing reads the settings before it
        target = Path(services.settings.paths.data_dir)
        _copy_fix_records(Path(args.data_dir), target, args.user)
        copy_ledger(Path(args.data_dir), target, args.user)
        results = asyncio.run(ab.run_arm(services, ChatRunner(services), cases, seed=args.seed,
                                         task_run=_task_run(args.live)))
    print(json.dumps(results, ensure_ascii=False, default=str))
    return 0


def _task_run(live: bool):
    """The task runner of the task cases (scripts/eval/lab_tasks.py): reference agent offline, the model live."""
    import functools

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import lab_tasks

    return functools.partial(lab_tasks.run_task, live=live)


@contextlib.contextmanager
def snapshot_of(data_dir: Path):
    """The user's data/solution_costs.json as a read-only snapshot for this arm's selector (module docstring); nothing
    when there is none."""
    import os
    import shutil
    import stat
    import tempfile

    from engine.agents.runs.solution_cost import STATS_FILE
    from engine.agents.strategy.selector.plan import SNAPSHOT_ENV

    source = data_dir / STATS_FILE
    if not source.is_file():
        yield None
        return
    folder = Path(tempfile.mkdtemp(prefix="carlegid-lab-snapshot-"))
    snapshot = folder / STATS_FILE
    try:
        shutil.copyfile(source, snapshot)
        snapshot.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
        os.environ[SNAPSHOT_ENV] = str(snapshot)
        yield snapshot
    finally:
        os.environ.pop(SNAPSHOT_ENV, None)
        shutil.rmtree(folder, ignore_errors=True)


def copy_ledger(source: Path, target: Path, user: str | None) -> None:
    """The user's A/B verdicts and release gates copied into the isolated engine, where the arms' turns read them as
    the lab's ledger (they run without an account: the guest folder). Read only: nothing is copied back."""
    import shutil

    from engine.agents.lab.lab_files import LabFiles

    mine, theirs = LabFiles(source, user), LabFiles(target, None)
    if mine.gates_file.is_file():
        theirs.folder.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(mine.gates_file, theirs.gates_file)
    if mine.ab_dir.is_dir():
        theirs.ab_dir.mkdir(parents=True, exist_ok=True)
        for verdict in mine.ab_dir.glob("*.json"):
            shutil.copy2(verdict, theirs.ab_dir / verdict.name)        # keeps the times: the newest still decides


def _copy_fix_records(source: Path, target: Path, user: str | None) -> None:
    """LAB-4: both arms read a copy of the user's verified fixes of each project (lab.learned_localization learns from
    them); the arms' own turns write to the copy, removed with the isolated engine, never to the user's files."""
    import shutil

    from engine.agents.lab.lab_files import LabFiles
    from engine.coding.analysis.localization.fix_records import FOLDER

    folder = LabFiles(source, user).folder / FOLDER
    if folder.is_dir():
        shutil.copytree(folder, LabFiles(target, user).folder / FOLDER, dirs_exist_ok=True)


def _run_arm(args, value: str, plan_id: str) -> dict:
    command = [sys.executable, str(Path(__file__).resolve()), "--arm", "--switch", args.switch, "--value", value,
               "--cases", args.cases, "--data-dir", str(args.data_dir), "--seed", str(args.seed), "--plan", plan_id]
    command += ["--live"] if args.live else []
    command += ["--user", args.user] if args.user else []
    done = subprocess.run(command, capture_output=True, text=True, timeout=ARM_TIMEOUT_S, cwd=ROOT)
    if done.returncode != 0:
        raise RuntimeError(f"the {value!r} arm failed: {done.stderr.strip()[-800:]}")
    return json.loads(done.stdout.strip().splitlines()[-1])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--switch", required=True, help="the settings key of the change (section.name)")
    parser.add_argument("--off", default="false", help="the value without the change (JSON, default false)")
    parser.add_argument("--on", default="true", help="the value with the change (JSON, default true)")
    parser.add_argument("--cases", choices=("scripted", "pinned", "all", "tasks", "pairs"), default="scripted")
    parser.add_argument("--live", action="store_true", help="the real model (needed by the pinned cases; GPU)")
    parser.add_argument("--only", nargs="*", default=None, metavar="ID", help="only these case ids (planned as such)")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--user", default=None)
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--arm", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--value", default="", help=argparse.SUPPRESS)
    parser.add_argument("--plan", default="", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.data_dir is None:
        from engine.core.settings import get_settings

        args.data_dir = str(get_settings().paths.data_dir)
    if args.arm:
        return _arm(args)
    if args.cases in ("pinned", "all") and not args.live:
        parser.error("the pinned cases depend on the model: add --live (it uses the GPU)")
    from engine.agents.lab import ab
    from engine.agents.lab import preregistration as prereg
    from engine.agents.lab.lab_files import LabFiles
    from engine.core.ids import new_id, utc_now_iso

    files, started = LabFiles(args.data_dir, args.user), utc_now_iso()
    off_value, on_value = ab.parse_value(args.off), ab.parse_value(args.on)
    cases = [c for c in _cases(args.cases, Path(args.data_dir), args.user) if not args.only or c["id"] in args.only]
    plan = prereg.plan(new_id(), args.switch, off_value, on_value, cases, seed=args.seed, live=args.live,
                       case_kind=args.cases)
    files.write_plan(plan)                            # written down before the first arm starts
    off, on, failed = {}, {}, ""
    try:
        off = _run_arm(args, args.off, plan["id"])
        on = _run_arm(args, args.on, plan["id"])
    except Exception as exc:                          # an arm that could not run: the run is incomplete
        failed = str(exc)
        print(f"A/B incomplete: {failed}", file=sys.stderr)
    problems = prereg.check(plan, files.read_plan(plan["id"]), off, on, incomplete=bool(failed))
    try:
        planned = prereg.planned_sets(plan)
        if args.live and off and on:
            from engine.api.replay_judge import make_judge

            with isolated_engine(offline=False) as services:
                rows = asyncio.run(ab.compare_arms(off, on, make_judge(services), planned))
        else:
            rows = asyncio.run(ab.compare_arms(off, on, None, planned))
    except Exception as exc:
        print(f"A/B could not be compared: {exc}", file=sys.stderr)
        return 2
    verdict = ab.verdict_record(args.switch, off_value, on_value, rows, started_at=started, seed=args.seed,
                                live=args.live, verdict_id=plan["id"], plan=plan, problems=problems)
    path = files.write_verdict(verdict)
    for arm, value in ((off, args.off), (on, args.on)):        # the seeded runs' records (RSN-8/9, RSN-DATA)
        for result in arm.values():
            for line in result.get("records") or []:
                files.add_run({**line, "arm": f"{args.switch}={value}", "verdict_id": plan["id"]})
    if args.json:
        print(json.dumps(verdict, ensure_ascii=False))
    else:
        print(f"A/B {args.switch}: {verdict['decision'].upper()} ({len(rows)} cases; worse {verdict['worse_cases']}, "
              f"better {verdict['better_cases']}, not run {verdict['not_run']}, unseen lost {verdict['unseen_lost']}; "
              f"problems {verdict['problems']}; cost {verdict['cost']})\n{path}")
    if failed:
        return 2
    return 0 if verdict["decision"] == ab.KEEP else 1


if __name__ == "__main__":
    sys.exit(main())
