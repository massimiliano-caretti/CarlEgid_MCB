"""
The harness A/B from start to end, the same code for the live run and the dry run (only Deps differ):

  1. the guard: no chat in progress, nobody asleep (else refused, nothing loaded)
  2. the calibration (harness_ab_calibration) inside the budget
  3. the plan (harness_ab_planner): arms, the balanced task prefix, block size; written to plan.json
  4. block by block (re-planned before each block with the measured times and the time left): the guard (pause,
     or end after pause_max_s), the thermal pause (harness_ab_heat), then every run of the block: a fresh throwaway workspace, the
     arm's runner with its time cap, the traces' integrity check, the hidden tests
  5. the decision (harness_ab_decision) on the complete tasks, summary.json + summary.md (harness_ab_report), with
     the count and the minutes of the heat and chat pauses

The hard stop: a run starts only when its estimate fits before the deadline, and its cap never passes it; a run
the deadline cut is recorded as "deadline" and its task leaves the comparison. Every row goes to rows.jsonl at once,
so whatever happens the result on disk is valid up to the last finished run.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

import harness_ab_planner as planner
from harness_ab_arms import BIG_RESIDENCY, SMALL_RESIDENCY, Arm
from harness_ab_decision import GRADED, decide
from harness_ab_report import write_summary
from harness_ab_tasks import AbTask, balanced_order, unavailable

MIN_RUN_S = 60.0                         # no run starts with less time than this before the deadline
ERRORS_TO_DROP = 2                       # an arm whose runs fail this many times in a row leaves the A/B
CHAT_STARTED = "a chat started"
DEADLINE = "deadline"


@dataclass
class Config:
    arms: list[Arm]
    budget_s: float
    out_dir: Path
    work_root: Path
    seed: int = 0
    tolerance: int = 0
    pause_max_s: float = 600.0
    calibrate_only: bool = False
    label: str = ""
    heat_rule: str = ""                  # the thermal pause's rule as the summary states it (HeatPolicy.describe)
    scenarios: list[tuple[float, float, float]] = field(default_factory=lambda: [(3, 60, 120), (6, 120, 90),
                                                                                  (10, 200, 60)])


@dataclass
class Deps:
    clock: object                         # now() / sleep()
    guard: object                         # start_problems() / busy() / wait_idle() / own_ids
    calibrate: Callable[[dict[str, str]], dict]
    runners: dict[str, object]            # arm kind -> runner with .run(arm, task, work, artifacts, cap, stop)
    prepare: Callable[[AbTask, Path], dict]
    grade: Callable[[AbTask, Path, dict], dict]
    cool_down: Callable[[float], float] = lambda limit_s: 0.0     # the seconds of the heat pause (at most limit_s)
    renew_quiet: Callable[[], None] = lambda: None
    say: Callable[[str], None] = print


class Recorder:
    def __init__(self, out_dir: Path):
        self.out_dir = out_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        self.rows: list[dict] = []
        self.path = out_dir / "rows.jsonl"

    def add(self, row: dict) -> None:
        self.rows.append(row)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")

    def write(self, name: str, data) -> None:
        (self.out_dir / name).write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str), encoding="utf-8")


def probes_of(arms: list[Arm]) -> dict[str, str]:
    """Residency -> the model the calibration times (the first arm of each set of weights)."""
    probes: dict[str, str] = {}
    for arm in arms:
        probes.setdefault(arm.residency, arm.probe_model or arm.model)
    return probes


def arm_sets(arms: list[Arm]) -> list[list[Arm]]:
    """The arms as given and, when D is among them, the same without D (what dropping D would buy)."""
    sets = [arms]
    if any(a.name == "D" for a in arms):
        sets.append([a for a in arms if a.name != "D"])
    return sets


class AbRun:
    def __init__(self, config: Config, deps: Deps, categories: list[str], tasks: list[AbTask]):
        self.config, self.deps, self.categories = config, deps, categories
        self.tasks = {task.key: task for task in tasks}
        self.minutes = {task.key: task.minutes for task in tasks}
        self.record = Recorder(config.out_dir)
        self.clock = deps.clock
        self.deadline = self.clock.now() + config.budget_s
        self.dropped: dict[str, str] = {}
        self.errors_in_row: dict[str, int] = {}
        self.loaded = ""
        self.counter = 0
        self.stop_reason = ""
        self.pauses = {"heat": {"count": 0, "seconds": 0.0, "rule": config.heat_rule},
                       "chat": {"count": 0, "seconds": 0.0}}

    def paused(self, kind: str, seconds: float) -> None:
        if seconds > 0:
            self.pauses[kind]["count"] += 1
            self.pauses[kind]["seconds"] += seconds

    def wait_for_chats(self) -> bool:
        """The guard's pause, counted; False when a chat outlasted pause_max_s (the A/B must end)."""
        waited = self.deps.guard.wait_idle(self.config.pause_max_s, self.deps.say)
        self.paused("chat", self.config.pause_max_s if waited is None else waited)
        return waited is not None

    # ----------------------------------------------------------------------- one run

    def stop_check(self) -> str:
        if self.deps.guard.busy():
            return CHAT_STARTED
        return DEADLINE if self.clock.now() >= self.deadline else ""

    def _one(self, task: AbTask, arm: Arm, cap: float) -> dict:
        self.counter += 1
        name = f"{self.counter:03d}_{arm.name}_{task.key.replace('/', '_')}"
        work_dir, artifacts = self.config.work_root / name, self.config.out_dir / "runs" / name
        artifacts.mkdir(parents=True, exist_ok=True)
        before = self.deps.prepare(task, work_dir)
        try:
            outcome = self.deps.runners[arm.kind].run(arm, task, work_dir, artifacts, cap, self.stop_check)
            if outcome.get("status") == "ran" and not outcome.get("integrity"):
                graded = self.deps.grade(task, work_dir, before)
                (artifacts / "check.txt").write_text(str(graded.get("output") or ""), encoding="utf-8")
                outcome = {**outcome, "passed": bool(graded.get("passed")), "check": {
                    k: graded.get(k) for k in ("target_ok", "regression_ok", "not_run", "mutation") if k in graded}}
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)       # the A/B's own throwaway copy
        return outcome

    def run_task_arm(self, task: AbTask, arm: Arm, planned_cap: float) -> None:
        for attempt in (1, 2):
            left = self.deadline - self.clock.now() - planner.GRADE_S
            cap = min(planned_cap, left)
            outcome = self._one(task, arm, cap)
            if outcome.get("status") == "aborted" and outcome.get("abort_reason") == CHAT_STARTED and attempt == 1:
                self.deps.say(f"    {arm.name} on {task.key}: stopped, a chat started")
                if not self.wait_for_chats():
                    self.stop_reason = "a chat stayed active longer than the pause allows"
                    break
                continue
            break
        status = self._status(outcome, cap < planned_cap)
        row = {"task": task.key, "category": task.category, "arm": arm.name, "model": arm.model, "status": status,
               "attempt": attempt, "cap_s": round(cap), "passed": bool(outcome.get("passed")), **{
                   k: outcome.get(k) for k in ("seconds", "tokens_in", "tokens_out", "steps", "timed_out", "models",
                                               "tool_set", "integrity", "abort_reason", "errors", "check",
                                               "resolved_model", "exit_code", "harness")
                   if outcome.get(k) not in (None, "", [])}}
        self.record.add(row)
        self.loaded = arm.residency
        self._after(arm, task, row)

    @staticmethod
    def _status(outcome: dict, cut_by_deadline: bool) -> str:
        if outcome.get("status") == "aborted":
            return "aborted"
        if outcome.get("status") != "ran":
            return "error"
        if outcome.get("integrity"):
            return "invalid"
        if outcome.get("timed_out") and cut_by_deadline:
            return DEADLINE
        return GRADED

    def _after(self, arm: Arm, task: AbTask, row: dict) -> None:
        state = row["status"]
        if state == "invalid":
            self.dropped[arm.name] = f"invalid run on {task.key}: {row.get('integrity')}"
        self.errors_in_row[arm.name] = self.errors_in_row.get(arm.name, 0) + 1 if state == "error" else 0
        if self.errors_in_row[arm.name] >= ERRORS_TO_DROP:
            self.dropped[arm.name] = f"{ERRORS_TO_DROP} failed runs in a row: {'; '.join(row.get('errors') or [])}"
        if state in (GRADED, DEADLINE) and row.get("seconds") is not None:
            self.estimator.record(arm, row["seconds"], task.minutes)
        mark = {"graded": "PASS" if row["passed"] else "fail"}.get(state, state.upper())
        self.deps.say(f"    {arm.name:<2} {task.key:<40} {mark:<8} {row.get('seconds', 0) or 0:>6.0f} s")
        if arm.name in self.dropped:
            self.deps.say(f"    arm {arm.name} leaves the A/B: {self.dropped[arm.name]}")

    # ----------------------------------------------------------------------- the whole A/B

    def active(self) -> list[Arm]:
        return [arm for arm in self.config.arms if arm.name in self.planned and arm.name not in self.dropped]

    def start(self) -> dict | None:
        """Guard, calibration and the first plan; a dict = the A/B ends here (refused, failed or calibrate-only)."""
        problems = self.deps.guard.start_problems()
        if problems:
            result = {"refused": problems}
            self.record.write("refused.json", result)
            return result
        available = [t for t in self.tasks.values() if not unavailable(t)]
        self.left_out = {t.key: unavailable(t) for t in self.tasks.values() if unavailable(t)}
        self.ordered = [t.key for t in balanced_order(available, self.categories, self.config.seed)]
        probes = probes_of(self.config.arms)
        try:
            calibration = self.deps.calibrate(probes)
        except RuntimeError as exc:
            result = {"failed": str(exc)}
            self.record.write("calibration.json", result)
            return result
        self.record.write("calibration.json", calibration)
        self.loaded = list(probes)[0] if len(probes) > 1 else list(probes)[-1]
        self.switch_s = calibration["switch_s"]
        self.estimator = planner.Estimator(calibration["speeds"])
        first = planner.make_plan(self.ordered, self.minutes, self.config.arms, self.estimator,
                                  self.deadline - self.clock.now(), self.switch_s, min_tasks=len(self.categories),
                                  loaded=self.loaded)
        self.planned = set(first.arms)
        self.dropped.update(first.dropped_arms)
        self.record.write("plan.json", {**first.as_dict(), "order": self.ordered, "left_out": self.left_out,
                                        "budget_s": self.config.budget_s, "calibration_s": calibration["seconds"]})
        self.deps.say(f"  plan: {len(first.tasks)} task(s) x arms {', '.join(first.arms)}, blocks of "
                      f"{first.block_size}, about {first.estimate_s / 60:.0f} min")
        if self.config.calibrate_only or not first.tasks:
            return self.finish("calibrate-only" if self.config.calibrate_only else "no task fits the budget")
        return None

    def run(self) -> dict:
        ended = self.start()
        if ended is not None:
            return ended
        started: list[str] = []
        block_index = 0
        while not self.stop_reason:
            arms = [replace(arm, required=True) for arm in self.active()]    # an arm in the plan stays to the end
            left = [key for key in self.ordered if key not in started]
            plan = planner.make_plan(left, self.minutes, arms, self.estimator, self.deadline - self.clock.now(),
                                     self.switch_s, loaded=self.loaded, reserve_s=planner.GRADE_S)
            if not plan.tasks or not arms:
                self.stop_reason = self.stop_reason or ("every planned task done" if not left else
                                                        "the time left fits no further task on every arm")
                break
            block = plan.tasks[:plan.block_size]
            if not self.wait_for_chats():
                self.stop_reason = "a chat stayed active longer than the pause allows"
                break
            self.paused("heat", self.deps.cool_down(max(0.0, self.deadline - self.clock.now())))
            self.deps.renew_quiet()
            self.deps.say(f"  block {block_index + 1}: {', '.join(block)}")
            for task_key, arm_name in planner.schedule(block, arms, len(block), self.loaded, block_index):
                arm = next(a for a in arms if a.name == arm_name)
                if arm.name in self.dropped or self.stop_reason:
                    continue
                estimate = self.estimator.seconds(arm, self.minutes[task_key])
                if self.deadline - self.clock.now() < max(MIN_RUN_S, estimate) + planner.GRADE_S:
                    self.stop_reason = "hard stop: the next run does not fit before the deadline"
                    break
                self.run_task_arm(self.tasks[task_key], arm, planner.cap_seconds(estimate))
            started += block
            block_index += 1
        return self.finish(self.stop_reason)

    def finish(self, reason: str) -> dict:
        arms = [a.name for a in self.config.arms if a.name in getattr(self, "planned", set()) and a.name not in self.dropped]
        categories = {task.key: task.category for task in self.tasks.values()}
        decision = decide(self.record.rows, arms, categories, self.config.tolerance)
        summary = {"label": self.config.label, "ended": reason, "budget_s": self.config.budget_s,
                   "used_s": round(self.config.budget_s - (self.deadline - self.clock.now())),
                   "arms": {a.name: {"label": a.label, "model": a.model, "kind": a.kind, "dialect": a.dialect,
                                     "standard_only": a.standard_only} for a in self.config.arms},
                   "dropped_arms": self.dropped, "left_out_tasks": getattr(self, "left_out", {}),
                   "runs": len(self.record.rows), "decision": decision,
                   "pauses": {kind: {**value, "seconds": round(value["seconds"])} for kind, value in self.pauses.items()}}
        if getattr(self, "estimator", None) is not None and any(a.residency == BIG_RESIDENCY for a in self.config.arms):
            today = self.estimator.speeds.get(SMALL_RESIDENCY) or next(iter(self.estimator.speeds.values()))
            summary["scenarios"] = []
            for arms in arm_sets(self.config.arms):
                summary["scenarios"] += planner.scenario_table(self.ordered, self.minutes, arms, self.config.budget_s,
                                                               600.0, self.config.scenarios, today,
                                                               min_tasks=len(self.categories))
        self.record.write("summary.json", summary)
        write_summary(self.config.out_dir / "summary.md", summary)
        return summary


def run_ab(config: Config, deps: Deps, categories: list[str], tasks: list[AbTask]) -> dict:
    return AbRun(config, deps, categories, tasks).run()
