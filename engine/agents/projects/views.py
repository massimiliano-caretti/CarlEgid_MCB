"""
What the board, the CLI and the editors show of a project (the JSON of /api/projects/agents...): the tasks grouped by
state with their role, files, budget used, evidence and the session working on them, the shared budget (with the
seconds the tasks waited for the model, shown apart: waiting_s), a long run's progress (long_run.view: deadline,
checkpoint, evidence kept, pending decisions), the integrated patch (its conflicts and the clashes
"Rebase and retry" fixes, its integration checks: integration.checks, checks.py), its outcome as the evidence
supports it (outcome.py), the base its workers start from (base.py), the decisions log and the "delivery" (coding/
verification/delivery_state.py: the same shape as a coding turn's, for the web, VS Code and the terminal). Read only.
"""

from __future__ import annotations

from typing import Any

from engine.agents.projects import base, budget, checks, outcome, runtime
from engine.agents.projects.handoff import RoleResult
from engine.agents.projects.model import TASK_STATUSES, Project, Task
from engine.agents.projects.store import ProjectStore
from engine.coding.verification import delivery_state

SUMMARY_CHARS = 600
MAX_EVIDENCE = 12
EVIDENCE_CHARS = 400
DECISIONS_SHOWN = 60


def _cut(text: str, limit: int) -> str:
    text = str(text or "")
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def task_view(task: Task) -> dict[str, Any]:
    result = RoleResult.from_dict(task.result) if task.result else None
    return {
        "id": task.id, "seq": task.seq, "title": task.title, "role": task.role, "goal": _cut(task.goal, 1200),
        "depends": task.depends, "files": task.files, "tools": task.tools, "status": task.status,
        "assignee": task.assignee, "note": task.note, "side_effects": task.side_effects, "replans": task.replans,
        "budget": {"seconds": task.budget.seconds, "tokens": task.budget.tokens, "attempts": task.budget.attempts},
        "spent": {"seconds": task.spent.seconds, "tokens": task.spent.tokens, "attempts": task.spent.attempts,
                  "waiting": task.spent.waiting},
        "result": None if result is None else {
            "status": result.status, "summary": _cut(result.summary, SUMMARY_CHARS), "blockers": result.blockers[:8],
            "artifacts": result.artifacts[:40], "checked_snapshot": result.checked_snapshot,
            "evidence": [{"kind": item.kind, "text": _cut(item.text, EVIDENCE_CHARS)}
                         for item in result.evidence[:MAX_EVIDENCE]],
            "diff_lines": sum(1 for line in result.diff.splitlines() if line[:1] in "+-")},
        "started_at": task.started_at, "ended_at": task.ended_at,
    }


def counts_of(tasks: list[Task]) -> dict[str, int]:
    counts = {status: 0 for status in TASK_STATUSES}
    for task in tasks:
        counts[task.status] = counts.get(task.status, 0) + 1
    return counts


def summary_view(store: ProjectStore, project: Project) -> dict[str, Any]:
    """One project in a list."""
    project = runtime.reconcile(store, project)
    tasks = store.tasks(project.id)
    view: dict[str, Any] = {
            "id": project.id, "title": project.title, "goal": _cut(project.goal, 400), "status": project.status,
            "note": project.note, "folder": project.folder, "conversation_id": project.conversation_id,
            "model": project.model, "running": runtime.is_running(project.id), "counts": counts_of(tasks),
            "total": len(tasks), "budget": budget.view(project), "waiting_s": project.spent.waiting,
            "integration": {"status": project.integration.get("status", "none"),
                            "file_count": project.integration.get("file_count", 0),
                            "checks": (project.integration.get("checks") or {}).get("state", "")},
            "outcome": outcome.of(project, tasks),
            "created_at": project.created_at, "updated_at": project.updated_at}
    if store.long_runs is not None:                 # the switch off: no read, the view as before (A63-01)
        from engine.agents.projects import long_run

        view["long_run"] = long_run.view(store.long_runs.get(project.id))
    return view


def project_view(store: ProjectStore, project: Project) -> dict[str, Any]:
    """One project in full: its tasks in plan order, the log, the patch."""
    view = summary_view(store, project)
    project = store.load(project.id) or project
    tasks = store.tasks(project.id)
    view.update({
        "snapshot": project.snapshot, "base": base.describe(project.integration["base"])
        if project.integration.get("base") else "", "permissions": {"mode": project.permissions.mode,
                                                      "tools": project.permissions.tools,
                                                      "network": project.permissions.network,
                                                      "remote_model": project.permissions.remote_model},
        "tasks": [task_view(task) for task in tasks], "integration": dict(project.integration),
        "decisions": [decision.to_dict() for decision in store.decisions(project.id, DECISIONS_SHOWN)],
        "proof": checks.recheck(project),
    })
    if view["proof"]["state"] == delivery_state.STALE:
        view["outcome"] = outcome.of(project, tasks, view["proof"])
    view["delivery"] = delivery_state.of_project(view)        # PC-8.13: the state every client shows
    return view
