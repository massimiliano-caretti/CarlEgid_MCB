"""
Trial PC-7.5, reduced (scripts/trials/run_all.py): scripts/bench/team_vs_single.py on TASKS x its three arms plus ONE
resume probe (RESUME_ARM), every task budget times BUDGET_SCALE, on the trials' staging engine. A thin wrapper: the
plan, the runs, the summary and the rule are team_vs_single's own (plan, BenchRunner, execute, summarize, decide);
only the selection and the live-chat guard around each run are added here.

The guard is the coding bench's (live_chat_guard.py): before each run it waits while a chat runs on the live CarlEgid;
a run a live chat overlapped had its staging turn stopped (yielded) and is run again, at most MAX_RERUNS times.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trial_common as common  # noqa: E402

TASKS = ("01_invoice_rounding", "03_inventory_reservations")
RESUME_ARM = "team"
BUDGET_SCALE = 0.5
MAX_RERUNS = 2


def reduced_plan(tvs, budget_of: dict | None = None) -> list:
    runs = tvs.plan(1, list(TASKS), True, budget_of=budget_of, scale=BUDGET_SCALE)
    return [run for run in runs if not run.resume or run.arm == RESUME_ARM]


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


def numbers_of(tvs, rows: list[dict]) -> dict:
    table = tvs.summarize(rows)
    decision = tvs.decide(table)
    per_arm = {}
    for arm in tvs.ARMS:
        mine = [row for row in rows if row["arm"] == arm and not row["resume"]]
        resumed = [row for row in rows if row["arm"] == arm and row["resume"]]
        per_arm[arm] = {"passed": sum(1 for row in mine if row.get("passed")), "runs": len(mine),
                        "false_done": sum(1 for row in mine if row.get("false_done")),
                        **({"resume_passed": bool(resumed[0].get("passed"))} if resumed else {})}
    return {"arms": per_arm, "decision": decision}


def main(argv: list[str] | None = None) -> int:
    parser = common.parser(__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, required=True, help="the rows (.jsonl); the summary beside it (.md)")
    args = parser.parse_args(argv)
    common.check_engine(args.engine)
    import team_vs_single as tvs
    from coding_bench_env import check_gpu_free, environment_facts
    from live_chat_guard import bench_guard

    runs = reduced_plan(tvs)
    print(tvs.render_plan(runs, args.model), flush=True)
    if not check_gpu_free(environment_facts(), False):
        common.write_facts(args.facts, "failed", {}, "the GPU is held by an unexpected process: not started")
        return 1
    common.finish_on_sigterm()
    guard = bench_guard(args.engine)
    runner = Guarded(tvs.BenchRunner(args.engine, args.model, args.work / "work", args.work / "runs"), guard)
    rows: list[dict] = []
    try:
        rows = tvs.execute(runs, runner, args.out)
    finally:
        guard.close()
        if not rows and args.out.exists():                 # stopped at its cap: the rows written so far
            rows = [json.loads(line) for line in args.out.read_text(encoding="utf-8").splitlines() if line.strip()]
        numbers = {**numbers_of(tvs, rows), "runs_done": len(rows), "runs_planned": len(runs),
                   "yielded_reruns": runner.yielded}
        text = f"{len(rows)} of {len(runs)} runs; " + ", ".join(
            f"{arm} {v['passed']}/{v['runs']} passed" for arm, v in numbers["arms"].items())
        table = tvs.summarize(rows)
        args.out.with_suffix(".md").write_text(
            f"# PC-7.5 reduced ({args.model})\n\n{tvs.render_summary(table, tvs.decide(table))}\n\n"
            "Reduced: 2 tasks, one resume probe, half budgets. An indication, not a claim.\n", encoding="utf-8")
        common.write_facts(args.facts, "passed" if len(rows) == len(runs) else "failed", numbers, text)
    print(text, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
