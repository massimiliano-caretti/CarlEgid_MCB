"""
PC-7.5's team arm through the persistent project coordinator (engine/agents/projects/, /api/projects/agents): the
task's prompt becomes a project's goal on the task's working copy, with a fixed team plan (TEAM_PLAN: explore, fix,
test, each in its own worktree, the explorer reading only) and ONE shared budget, the run's budget in working seconds.
When the project ends, its integrated patch is applied (its own checks are not the judge: `unverified` is said
explicitly) and the working copy is graded by the suite's hidden checks, like the other arms.

  candidates      every poll that finds a new done task with changes registers a candidate: the done tasks' changes
                  combined as the project's Arena record keeps them (team_checkpoints.arena_files), verified in order
                  after the run by the same hidden checks (team_checkpoints.first_valid). The time is the poll's: an
                  upper bound by at most POLL_S. Without the engine's data folder, only the end of the run is graded
  resume probe    at RESUME_AT of the budget the engine restarts (`restart`: the trials' staging copy stopped and
                  started again; without one, the project is stopped), then `run` resumes it: done tasks never run
                  again, the interrupted one starts again from its base
  bound           past the budget plus STOP_MARGIN_S of wall time the project is stopped (its checks included)

Row fields: passed, claimed_done (the project ended "done"), false_done, seconds (wall time to the end: the upper
bound), prompt_tokens (every token the project's roles used, as the project counts them; output_tokens 0), the
first-valid fields of team_checkpoints, project, outcome, resumed.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable

from team_checkpoints import Checkpoints, arena_files, first_valid, grade_files

ROUTE = "/api/projects/agents"
POLL_S = 5.0
STOP_MARGIN_S = 60.0
TEAM_PLAN = [
    {"id": "explore", "title": "Find what the request touches", "role": "explorer",
     "goal": "Read the code the request is about and list the files and functions to change. Change nothing."},
    {"id": "fix", "title": "Make the change the request asks for", "role": "implementer", "needs": ["explore"],
     "goal": "Make the change the project goal asks for, following what explore found."},
    {"id": "test", "title": "Test the change", "role": "tester", "needs": ["fix"],
     "goal": "Run the project's tests, add a test for the change when none covers it, and report the result."}]


class Http:
    """get / post of the engine's JSON with an httpx client (errors raised)."""

    def __init__(self, client: Any, base: str):
        self.client, self.base = client, base.rstrip("/")

    def get(self, path: str) -> dict:
        answer = self.client.get(self.base + path)
        answer.raise_for_status()
        return answer.json()

    def post(self, path: str, body: dict | None = None) -> dict:
        answer = self.client.post(self.base + path, json=body or {})
        answer.raise_for_status()
        return answer.json()


def ended(view: dict) -> bool:
    return not view.get("running") and view.get("status") != "running"


class ProjectArm:
    """One run of the team arm (see the module docstring). http: get / post; restart: the engine restarted (blocks
    until it answers) or None; grade(task, work_dir, before, options) -> the run's grade dict."""

    def __init__(self, http: Any, model: str, data_dir: Path | None = None, restart: Callable[[], None] | None = None,
                 grade: Callable[..., dict] | None = None, grade_candidate: Callable[..., bool] = grade_files,
                 prepare: Callable[..., dict] | None = None, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic, poll_s: float = POLL_S, resume_at: float = 0.4):
        self.http, self.model, self.data_dir, self.restart = http, model, data_dir, restart
        self.grade, self.grade_candidate, self.prepare = grade, grade_candidate, prepare
        self.sleep, self.clock, self.poll_s, self.resume_at = sleep, clock, poll_s, resume_at

    def __call__(self, task: Any, work_dir: Path, artifacts: Path, options: Any, budget_s: float,
                 resume: bool = False) -> dict:
        if self.prepare is None or self.grade is None:
            from coding_bench_grading import grade_any, prepare_task
        artifacts.mkdir(parents=True, exist_ok=True)
        before = (self.prepare or prepare_task)(task, work_dir, options)
        started = self.clock()
        project = self.http.post(ROUTE, {"goal": task.spec["prompt"].strip(), "title": f"PC-7.5 {task.id}",
                                         "folder": str(Path(work_dir).resolve()), "model": self.model,
                                         "plan": TEAM_PLAN,
                                         "budget": {"seconds": int(budget_s)}, "run": True})["id"]
        view, pending, resumed = self._follow(project, started, budget_s, resume)
        seconds = round(self.clock() - started, 1)
        if (view.get("integration") or {}).get("status") == "ready":
            self.http.post(f"{ROUTE}/{project}/apply", {"confirm": True, "unverified": True})
        grade = (self.grade(task, work_dir, before, options) if self.grade is not None
                 else grade_any(task, work_dir, before, None, options, clean_stray=True))
        passed = bool(grade.get("passed"))
        claimed = view.get("status") == "done"
        checkpoints = Checkpoints()
        arena = str((view.get("integration") or {}).get("arena_id") or "")
        for at, seqs, source in pending:
            checkpoints.add(at, arena_files(self.data_dir, arena, seqs), source)
        found = first_valid(checkpoints, lambda candidate: self.grade_candidate(
            task, artifacts / "checkpoint", candidate.files, options), seconds, passed)
        tokens = (((view.get("budget") or {}).get("tokens") or {}).get("used"))
        return {"passed": passed, "claimed_done": claimed, "false_done": claimed and not passed, "seconds": seconds,
                "prompt_tokens": tokens, "output_tokens": 0, "project": project[:8], "resumed": resumed,
                "outcome": str((view.get("outcome") or {}).get("level") or ""), **found}

    def _follow(self, project: str, started: float, budget_s: float, resume: bool) -> tuple[dict, list, bool]:
        """Polls until the project ends: (its last view, the candidates [(seconds, task seqs, source)], resumed)."""
        pending: list[tuple[float, list[int], str]] = []
        seen: set[str] = set()
        resumed = False
        while True:
            view = self.http.get(f"{ROUTE}/{project}")
            elapsed = self.clock() - started
            done = [task for task in view.get("tasks") or [] if task.get("status") == "done"
                    and ((task.get("result") or {}).get("diff_lines") or 0) > 0]
            if {task["id"] for task in done} - seen:
                seen |= {task["id"] for task in done}
                pending.append((elapsed, sorted(int(task["seq"]) for task in done),
                                "tasks " + ", ".join(sorted(seen))))
            if ended(view):
                return view, pending, resumed
            if resume and not resumed and elapsed >= budget_s * self.resume_at:
                self._restart(project)
                resumed = True
                continue
            if elapsed >= budget_s + STOP_MARGIN_S:
                self.http.post(f"{ROUTE}/{project}/stop", {})
                return self.http.get(f"{ROUTE}/{project}"), pending, resumed
            self.sleep(self.poll_s)

    def _restart(self, project: str) -> None:
        if self.restart is not None:
            self.restart()                       # the engine stops and starts again: the project is left stopped
        else:
            self.http.post(f"{ROUTE}/{project}/stop", {})
        self.http.get(f"{ROUTE}/{project}")      # read once: a run the engine lost is marked stopped
        self.http.post(f"{ROUTE}/{project}/run", {})


__all__ = ["Http", "ProjectArm", "STOP_MARGIN_S", "TEAM_PLAN", "ended"]
