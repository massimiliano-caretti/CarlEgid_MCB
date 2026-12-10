"""
The brief of a task (PC-7.2, handoff.TaskBrief): goal, snapshot (the project's fixed base and the local changes it
includes, base.py, when it has one), files, tools within the project's ceiling, its
budget share and success criteria, and what the earlier tasks gave it, kept short.

The context holds the tasks it waits for, directly or not, newest first: their role, status, summary (cut at
SUMMARY_CHARS), the files they changed and their blockers; at most CONTEXT_CHARS in all. The text of a brief may
hold anything a user typed, so "${" is written "$ {" before it reaches the workflow engine's templates.
"""

from __future__ import annotations

from engine.agents.projects import base, perimeter
from engine.agents.projects.handoff import Budget, RoleResult, TaskBrief
from engine.agents.projects.model import Project, Task

SUMMARY_CHARS = 400
CONTEXT_CHARS = 1800
MAX_FILES_SHOWN = 12


def _line(task: Task) -> str:
    result = RoleResult.from_dict(task.result) if task.result else None
    summary = " ".join(((result.summary if result else "") or task.note or "").split())
    if len(summary) > SUMMARY_CHARS:
        summary = summary[:SUMMARY_CHARS - 1].rstrip() + "…"
    parts = [f"- {task.id} ({task.role}, {task.status}): {task.title}" + (f" — {summary}" if summary else "")]
    changed = [str(item) for item in (result.artifacts if result else [])][:MAX_FILES_SHOWN]
    if changed:
        parts.append("  changed: " + ", ".join(changed))
    if result and result.blockers:
        parts.append("  blockers: " + "; ".join(result.blockers[:3]))
    return "\n".join(parts)


def context_of(tasks: list[Task], earlier: list[str]) -> str:
    """The earlier tasks' summaries, newest first, within CONTEXT_CHARS."""
    by_id = {task.id: task for task in tasks}
    lines: list[str] = []
    used = 0
    for task_id in reversed(earlier):
        task = by_id.get(task_id)
        if task is None:
            continue
        line = _line(task)
        if used + len(line) > CONTEXT_CHARS:
            lines.append(f"- ({len(earlier) - len(lines)} earlier task(s) not shown)")
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join(lines)


def safe(text: str) -> str:
    return str(text or "").replace("${", "$ {")


def brief_of(project: Project, task: Task, tasks: list[Task], earlier: list[str], share: Budget) -> TaskBrief:
    goal = task.title if not task.goal else f"{task.title}\n{task.goal}"
    return TaskBrief(task_id=task.id, project_id=project.id, role=task.role,
                     goal=safe(f"{goal}\n(Project goal: {project.goal})"),
                     snapshot=base.commit_of(project) or project.snapshot, local_changes=base.local_of(project),
                     files=list(task.files), tools=project.permissions.narrow(task.tools) or [],
                     perimeter=perimeter.brief_lines(project, task), budget=share,
                     success=[safe(item) for item in task.success], context=safe(context_of(tasks, earlier)))
