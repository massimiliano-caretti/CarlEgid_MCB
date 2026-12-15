"""Response contracts of the projects run by several agents (engine/api/routes/chat/agent_projects.py, PC-7.1)."""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract, Number


class AgentProjectSummary(Contract):
    id: str
    title: str
    goal: str
    status: str                            # planned | running | stopped | blocked | done | failed
    note: str
    folder: str
    conversation_id: str
    running: bool
    counts: dict[str, int]                 # tasks per status: waiting, ready, running, blocked, done, failed, stopped
    total: int
    budget: dict[str, dict[str, Number | None]]   # seconds / tokens / attempts: {limit, used, left}
    waiting_s: Number = 0                  # seconds the tasks waited for the model (never charged to the budget)
    integration: dict[str, Any]
    outcome: dict[str, Any] = {}           # what the evidence supports (outcome.py): level, label, why, evidence
    long_run: dict[str, Any] = {}          # a long run's progress (long_run.view: state, deadline, checkpoint...); {}
    updated_at: str


class AgentProjectList(Contract):
    projects: list[AgentProjectSummary]
    long_runs: dict[str, Any] = {}         # {enabled, default_hours, max_hours}: may a project be a long run (A63-01)


class AgentProjectView(AgentProjectSummary):
    snapshot: str
    permissions: dict[str, Any]
    tasks: list[dict[str, Any]]            # plan order: id, title, role, depends, files, status, assignee, result...
    decisions: list[dict[str, Any]]        # the log: who, kind, text, why, task_id, at
    base: str = ""                         # the snapshot every worker starts from, in words (base.py)
    proof: dict[str, Any] = {}             # do the checks still hold (checks.recheck): state, why, changed, rerun
    delivery: dict[str, Any] = {}          # the state every client shows (coding/verification/delivery_state.py)


class AgentProjectPatch(Contract):
    integration: dict[str, Any]
    diff: str
    files: list[dict[str, Any]] = []       # each file's hunks: {path, status, hunks: [{id, old_start, ..., added}]}


class AgentProjectApplied(Contract):
    written: list[str]
    project: AgentProjectView


class AgentProjectUndone(Contract):
    restored: list[str]
    project: AgentProjectView


class AgentProjectDeleted(Contract):
    deleted: bool
