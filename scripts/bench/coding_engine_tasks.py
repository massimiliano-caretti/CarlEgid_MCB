"""
Stage 2 of coding_engine_ab.py: whole development tasks, CarlEgid with one model on one engine per arm, against the
baseline arm, every task `repeats` times on every arm.

The order (schedule): the tasks in blocks; the arms' order is reversed from one block to the next and from one repeat to
the next, so no arm is always the first on a warm or a cold machine; two neighbouring blocks of one arm share a staging
copy. The first `sure` tasks fit the time limit at their very longest; the others run after them, only while the limit
allows, and count only when every arm had every repeat.

A run is one invocation of run_coding_bench.py for one task on the arm's staging copy, its model loaded before the task
starts. A run that somebody's chat or another program disturbed is void and taken again once.

The verdict (verdict), per question, against the baseline, on the tasks with every repeat on both arms:
  speed   the same weights: "candidate" only when the seconds per task fall by at least `min_seconds_gain` (median) with
          the exact sign-flip interval over the tasks wholly below 0, and no more than `max_runs_lost` resolved runs lost
  model   other weights: "candidate" only when at least `min_runs_gained` more runs are resolved, no task that the
          baseline always resolved is always lost, and no more false done
"""

from __future__ import annotations

import math
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT, ROOT / "scripts" / "bench"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
from bench_run_record import time_totals  # noqa: E402
from coding_engine_machine import CALM_S  # noqa: E402
from coding_vs_openhands_plan import CARLEGID_GRACE_S, RESTAGE_S  # noqa: E402
from engine.maintenance.evaluation import stats  # noqa: E402

FINAL = ("measured", "not measured")
KEPT = ("passed", "seconds", "false_done", "claimed_done", "timed_out", "output_tokens", "prompt_tokens", "steps",
        "tool_errors", "stop_reason", "resolved_model", "check_not_run", "peak_vram_mb")


def sure_tasks(plan: dict, arms: int) -> int:
    """How many tasks fit the limit at their very longest with this many arms."""
    return plan["tasks"]["sure"][arms]


def schedule(arms: list[str], tasks: list[str], repeats: int, block: int) -> list[tuple[str, list[tuple[str, int]]]]:
    """[(arm, [(task, repeat)...])] in the order they run, neighbouring blocks of one arm joined."""
    found: list[tuple[str, list[tuple[str, int]]]] = []
    blocks = [tasks[start:start + block] for start in range(0, len(tasks), block)]
    for repeat in range(1, repeats + 1):
        for index, chosen in enumerate(blocks):
            for arm in arms if (repeat - 1 + index) % 2 == 0 else arms[::-1]:
                runs = [(task, repeat) for task in chosen]
                if found and found[-1][0] == arm:
                    found[-1][1].extend(runs)
                else:
                    found.append((arm, runs))
    return found


def segments(plan: dict, arms: list[str]) -> list[tuple[str, list[tuple[str, int]]]]:
    """The sure tasks first, then the others."""
    rule, sure = plan["tasks"], sure_tasks(plan, len(arms))
    return [segment for part in (rule["order"][:sure], rule["order"][sure:])
            for segment in schedule(arms, part, rule["repeats"], rule["block"])]


def run_longest_s(plan: dict) -> float:
    return plan["tasks"]["budget_s"] + CARLEGID_GRACE_S


def start_longest_s(plan: dict) -> float:
    """A staging copy started, its model loaded, one look at the machine."""
    return RESTAGE_S + plan["tasks"]["load_s"] + CALM_S


def longest_s(plan: dict, arms: list[str], sure_only: bool = True) -> float:
    """The very longest the stage can take: every run to its cap, then its grace."""
    rule = plan["tasks"]
    chosen = schedule(arms, rule["order"][:sure_tasks(plan, len(arms))], rule["repeats"], rule["block"]) if sure_only \
        else segments(plan, arms)
    return sum(start_longest_s(plan) + len(runs) * run_longest_s(plan) for _arm, runs in chosen)


def kept(row: dict) -> dict:
    """The numbers of a bench row this stage keeps."""
    calls = (row.get("timing") or {}).get("per_call")
    return {**{key: row.get(key) for key in KEPT}, "call_times": time_totals(calls) if calls else None}


class TaskStage:
    """`stage`: start(arm) (a staging copy with the arm's settings, its model loaded), task(arm, task, label) -> the
    bench's row or None, stop(). `lab`: the run's rows, guards and time (coding_engine_ab.Lab)."""

    def __init__(self, plan: dict, arms: dict, names: list[str], stage, lab):
        self.plan, self.arms, self.names, self.stage, self.lab = plan, arms, names, stage, lab

    def done(self, arm: str, task: str, repeat: int) -> bool:
        return any((row["arm"], row["task"], row["repeat"]) == (arm, task, repeat) and row["status"] in FINAL
                   for row in self.lab.rows("tasks"))

    def run(self) -> str:
        """'' = every run had its turn; else why the stage ended early."""
        for name, runs in segments(self.plan, self.names):
            todo = [run for run in runs if not self.done(name, *run)]
            if not todo:
                continue
            if self.lab.total_left() < start_longest_s(self.plan) + run_longest_s(self.plan):
                return "the run's time limit"
            try:
                if not self.started(self.arms[name], todo):
                    continue
                for task, repeat in todo:
                    if self.lab.total_left() < run_longest_s(self.plan):
                        return "the run's time limit"
                    self.one(self.arms[name], task, repeat)
            finally:
                self.stage.stop()
        return ""

    def started(self, arm, todo: list[tuple[str, int]]) -> bool:
        """The arm's staging copy is up with its model loaded; if not, its runs are not measured and the others go on
        (a resumed run tries them again)."""
        try:
            self.stage.start(arm)
        except Exception as exc:  # noqa: BLE001 - an arm that does not start is that arm's result, not the run's end
            why = f"{type(exc).__name__}: {exc}"[:300]
            self.lab.log(f"{arm.name} did not start: {why}")
            for task, repeat in todo:
                self.lab.write("tasks", {"arm": arm.name, "task": task, "repeat": repeat, "status": "not started", "why": why})
            return False
        return True

    def one(self, arm, task: str, repeat: int) -> None:
        def work(attempt: int) -> dict:
            row = self.stage.task(arm, task, f"{self.lab.run}-{arm.name}-r{repeat}-t{attempt}")
            if row is None:
                return {"status": "not measured", "why": "the bench gave no graded row"}
            found = kept(row)
            if found["resolved_model"] not in (None, arm.model):
                return {**found, "status": "not measured", "why": f"answered by {found['resolved_model']}"}
            return found
        self.lab.measure_task({"arm": arm.name, "task": task, "repeat": repeat}, work, run_longest_s(self.plan))


# --------------------------------------------------------------------------- #
# The verdict
# --------------------------------------------------------------------------- #

def paired(plan: dict, rows: list[dict], arm: str) -> dict[str, tuple[list[dict], list[dict]]]:
    """{task: (the baseline's rows, the arm's)} of the tasks with every repeat measured on both."""
    found = {}
    for task in plan["tasks"]["order"]:
        both = tuple([row for row in rows if row["arm"] == name and row["task"] == task and row["status"] == "measured"
                      and not row.get("check_not_run")] for name in (plan["baseline"], arm))
        if all(len(side) == plan["tasks"]["repeats"] for side in both):
            found[task] = both
    return found


def verdict(plan: dict, rows: list[dict], question: str, arm: str) -> dict:
    limits, pairs = plan["thresholds"], paired(plan, rows, arm)
    found: dict = {"arm": arm, "tasks": len(pairs), "verdict": "not measured"}
    if not pairs:
        return found

    def total(side: int, key: str) -> int:
        return sum(bool(row.get(key)) for both in pairs.values() for row in both[side])
    seconds = {task: [statistics.mean(max(1.0, float(row["seconds"] or 0)) for row in side) for side in both]
               for task, both in pairs.items()}
    logs = [math.log(mine / base) for base, mine in seconds.values()]
    interval = stats.sign_flip_mean(logs, confidence=plan["analysis"]["confidence"])["ci"]
    lost = [task for task, (base, mine) in pairs.items()
            if all(row["passed"] for row in base) and not any(row["passed"] for row in mine)]
    found |= {"runs": len(pairs) * plan["tasks"]["repeats"], "resolved": [total(0, "passed"), total(1, "passed")],
              "false_done": [total(0, "false_done"), total(1, "false_done")], "lost_tasks": lost,
              "seconds": {task: [round(value, 1) for value in item] for task, item in seconds.items()},
              "seconds_ratio": round(math.exp(statistics.median(logs)), 3),
              "seconds_ratio_ci": [round(math.exp(value), 3) for value in interval] if interval else None}
    if len(pairs) < limits["min_tasks"]:
        return found
    if question == "ceiling":                  # which tasks are in reach at all: named, never a win of an arm
        solved = [{task for task, both in pairs.items() if any(row["passed"] for row in both[side])} for side in (0, 1)]
        nobody = [task for task in pairs if task not in solved[0] | solved[1]]
        return {**found, "solved": [sorted(names) for names in solved], "by_nobody": nobody,
                "verdict": f"{len(pairs) - len(nobody)} of {len(pairs)} in reach"}
    gained = found["resolved"][1] - found["resolved"][0]
    worse_claims = found["false_done"][1] - found["false_done"][0]
    if -gained > limits["max_runs_lost"] or worse_claims > limits["max_false_done_rise"]:
        name = "harm"
    elif question == "speed":
        faster = found["seconds_ratio"] <= 1 - limits["min_seconds_gain"] and interval is not None and interval[1] < 0
        name = "harm" if interval is not None and interval[0] > 0 else "candidate" if faster else "not shown"
    else:
        name = "candidate" if gained >= limits["min_runs_gained"] and not lost and worse_claims <= 0 else "not shown"
    return {**found, "verdict": name}


def format_verdict(question: str, item: dict) -> str:
    if "resolved" not in item:
        return f"  {question}: {item['arm']}: NOT MEASURED (no task with every repeat on both arms)"
    base, mine = item["resolved"]
    return (f"  {question}: {item['arm']}: {item['verdict'].upper()} over {item['tasks']} tasks: resolved runs {mine} against "
            f"{base} of {item['runs']}, false done {item['false_done'][1]} against {item['false_done'][0]}, seconds x "
            f"{item['seconds_ratio']} {item['seconds_ratio_ci'] or '(too few tasks for an interval)'}"
            + (f"; solved by nobody: {', '.join(item['by_nobody']) or 'none'}" if "by_nobody" in item else ""))


__all__ = ["TaskStage", "format_verdict", "kept", "longest_s", "paired", "run_longest_s", "schedule", "segments",
           "start_longest_s", "sure_tasks", "verdict"]
