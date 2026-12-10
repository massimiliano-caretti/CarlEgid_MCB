"""
What the user decides on a project (the routes, the CLI and the board call these; nothing runs a model here):

  create    a project from a goal: the plan the user gives, or one planner task that splits the request when it
            runs (a planner task nobody waits for adds its plan to the project). Its own chat unless one is given
            (the workers' agents map, model and permissions), the folder's commit as its snapshot
  reopen    a blocked, failed or stopped task waits again (with the user's note added to its goal)
  replan    the user's plan replaces ONE branch: the task and the ones waiting for it
  apply     the integrated patch written into the project (restore point first), only on this decision
  discard   the integrated patch thrown away; delete: the project and its log (never while it runs)

Every decision goes to the project's decisions log with "you" as who.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.agents.projects import integration, plan, runtime
from engine.agents.projects.model import (P_STOPPED, PLANNED, REOPENABLE, WAITING, Permissions, Project, Task,
                                          budget_of)
from engine.agents.projects.roles import PLANNER
from engine.agents.projects.store import ProjectStore

if TYPE_CHECKING:
    from engine.core.service_views import ChatWorkspace

YOU = "you"
PLAN_TASK = "plan"
MAX_NOTE = 2000


class ProjectError(ValueError):
    """A decision that cannot be taken now (str(exc) says why, for the user)."""


def snapshot_of(folder: str) -> str:
    """The folder's last commit ("" when it is not a git repository or git does not answer)."""
    if not folder:
        return ""
    try:
        done = subprocess.run(["git", "-C", folder, "rev-parse", "HEAD"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip()[:64] if done.returncode == 0 else ""


def folder_of(raw: str) -> str:
    if not raw:
        return ""
    folder = Path(raw).expanduser()
    if not folder.is_absolute() or not folder.is_dir():
        raise ProjectError(f"the folder {raw} does not exist (an absolute path of a folder)")
    return str(folder.resolve())


def create(services: "ChatWorkspace", user_id: str | None, data: dict[str, Any]) -> Project:
    """The project and its first tasks (ProjectError / plan.PlanError when they cannot be)."""
    goal = str(data.get("goal") or "").strip()
    if not goal:
        raise ProjectError("a project needs a goal")
    title = " ".join(str(data.get("title") or goal).split())[:120]
    folder = folder_of(str(data.get("folder") or ""))
    permissions = Permissions.from_dict(data.get("permissions"))
    raw_plan = data.get("plan")
    if raw_plan:
        tasks = plan.parse_plan(raw_plan, mode=permissions.mode, has_folder=bool(folder))
    else:
        tasks = [Task("", PLAN_TASK, 1, "Split the request into tasks", PLANNER,
                      goal=plan.fill(plan.PLANNER_GOAL, goal=goal))]
    model = str(data.get("model") or "").strip()[:200]
    conversation_id = str(data.get("conversation_id") or "")
    if not conversation_id:
        chat = services.conversations.create_conversation(model=model or None, title=f"Project: {title}"[:120],
                                                          user_id=user_id)
        conversation_id = chat["id"]
        if folder:
            services.conversations.update_conversation(conversation_id, code_folder=folder)
    project = Project(id="", title=title, goal=goal[:8000], user_id=user_id, folder=folder,
                      conversation_id=conversation_id, model=model, status=PLANNED, snapshot=snapshot_of(folder),
                      permissions=permissions, budget=budget_of(data.get("budget"), default_attempts=0))
    store = ProjectStore(services.database)
    store.create(project, tasks)
    store.log(project.id, YOU, "plan", f"project created with {len(tasks)} task(s)" if raw_plan else
              "project created: a planner task will split the request",
              why=f"permissions {permissions.mode}" + (f", tools {', '.join(permissions.tools)}"
                                                       if permissions.tools else ""))
    return project


def _not_running(project: Project) -> None:
    if runtime.is_running(project.id):
        raise ProjectError("the project is running: stop it first")


def _task(store: ProjectStore, project: Project, task_id: str) -> Task:
    task = store.task(project.id, task_id)
    if task is None:
        raise LookupError(task_id)
    return task


def _waiting_again(store: ProjectStore, project: Project) -> None:
    if not runtime.is_running(project.id) and project.status != PLANNED:
        project.status, project.note = P_STOPPED, "run it to continue"
        store.save_project(project)
    runtime.poke(project.id)


def reopen(store: ProjectStore, project: Project, task_id: str, note: str = "") -> Task:
    task = _task(store, project, task_id)
    if task.status not in REOPENABLE:
        raise ProjectError(f"task {task_id} is {task.status}: only a blocked, failed or stopped task is reopened")
    note = " ".join(str(note or "").split())[:MAX_NOTE]
    task.status, task.note, task.result, task.ended_at = WAITING, "", {}, None
    if note:
        task.goal = (task.goal + "\n" if task.goal else "") + f"Note from the user: {note}"
    store.save_task(task)
    store.log(project.id, YOU, "reopen", f"{task_id} reopened", why=note, task_id=task_id)
    _waiting_again(store, project)
    return task


def replan(store: ProjectStore, project: Project, task_id: str, raw_plan: Any) -> list[Task]:
    tasks = store.tasks(project.id)
    if task_id not in {task.id for task in tasks}:
        raise LookupError(task_id)
    removed, changed, added = plan.replace_branch(tasks, task_id, raw_plan, project.permissions.mode,
                                                  bool(project.folder))
    store.replace_tasks(project.id, removed, changed, added)
    store.log(project.id, YOU, "replan", f"branch {', '.join(removed)} replaced by "
              f"{', '.join(task.id for task in added)}", task_id=task_id)
    _waiting_again(store, project)
    return added


def apply(services: "ChatWorkspace", store: ProjectStore, project: Project) -> list[str]:
    from engine.coding.strategies.arena import ArenaError

    _not_running(project)
    try:
        written = integration.apply(services, project)
    except ArenaError as exc:
        raise ProjectError(str(exc)) from exc
    store.save_project(project)
    store.log(project.id, YOU, "apply", f"integrated patch applied: {len(written)} file(s)",
              why=f"restore point {project.integration.get('checkpoint')}")
    return written


def prepare(services: "ChatWorkspace", store: ProjectStore, project: Project) -> dict:
    """The integrated patch again from the done tasks (after a reopen, a replan or an error)."""
    _not_running(project)
    tasks = store.tasks(project.id)
    state = integration.prepare(services, project, tasks, {task.id: plan.ancestors(tasks, task.id) for task in tasks})
    store.save_project(project)
    return state


def discard(services: "ChatWorkspace", store: ProjectStore, project: Project) -> None:
    _not_running(project)
    integration.discard(services, project)
    store.save_project(project)
    store.log(project.id, YOU, "discard", "integrated patch discarded")


def delete(services: "ChatWorkspace", store: ProjectStore, project: Project) -> None:
    _not_running(project)
    if project.integration.get("status") not in ("applied", "discarded"):
        integration.discard(services, project)
    store.delete(project.id)
