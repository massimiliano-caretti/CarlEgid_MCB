"""
Trial PC-7.5, reduced (scripts/trials/run_all.py): scripts/bench/team_vs_single.py on TASKS x ARMS plus ONE
resume probe (RESUME_ARM), every task budget times BUDGET_SCALE, on the trials' staging engine (the runner passes
--tasks, --arms and --budget-scale to fit the 5 hours: one task, single against team). A thin wrapper: the
plan, the runs, the summary and the rule are team_vs_single's own (plan, BenchRunner, execute, summarize, decide);
only the selection, the live-chat guard around each run and the staging copy's part are added here.

The team arm is the persistent project coordinator (team_project_arm.py). Its resume probe is a restart of the
trials' staging engine (StagingRestart: scripts/dev/staging.py stop, then start, on the same copy and data) followed
by `run` on the same project; its candidate patches are read from the staging copy's data folder (read only). Every
run's time to the first valid patch comes from checkpoints verified after it (team_checkpoints.py); the end-of-run
time stays the upper bound.

The guard is the coding bench's (live_chat_guard.py): before each run it waits while a chat runs on the live CarlEgid;
a run a live chat overlapped had its staging turn stopped (yielded) and is run again, at most MAX_RERUNS times.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trial_common as common  # noqa: E402

TASKS = ("01_invoice_rounding", "03_inventory_reservations")
ARMS = ("single", "delegated", "team")
RESUME_ARM = "team"
BUDGET_SCALE = 0.5
MAX_RERUNS = 2
STAGING_TOOL = common.ROOT / "scripts" / "dev" / "staging.py"


def reduced_plan(tvs, budget_of: dict | None = None, tasks: tuple[str, ...] = TASKS, arms: tuple[str, ...] = ARMS,
                 scale: float = BUDGET_SCALE) -> list:
    runs = tvs.plan(1, list(tasks), True, budget_of=budget_of, scale=scale)
    return [run for run in runs if (run.arm in arms and not run.resume)
            or (run.resume and run.arm == RESUME_ARM and RESUME_ARM in arms)]


class Guarded:
    """team_vs_single's runner with the live-chat guard around each run (a yielded run is run again)."""

    def __init__(self, runner, guard):
        self.runner, self.guard = runner, guard
        self.yielded = 0

    def __call__(self, run) -> dict:
        result: dict = {}
        for _ in range(MAX_RERUNS + 1):
            pause = self.guard.task_started()
            result = self.runner(run) or {}
            fields = self.guard.row_fields(pause)
            if not fields.get("live_yielded"):
                return result
            self.yielded += 1
        return {**result, "passed": None, "skipped": "yielded to a live chat every time"}


class StagingRestart:
    """The trials' staging engine stopped and started again (the same copy, data and ports: scripts/dev/staging.py);
    available only in a staging copy's environment (trial_common.staging_config)."""

    def __init__(self, env: dict | None = None, run=subprocess.run, python: str = sys.executable):
        config = common.staging_config(env)
        self.stage = config.parents[1] if config is not None else None
        self.run, self.python = run, python
        self.restarts = 0

    @property
    def available(self) -> bool:
        return self.stage is not None

    def command(self, action: str) -> list[str]:
        extra = ["--no-interface"] if action == "start" else []
        return [self.python, str(STAGING_TOOL), action, *extra, "--root", str(self.stage.parent),
                "--name", self.stage.name]

    def __call__(self) -> None:
        if self.stage is None:
            raise RuntimeError("not a staging copy: no engine restart")
        for action in ("stop", "start"):
            done = self.run(self.command(action), capture_output=True, text=True, timeout=600, cwd=str(common.ROOT))
            if done.returncode != 0:
                raise RuntimeError(f"staging.py {action} exited {done.returncode}: {done.stdout[-300:]}")
        self.restarts += 1


def numbers_of(tvs, rows: list[dict]) -> dict:
    table = tvs.summarize(rows)
    decision = tvs.decide(table)
    times = tvs.valid_times(rows)
    per_arm = {}
    for arm in sorted({row["arm"] for row in rows}, key=tvs.ARMS.index):
        mine = [row for row in rows if row["arm"] == arm and not row["resume"]]
        resumed = [row for row in rows if row["arm"] == arm and row["resume"]]
        per_arm[arm] = {"passed": sum(1 for row in mine if row.get("passed")), "runs": len(mine),
                        "false_done": sum(1 for row in mine if row.get("false_done")),
                        "first_valid_s": (times.get(arm) or {}).get("first_valid_s"),
                        "end_s": (times.get(arm) or {}).get("end_s"),
                        **({"resume_passed": bool(resumed[0].get("passed")),
                            "resume_restarted": bool(resumed[0].get("resumed"))} if resumed else {})}
    return {"arms": per_arm, "decision": decision}


def main(argv: list[str] | None = None) -> int:
    parser = common.parser(__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, required=True, help="the rows (.jsonl); the summary beside it (.md)")
    parser.add_argument("--tasks", nargs="+", default=list(TASKS), help="suite v2 task ids (team_vs_single.TASKS)")
    parser.add_argument("--arms", nargs="+", default=list(ARMS), choices=ARMS)
    parser.add_argument("--budget-scale", type=float, default=BUDGET_SCALE, help="every task budget times this")
    args = parser.parse_args(argv)
    common.check_engine(args.engine)
    import team_vs_single as tvs
    from coding_bench_env import check_gpu_free, environment_facts
    from live_chat_guard import bench_guard

    runs = reduced_plan(tvs, tasks=tuple(args.tasks), arms=tuple(args.arms), scale=args.budget_scale)
    print(tvs.render_plan(runs, args.model), flush=True)
    if not check_gpu_free(environment_facts(), False):
        common.write_facts(args.facts, "failed", {}, "the GPU is held by an unexpected process: not started")
        return 1
    common.finish_on_sigterm()
    guard = bench_guard(args.engine)
    restart = StagingRestart(dict(os.environ))
    runner = Guarded(tvs.BenchRunner(args.engine, args.model, args.work / "work", args.work / "runs",
                                     data_dir=common.staging_data_dir(), restart=restart if restart.available
                                     else None), guard)
    rows: list[dict] = []
    try:
        rows = tvs.execute(runs, runner, args.out)
    finally:
        guard.close()
        if not rows and args.out.exists():                 # stopped at its cap: the rows written so far
            rows = [json.loads(line) for line in args.out.read_text(encoding="utf-8").splitlines() if line.strip()]
        numbers = {**numbers_of(tvs, rows), "runs_done": len(rows), "runs_planned": len(runs),
                   "yielded_reruns": runner.yielded, "engine_restarts": restart.restarts}
        text = f"{len(rows)} of {len(runs)} runs; " + ", ".join(
            f"{arm} {v['passed']}/{v['runs']} passed, first valid {v['first_valid_s']} s (end {v['end_s']} s)"
            for arm, v in numbers["arms"].items())
        table = tvs.summarize(rows)
        args.out.with_suffix(".md").write_text(
            f"# PC-7.5 reduced ({args.model})\n\n{tvs.render_summary(table, tvs.decide(table))}\n\n"
            f"{tvs.render_valid_times(tvs.valid_times(rows))}\n\n"
            f"Reduced: {len(args.tasks)} task(s), arms {', '.join(args.arms)}, one resume probe (the team's project "
            f"across a staging engine restart), budgets x {args.budget_scale:g}. An indication, not a claim.\n",
            encoding="utf-8")
        common.write_facts(args.facts, "passed" if len(rows) == len(runs) else "failed", numbers, text)
    print(text, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
