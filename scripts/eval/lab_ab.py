"""
Propose -> A/B -> keep only if better (LAB-1, engine/agents/lab/ab.py, docs/LAB.md): a candidate change behind a
switch (an existing settings key) runs the lab's cases with the switch OFF and ON, each arm in its own isolated engine
(a child process: the switch is set before the engine is built), the same model, the same seeds; the two results of
each case are compared with SG-4's compare and the verdict is written to <data>/lab/<user>/ab/<id>.json.

    python scripts/eval/lab_ab.py --switch agent.finish_when_green                 scripted cases, offline (no model)
    python scripts/eval/lab_ab.py --switch agent.x --off 2 --on 3 --cases all --live   + the pinned SG-4 cases on
                                                                                   their model (GPU; the owner's go)

Decision: reject (a case worse on any quality dimension), inconclusive (a case did not run on one arm), keep (none
worse, one better), no_gain (all the same). Cost apart. Exit 0 keep, 1 reject / no_gain / inconclusive, 2 error.
Tooling only: nothing is changed by itself.
"""

from __future__ import annotations

import argparse
import asyncio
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
    return {"scripted": scripted, "pinned": pinned, "all": scripted + pinned}[kind]


def _arm(args) -> int:
    """One arm in this process: the cases on an isolated engine with the switch set; the results as JSON."""
    from engine.agents.chat.runner import ChatRunner
    from engine.agents.lab import ab

    value = ab.parse_value(args.value)
    cases = _cases(args.cases, Path(args.data_dir), args.user)
    with isolated_engine(offline=not args.live, overrides={args.switch: value}) as services:
        results = asyncio.run(ab.run_arm(services, ChatRunner(services), cases, seed=args.seed))
    print(json.dumps(results, ensure_ascii=False, default=str))
    return 0


def _run_arm(args, value: str) -> dict:
    command = [sys.executable, str(Path(__file__).resolve()), "--arm", "--switch", args.switch, "--value", value,
               "--cases", args.cases, "--data-dir", str(args.data_dir), "--seed", str(args.seed)]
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
    parser.add_argument("--cases", choices=("scripted", "pinned", "all"), default="scripted")
    parser.add_argument("--live", action="store_true", help="the real model (needed by the pinned cases; GPU)")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--user", default=None)
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--arm", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--value", default="", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.data_dir is None:
        from engine.core.settings import get_settings

        args.data_dir = str(get_settings().paths.data_dir)
    if args.arm:
        return _arm(args)
    if args.cases != "scripted" and not args.live:
        parser.error("the pinned cases depend on the model: add --live (it uses the GPU)")
    from engine.agents.lab import ab
    from engine.agents.lab.lab_files import LabFiles
    from engine.core.ids import utc_now_iso

    started = utc_now_iso()
    try:
        off, on = _run_arm(args, args.off), _run_arm(args, args.on)
        if args.live:
            from engine.api.replay_judge import make_judge

            with isolated_engine(offline=False) as services:
                rows = asyncio.run(ab.compare_arms(off, on, make_judge(services)))
        else:
            rows = asyncio.run(ab.compare_arms(off, on))
    except Exception as exc:
        print(f"A/B could not run: {exc}", file=sys.stderr)
        return 2
    verdict = ab.verdict_record(args.switch, ab.parse_value(args.off), ab.parse_value(args.on), rows,
                                started_at=started, seed=args.seed, live=args.live)
    path = LabFiles(args.data_dir, args.user).write_verdict(verdict)
    if args.json:
        print(json.dumps(verdict, ensure_ascii=False))
    else:
        print(f"A/B {args.switch}: {verdict['decision'].upper()} ({len(rows)} cases; worse {verdict['worse_cases']}, "
              f"better {verdict['better_cases']}, not run {verdict['not_run']}; cost {verdict['cost']})\n{path}")
    return 0 if verdict["decision"] == ab.KEEP else 1


if __name__ == "__main__":
    sys.exit(main())
