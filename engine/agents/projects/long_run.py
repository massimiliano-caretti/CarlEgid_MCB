"""
Durable goal runs (A63-01): a project of several agents run in the explicit LONG-RUN mode, off by default
(agent.project_long_runs). Nothing here runs a model: the coordinator (coordinator.py) calls it at its safe points, the
routes for Pause / Resume / Cancel (runtime.py), the scheduler's job after a restart (long_run_resume.py).

  window      a long run works within a wall-clock DEADLINE: the hours its project asked for, else
              agent.project_long_run_hours, clamped to MAX_HOURS (24). A pause or a restart never moves it; when it
              passes, the running tasks stop and are saved ("deadline: ...") and a later Resume opens a new window
  checkpoint  at every safe point (a run starting or stopping, every attempt of a task, every task that ends) the row
              of agent_project_long_runs keeps: the goal, the evidence (every attempt's, appended and never replaced:
              a task run again keeps its earlier attempts' evidence here), the budget left and the seconds to the
              deadline, the pending decisions (a blocked or failed task, a task needing reconciliation), the done
              tasks (their writes are never repeated: a done task never runs again) and the next step (the tasks to
              run, in plan order)
  states      planned, active (running, or cut by a restart: resumed by itself), paused, cancelled, deadline, quota (the
              project's budget spent), waiting (a decision of the user is needed), ended (every task done)
  reconcile   a task with side effects that stopped in the middle (pause, deadline, cancel, a restart) waits blocked
              with RECONCILE_NOTE and is listed: what it did outside its worktree is unknown, it is never run again by
              itself (only the user's Reopen runs it)
  yield       no new task starts while a chat turn runs (interactive work first); the steps of the running tasks
              already wait while a chat turn holds their model (delegation/background.py)

Where it is kept: its own table, created here on first use; a previous version, and an engine with the switch off,
never see it. Ordinary projects (no row) run exactly as before.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from typing import Any, Callable

from engine.agents.projects import budget
from engine.agents.projects.model import (BLOCKED, BUDGET_NOTE, DEADLINE_NOTE, DONE, FAILED, P_DONE, READY,
                                          RECONCILE_NOTE, RUNNING, STOPPED, WAITING as T_WAITING, Project, Task)
from engine.core.ids import utc_now_iso

TABLE = "agent_project_long_runs"
PLANNED, ACTIVE, PAUSED, CANCELLED, DEADLINE, QUOTA, WAITING, ENDED = (
    "planned", "active", "paused", "cancelled", "deadline", "quota", "waiting", "ended")
STATES = (PLANNED, ACTIVE, PAUSED, CANCELLED, DEADLINE, QUOTA, WAITING, ENDED)
NEW_WINDOW = (CANCELLED, DEADLINE, ENDED, PLANNED)     # a Run from these opens a new window (a new deadline)
MAX_HOURS = 24.0
MIN_HOURS = 0.05                                       # three minutes
DEFAULT_HOURS = 4.0
MAX_AUTO_RESUMES = 3                                   # automatic resumes after a restart, per window
MAX_EVIDENCE = 500                                     # entries kept (the ones left out are counted, by digest)
MAX_OMITTED = 5000                                     # digests of the left-out entries kept (the count stops there)
EVIDENCE_CHARS = 300
MAX_LISTED = 40                                        # pending decisions / next tasks kept in the checkpoint
NOTE_CHARS = 300


def enabled(settings: Any) -> bool:
    return getattr(getattr(settings, "agent", None), "project_long_runs", False) is True


def clamp_hours(value: Any, default: float = DEFAULT_HOURS) -> float:
    try:
        hours = float(value or 0)
    except (TypeError, ValueError):
        hours = 0.0
    hours = hours if hours > 0 else float(default)
    return round(min(MAX_HOURS, max(MIN_HOURS, hours)), 3)


def default_hours(settings: Any) -> float:
    return clamp_hours(getattr(getattr(settings, "agent", None), "project_long_run_hours", DEFAULT_HOURS))


def _cut(text: Any, limit: int = NOTE_CHARS) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="seconds") if epoch else ""


@dataclass
class LongRunState:
    project_id: str
    hours: float = DEFAULT_HOURS
    state: str = PLANNED
    reason: str = ""
    goal: str = ""
    window: int = 0                    # windows opened (a Run after the deadline, a cancel or the end opens one)
    started_at: float = 0.0            # epoch seconds of the window's start
    deadline_at: float = 0.0
    resumes: int = 0                   # automatic resumes after a restart in this window
    checkpoint_at: float = 0.0
    checkpoints: int = 0
    remaining: dict = field(default_factory=dict)     # budget.left + deadline_seconds
    done: list = field(default_factory=list)          # done tasks: never run again
    running: list = field(default_factory=list)
    next: list = field(default_factory=list)          # the resumable step: the tasks to run, plan order
    pending: list = field(default_factory=list)       # [{task, kind: decision | reconcile, why}]
    evidence: list = field(default_factory=list)      # [{task, run, kind, text}] appended, never replaced
    omitted: list = field(default_factory=list)       # 12-character digests of the entries left out (counted once)
    checks: dict = field(default_factory=dict)        # the last re-check before a resume: {at, ok, problems}

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, default=str)

    @classmethod
    def from_json(cls, project_id: str, text: str) -> "LongRunState":
        try:
            data = json.loads(text or "{}")
        except ValueError:
            data = {}
        names = {item.name for item in fields(cls)}
        values = {key: value for key, value in (data if isinstance(data, dict) else {}).items() if key in names}
        values["project_id"] = project_id
        state = cls(**values)
        state.state = state.state if state.state in STATES else PLANNED
        return state


class LongRunStore:
    """The long runs' rows in the main database (one per project that is a long run)."""

    def __init__(self, database: Any):
        self.database = database
        with database.transaction() as connection:
            connection.execute(f"CREATE TABLE IF NOT EXISTS {TABLE} (project_id TEXT PRIMARY KEY, state TEXT NOT NULL, "
                               "data_json TEXT NOT NULL, updated_at TEXT NOT NULL)")

    def get(self, project_id: str) -> LongRunState | None:
        rows = self.database.query(f"SELECT data_json FROM {TABLE} WHERE project_id = ?", (str(project_id or ""),))
        return LongRunState.from_json(project_id, rows[0]["data_json"]) if rows else None

    def save(self, state: LongRunState) -> None:
        with self.database.transaction() as connection:
            connection.execute(f"INSERT OR REPLACE INTO {TABLE} (project_id, state, data_json, updated_at) "
                               "VALUES (?, ?, ?, ?)", (state.project_id, state.state, state.to_json(), utc_now_iso()))

    def active(self) -> list[LongRunState]:
        rows = self.database.query(f"SELECT project_id, data_json FROM {TABLE} WHERE state = ?", (ACTIVE,))
        return [LongRunState.from_json(row["project_id"], row["data_json"]) for row in rows]


def forget(connection: Any, project_id: str) -> None:
    """The project's row goes with it (inside the deletion's transaction; nothing when the table was never made)."""
    if connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (TABLE,)).fetchone():
        connection.execute(f"DELETE FROM {TABLE} WHERE project_id = ?", (project_id,))


# ---------------------------------------------------------------------- the checkpoint

def _requeued(task: Task) -> bool:
    """A stopped task the next run starts again (coordinator.requeue's rule)."""
    return task.status == STOPPED and not task.side_effects and not task.note.startswith(BUDGET_NOTE)


def pending_of(tasks: list[Task]) -> list[dict]:
    """What waits for the user's decision: a task needing reconciliation first, then the blocked and failed ones."""
    from engine.agents.projects.runtime import INTERRUPTED_SIDE_EFFECTS

    unknown = (RECONCILE_NOTE, INTERRUPTED_SIDE_EFFECTS)            # cut while it may have acted outside
    items = [{"task": task.id, "kind": "reconcile" if task.note in unknown else "decision",
              "why": _cut(task.note or task.status)}
             for task in tasks if task.status in (BLOCKED, FAILED)
             or (task.status == STOPPED and not _requeued(task))]
    return sorted(items, key=lambda item: item["kind"] != "reconcile")[:MAX_LISTED]


def add_evidence(state: LongRunState, tasks: list[Task]) -> int:
    """Every task's current evidence appended to the ledger once (by task, run, kind and text). Added count."""
    seen = {(item.get("task"), item.get("run"), item.get("kind"), item.get("text")) for item in state.evidence}
    left_out = set(state.omitted)
    added = 0
    for task in tasks:
        result = task.result if isinstance(task.result, dict) else {}
        run = str(task.assignee or "").rsplit("·", 1)[-1].strip()
        for item in result.get("evidence") or []:
            if not isinstance(item, dict):
                continue
            entry = {"task": task.id, "run": run, "kind": _cut(item.get("kind"), 30),
                     "text": _cut(item.get("text"), EVIDENCE_CHARS)}
            key = (entry["task"], entry["run"], entry["kind"], entry["text"])
            if key in seen or not entry["text"]:
                continue
            seen.add(key)
            if len(state.evidence) >= MAX_EVIDENCE:
                digest = hashlib.blake2s(json.dumps(key).encode(), digest_size=6).hexdigest()
                if digest not in left_out and len(state.omitted) < MAX_OMITTED:
                    left_out.add(digest)
                    state.omitted.append(digest)
                continue
            state.evidence.append(entry)
            added += 1
    return added


def snapshot(state: LongRunState, project: Project, tasks: list[Task], now: float) -> LongRunState:
    """The checkpoint of this safe point (see the module docstring)."""
    state.goal = project.goal
    state.remaining = {**budget.left(project),
                       "deadline_seconds": round(max(0.0, state.deadline_at - now), 1) if state.deadline_at else None}
    state.done = [task.id for task in tasks if task.status == DONE]
    state.running = [task.id for task in tasks if task.status == RUNNING]
    state.next = [task.id for task in tasks if task.status in (READY, T_WAITING) or _requeued(task)][:MAX_LISTED]
    state.pending = pending_of(tasks)
    add_evidence(state, tasks)
    state.checkpoint_at, state.checkpoints = now, state.checkpoints + 1
    return state


def ending_of(project: Project) -> str:
    """The long run's state when its coordinator ends by itself."""
    if project.status == P_DONE:
        return ENDED
    if project.note.startswith(DEADLINE_NOTE):
        return DEADLINE
    if project.note.startswith(BUDGET_NOTE):
        return QUOTA
    return WAITING


class LongRun:
    """The long run of one project while its coordinator runs (and for the routes that pause or cancel it)."""

    def __init__(self, store: LongRunStore, state: LongRunState, clock: Callable[[], float] = time.time):
        self.store, self.state, self.clock = store, state, clock

    def begin(self, project: Project) -> None:
        """A run starts: in the open window (a resume), or in a new one (see NEW_WINDOW and the deadline)."""
        state, now = self.state, self.clock()
        if state.state in NEW_WINDOW or not state.deadline_at or now >= state.deadline_at:
            state.window += 1
            state.started_at, state.deadline_at, state.resumes = now, now + state.hours * 3600, 0
        state.state, state.reason = ACTIVE, ""
        state.goal = project.goal
        self.store.save(state)

    def seconds_left(self) -> float:
        return max(0.0, self.state.deadline_at - self.clock()) if self.state.deadline_at else 0.0

    def expired(self) -> bool:
        return bool(self.state.deadline_at) and self.clock() >= self.state.deadline_at

    def mark(self, kind: str, reason: str = "") -> None:
        self.state.state, self.state.reason = kind, _cut(reason)
        self.store.save(self.state)

    def safe_point(self, project: Project, tasks: list[Task]) -> None:
        self.store.save(snapshot(self.state, project, tasks, self.clock()))

    def finish(self, project: Project, tasks: list[Task]) -> None:
        """The coordinator ended by itself: ended, deadline, quota or waiting (a pause or cancel already said)."""
        if self.state.state == ACTIVE:
            self.state.state, self.state.reason = ending_of(project), _cut(project.note)
        self.safe_point(project, tasks)


def controller(settings: Any, database: Any, project_id: str, clock: Callable[[], float] = time.time) -> LongRun | None:
    """The project's long run (None when the switch is off or the project is not one: it runs as before)."""
    if not enabled(settings):
        return None
    store = LongRunStore(database)
    state = store.get(project_id)
    return LongRun(store, state, clock) if state is not None else None


def create(settings: Any, database: Any, project_id: str, hours: Any = 0) -> LongRunState:
    """A project becomes a long run (planned: its window opens when it runs)."""
    state = LongRunState(project_id, hours=clamp_hours(hours, default_hours(settings)))
    LongRunStore(database).save(state)
    return state


def view(state: LongRunState | None, now: float | None = None) -> dict[str, Any]:
    """What the board, the CLI and the editors show ({} = not a long run)."""
    if state is None:
        return {}
    now = time.time() if now is None else now
    left = max(0.0, state.deadline_at - now) if state.deadline_at else None
    return {"state": state.state, "reason": state.reason, "hours": state.hours, "window": state.window,
            "deadline_at": iso(state.deadline_at), "seconds_left": None if left is None else round(left),
            "checkpoint_at": iso(state.checkpoint_at), "checkpoints": state.checkpoints,
            "evidence": len(state.evidence) + len(state.omitted), "evidence_kept": len(state.evidence),
            "done": len(state.done),
            "next": state.next[:10], "pending": state.pending[:10],
            "reconcile": sum(1 for item in state.pending if item.get("kind") == "reconcile"),
            "resumes": state.resumes, "checks": state.checks, "remaining": state.remaining}
