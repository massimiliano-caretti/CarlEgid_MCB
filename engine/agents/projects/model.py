"""
The shapes of a project run by several agents (PC-7.1): the project, its tasks and its decisions log, as the store
(store.py) keeps them and the coordinator (coordinator.py), the routes and the board read them.

  Project    goal, owner account, permissions ceiling, shared budget and what it spent, the integrated patch's state
  Task       one piece of work for one role: dependencies, files, tools, budget, success criteria, status, the
             session working on it (assignee), the hand-off brief it was given and the result it gave (handoff.py)
  Decision   a change of the plan (replan, reopen, stop, budget spent, apply...), with who and why

Task statuses: waiting (a dependency is not done) -> ready -> running -> done | blocked | failed | stopped. A blocked
task waits for a decision (a replan of its branch or a reopen); a stopped one was stopped by the user, by its budget
share or by an engine restart.
"""

from __future__ import annotations

import fnmatch
from dataclasses import asdict, dataclass, field, fields
from typing import Any

from engine.agents.projects.handoff import Budget

WAITING, READY, RUNNING, BLOCKED, DONE, FAILED, STOPPED = (
    "waiting", "ready", "running", "blocked", "done", "failed", "stopped")
TASK_STATUSES = (WAITING, READY, RUNNING, BLOCKED, DONE, FAILED, STOPPED)
ENDED = (DONE, BLOCKED, FAILED, STOPPED)
REOPENABLE = (BLOCKED, FAILED, STOPPED)
# A project: planned (tasks written, nothing run), running, stopped (by the user, its budget or a restart), blocked
# (nothing can run until a decision), done (every task done), failed (a task failed and nothing else can run)
PLANNED, P_RUNNING, P_STOPPED, P_BLOCKED, P_DONE, P_FAILED = (
    "planned", "running", "stopped", "blocked", "done", "failed")
PROJECT_STATUSES = (PLANNED, P_RUNNING, P_STOPPED, P_BLOCKED, P_DONE, P_FAILED)
# The permissions ceiling: read_only = the roles only read (plan mode), nothing is written anywhere; isolated = the
# roles write only in their own worktrees and nothing reaches the project before the user applies the patch
READ_ONLY, ISOLATED = "read_only", "isolated"
MODES = (READ_ONLY, ISOLATED)
# Why a task stopped (the start of its note): the next run starts again only the ones the user or a restart stopped
BUDGET_NOTE = "budget: "
USER_NOTE = "stopped by the user"
# A long run (long_run.py): its deadline passed, the user paused or cancelled it; a task with side effects cut in the
# middle: what it did outside its worktree is not known, so it waits for the user and is never run again by itself
DEADLINE_NOTE = "deadline: "
PAUSE_NOTE = "paused by the user"
CANCEL_NOTE = "cancelled by the user"
RECONCILE_NOTE = ("needs reconciliation: it stopped while it may have acted outside its worktree; check what it did, "
                  "then reopen it (never run again by itself)")


def _known(cls: type, data: dict[str, Any]) -> dict[str, Any]:
    names = {item.name for item in fields(cls)}
    return {key: value for key, value in (data or {}).items() if key in names}


def budget_of(data: Any, default_attempts: int = 1) -> Budget:
    data = data if isinstance(data, dict) else {}
    values = {key: max(0, int(data.get(key) or 0)) for key in ("seconds", "tokens", "attempts") if key in data}
    values.setdefault("attempts", default_attempts)
    return Budget(**values)


@dataclass
class Spent:
    """What a project or a task used: seconds of work, tokens of its model calls, attempts of its roles; and the
    seconds it waited for the model (the generation gate, a slot, a chat turn), shown apart and never charged to the
    seconds budget (usage.py). A previous version reads `waiting` as an unknown key and ignores it."""
    seconds: float = 0.0
    tokens: int = 0
    attempts: int = 0
    waiting: float = 0.0

    def add(self, seconds: float = 0.0, tokens: int = 0, attempts: int = 0, waiting: float = 0.0) -> None:
        self.seconds = round(self.seconds + max(0.0, float(seconds or 0)), 1)
        self.tokens += max(0, int(tokens or 0))
        self.attempts += max(0, int(attempts or 0))
        self.waiting = round(self.waiting + max(0.0, float(waiting or 0)), 1)

    @classmethod
    def from_dict(cls, data: Any) -> "Spent":
        return cls(**_known(cls, data if isinstance(data, dict) else {}))


@dataclass
class Permissions:
    """The ceiling every worker of the project inherits (never more: a task may only narrow it)."""
    mode: str = ISOLATED
    tools: list[str] = field(default_factory=list)          # globs; [] = the roles' own tools
    network: str = "inherit"            # inherit | off (the web tools refused: perimeter.py)
    remote_model: str = "inherit"       # inherit | off (nothing of the project sent to a remote model)

    def narrow(self, wanted: list[str]) -> list[str] | None:
        """A task's tools within the ceiling: its own ones the ceiling allows; none asked = the ceiling's; None = no
        limit at all (the roles' own tools). [] = NO tool: the task's list and the ceiling share none."""
        if not self.tools:
            return list(wanted) if wanted else None
        if not wanted:
            return list(self.tools)
        return [name for name in wanted if any(fnmatch.fnmatchcase(name, glob) for glob in self.tools)]

    @classmethod
    def from_dict(cls, data: Any) -> "Permissions":
        data = data if isinstance(data, dict) else {}
        mode = str(data.get("mode") or ISOLATED)
        tools = [str(tool).strip() for tool in data.get("tools") or [] if str(tool).strip()]
        network, remote = (str(data.get(key) or "inherit") for key in ("network", "remote_model"))
        return cls(mode=mode if mode in MODES else ISOLATED, tools=tools[:60],
                   network="off" if network == "off" else "inherit", remote_model="off" if remote == "off" else "inherit")


@dataclass
class Task:
    project_id: str
    id: str
    seq: int
    title: str
    role: str
    goal: str = ""
    depends: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    budget: Budget = field(default_factory=Budget)
    success: list[str] = field(default_factory=list)
    side_effects: bool = False          # acts outside its worktree: never repeated without the user's word
    status: str = WAITING
    assignee: str = ""                  # the session (run id) working on it, or that last did
    note: str = ""                      # why it is blocked / stopped / failed, in one line
    replans: int = 0                    # how many times its branch was replanned
    brief: dict = field(default_factory=dict)        # the TaskBrief it was given (handoff.py)
    result: dict = field(default_factory=dict)       # the RoleResult it gave
    spent: Spent = field(default_factory=Spent)
    created_at: str = ""
    updated_at: str = ""
    started_at: str | None = None
    ended_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Task":
        values = _known(cls, data)
        values["budget"] = budget_of(values.get("budget"))
        values["spent"] = Spent.from_dict(values.get("spent"))
        return cls(**values)


@dataclass
class Project:
    id: str
    title: str
    goal: str
    user_id: str | None = None
    folder: str = ""                    # the code project the roles work on (in worktrees of it); "" = none
    conversation_id: str = ""           # the chat the workers run in (their agents map, permissions, model)
    model: str = ""
    status: str = PLANNED
    note: str = ""
    snapshot: str = ""                  # the commit the project started from ("" = not a git repository)
    permissions: Permissions = field(default_factory=Permissions)
    budget: Budget = field(default_factory=lambda: Budget(attempts=0))     # shared; 0 = no limit of that kind
    spent: Spent = field(default_factory=Spent)
    integration: dict = field(default_factory=dict)   # the integrated patch: status, arena id, files, conflicts
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Project":
        values = _known(cls, data)
        values["permissions"] = Permissions.from_dict(values.get("permissions"))
        values["budget"] = budget_of(values.get("budget"), default_attempts=0)
        values["spent"] = Spent.from_dict(values.get("spent"))
        return cls(**values)


@dataclass
class Decision:
    project_id: str
    who: str                            # "you", "coordinator", or the role that decided (planner...)
    kind: str                           # plan | replan | reopen | stop | budget | interrupted | apply | discard | ...
    text: str
    why: str = ""
    task_id: str = ""
    at: str = ""
    seq: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
