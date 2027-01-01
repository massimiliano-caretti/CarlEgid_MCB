"""
The dry run's stand-ins (no engine, no model, no harness, no GPU): a fake agent that "solves" a task by applying its
reference solution with a per-arm, per-category chance fixed by a hash (the same every run), spends the seconds the
planner's formula gives (times a hashed jitter) on the VIRTUAL clock, and a quick grader that compares the workspace
with the reference solution. The whole pipeline (calibration, plan, guard, order, caps, deadline, grading, decision,
report) runs as in a live A/B, in seconds.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from harness_ab_arms import ENGINE, Arm, integrity_problem, tool_set_of
from harness_ab_lean import FULL, LEAN
from harness_ab_planner import Estimator
from harness_ab_tasks import AbTask, apply_solution

# Chance of solving per arm (the dry run's made-up skills: they exercise the decision rule, they predict nothing)
SKILLS = {"A": 0.55, "B": 0.6, "C": 0.75, "D": 0.7, "E": 0.6, "B2": 0.55, "L": 0.6}
FAKE_TOOLS = {"carlegid": {"read_file", "run_shell", "edit_file", "find_tools", "update_todos"},
              "dual": {"read", "bash", "edit", "write", "git_diff"}, "standard_only": {"read", "bash", "edit", "write"},
              LEAN: {"read_file", "run_shell", "edit_file", "run_tests"}}


def _unit(*parts: str) -> float:
    """A number in [0, 1) fixed by the parts."""
    return int(hashlib.sha256(":".join(parts).encode()).hexdigest()[:12], 16) / float(16 ** 12)


class FakeRunner:
    def __init__(self, clock, estimator: Estimator, broken_arms: tuple[str, ...] = ()):
        self.clock, self.estimator, self.broken = clock, estimator, set(broken_arms)

    def run(self, arm: Arm, task: AbTask, work_dir: Path, artifacts: Path, cap_s: float, should_stop) -> dict:
        reason = should_stop()
        if reason:
            return {"status": "aborted", "abort_reason": reason, "seconds": 0.0}
        seconds = self.estimator.formula(arm, task.minutes) * (0.6 + _unit("time", arm.name, task.key))
        timed_out = seconds > cap_s
        seconds = min(seconds, cap_s)
        self.clock.advance(seconds)
        if not timed_out and _unit("solve", arm.name, task.key) < SKILLS.get(arm.name, 0.5):
            apply_solution(task, work_dir)
        broken = arm.name in self.broken             # its traces say the request's fields were ignored
        tools = FAKE_TOOLS["carlegid" if broken else LEAN if arm.profile == LEAN else arm.expected_tools]
        profile = None if arm.kind != ENGINE else FULL if broken or not arm.profile else arm.profile
        models = {arm.model}
        return {"status": "ran", "seconds": round(seconds, 1), "tokens_in": int(seconds * 40),
                "tokens_out": int(seconds * 3), "steps": 4 + int(_unit("steps", arm.name, task.key) * 12),
                "timed_out": timed_out, "models": sorted(models), "tool_set": tool_set_of(tools), "harness": profile,
                "integrity": integrity_problem(arm, models, tools, profile), "errors": []}


def solution_grade(task: AbTask, work_dir: Path, before: dict[str, str]) -> dict:
    """passed = every file of the reference solution is in the workspace as the solution has it (and .deleted gone)."""
    source = task.task.path / "solution"
    deleted = source / ".deleted"
    gone = all(not (work_dir / name).exists() for name in (deleted.read_text().split() if deleted.is_file() else []))
    same = all((work_dir / p.relative_to(source)).is_file()
               and (work_dir / p.relative_to(source)).read_bytes() == p.read_bytes()
               for p in source.rglob("*") if p.is_file() and p.name != ".deleted")
    return {"passed": bool(gone and same), "output": "fake grade: the workspace " + ("matches" if gone and same
                                                                                   else "differs from")
            + " the reference solution"}
