"""
What the user decides on a project (the routes, the CLI and the board call these; nothing runs a model here):

  create    a project from a goal: the plan the user gives, or one planner task that splits the request when it
            runs (a planner task nobody waits for adds its plan to the project); with long_run (and
            agent.project_long_runs on) a long run of long_run_hours (long_run.py, A63-01). Its own chat unless one is given
            (the workers' agents map, model and permissions), the folder's commit as its snapshot and its fixed base
            (base.py: that commit plus the local changes, which every worker starts from), logged
  reopen    a blocked, failed or stopped task waits again (with the user's note added to its goal)
  rebase    "Rebase and retry" a conflict of the integrated patch: the LATER of two tasks that changed the same file
            without seeing each other's work waits for the earlier one and runs again, alone, in a worktree holding
            the earlier task's changes (its old changes are dropped; the tasks that waited for it keep their
            results: one that changed the same file on the old version is then the next conflict to rebase, never
            combined over the new one; a task blocked by the conflict waits again)
  replan    the user's plan replaces ONE branch: the task and the ones waiting for it
  apply     the integrated patch written into the project (restore point first), only on this decision; a patch
            its integration checks did not verify (checks.py) only with the user's explicit "unverified"; with
            hunks, only the hunks the user chose (always unverified unless every hunk is chosen)
  undo      the applied patch taken back from its restore point: the folder as before, the patch ready again
  discard   the integrated patch thrown away; delete: the project, its log and its patch (never while it runs)
  forget_account   an account deleted: its projects stopped (their running tasks first), then removed with their
            tasks, decisions and saved patches

A plan (create, replan) has its same-file tasks put in order first (ordering.py, logged by the coordinator).
Every decision goes to the project's decisions log with "you" as who.
"""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.agents.projects import base, integration, long_run, ordering, plan, runtime
from engine.agents.projects.model import (BLOCKED, DONE, P_STOPPED, PLANNED, REOPENABLE, WAITING, Permissions, Project, Task,
                                          budget_of)
from engine.agents.projects.roles import PLANNER
from engine.agents.projects.store import ProjectStore

if TYPE_CHECKING:
    from engine.core.service_views import AccountData, ChatWorkspace, SettingsView

logger = logging.getLogger(__name__)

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
    settings = getattr(services, "settings", None)
    if data.get("long_run") and not long_run.enabled(settings):
        raise ProjectError("long runs are off: turn on agent.project_long_runs in the settings")
    folder = folder_of(str(data.get("folder") or ""))
    permissions = Permissions.from_dict(data.get("permissions"))
    raw_plan = data.get("plan")
    ordered: list[ordering.Ordered] = []
    if raw_plan:
        tasks = plan.parse_plan(raw_plan, mode=permissions.mode, has_folder=bool(folder))
        ordered = ordering.order_overlaps(tasks)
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
    _pin(services, store, project)
    ordering.record(store, project.id, ordered)
    if data.get("long_run"):
        state = long_run.create(settings, services.database, project.id, data.get("long_run_hours"))
        store.log(project.id, YOU, "long run", f"a long run of at most {state.hours:g} h once it starts",
                  why="checkpoints at every safe point; resumed after a restart once checked again")
    return project


def _pin(services: SettingsView, store: ProjectStore, project: Project) -> None:
    """The project's fixed base (base.py), recorded and logged with the local changes it includes."""
    if not project.folder or not base.enabled(getattr(services, "settings", None)):
        return
    pinned = base.pin(project.folder, project.id)
    project.integration = {**project.integration, "base": pinned}
    store.save_project(project)
    skipped = pinned.get("skipped") or []
    store.log(project.id, "coordinator", "base", f"every worker starts from {base.describe(pinned)}",
              why=(f"local changes left out (too large, or caches): {', '.join(skipped[:8])}" if skipped else
                   "the folder as it was when the project was created"))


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
    ordered = ordering.order_overlaps([*[task for task in tasks if task.id not in removed], *added])
    store.replace_tasks(project.id, removed, ordering.merged(changed, ordering.changed_tasks(tasks, ordered)), added)
    store.log(project.id, YOU, "replan", f"branch {', '.join(removed)} replaced by "
              f"{', '.join(task.id for task in added)}", task_id=task_id)
    ordering.record(store, project.id, ordered)
    _waiting_again(store, project)
    return added


def rebase(services: "ChatWorkspace", store: ProjectStore, project: Project, task_id: str, note: str = "") -> Task:
    """Rebase and retry: task_id, the later task of a conflict of the integrated patch, waits for the earlier task(s)
    it clashed with and runs again on top of their changes; nothing else runs again."""
    _not_running(project)
    task = _task(store, project, task_id)
    clashes = [item for item in project.integration.get("clashes") or [] if item.get("later") == task_id]
    if not clashes:
        raise ProjectError(f"task {task_id} has no conflict to rebase: only the later task of two that changed the "
                           "same file is rebased")
    tasks = {item.id: item for item in store.tasks(project.id)}
    earlier = [str(item["earlier"]) for item in clashes if str(item.get("earlier")) in tasks]
    if any(tasks[name].status != DONE for name in earlier):
        raise ProjectError(f"the task {task_id} would run on top of is not done: run the project first")
    paths = sorted({str(item.get("path")) for item in clashes})
    task.depends = list(dict.fromkeys([*task.depends, *earlier]))
    task.status, task.note, task.result, task.ended_at = WAITING, "", {}, None
    line = (f"Rebased on {', '.join(dict.fromkeys(earlier))}: your previous changes to {', '.join(paths)} clashed "
            "with theirs, which your copy now holds; change only your own files.")
    note = " ".join(str(note or "").split())[:MAX_NOTE]
    task.goal = "\n".join(part for part in (task.goal, line, f"Note from the user: {note}" if note else "") if part)
    integration.save_changes(services, project, task, [])      # its old changes go: the new run replaces them
    for other in tasks.values():                               # what only waited for this decision goes on by itself
        if other.status == BLOCKED and other.note.startswith(integration.CLASH):
            other.status, other.note, other.result, other.ended_at = WAITING, "", {}, None
            store.save_task(other)
    project.integration = {**project.integration, "status": integration.NONE, "conflicts": [], "clashes": []}
    store.save_task(task)
    store.save_project(project)
    base.record(store, project, f"{task_id} now starts from the changes of {', '.join(dict.fromkeys(earlier))}",
                why="Rebase and retry", task_id=task_id)
    store.log(project.id, YOU, "rebase", f"{task_id} rebased on {', '.join(dict.fromkeys(earlier))} and run again",
              why=f"conflict on {', '.join(paths)}" + (f"; {note}" if note else ""), task_id=task_id)
    _waiting_again(store, project)
    return task


def apply(services: "ChatWorkspace", store: ProjectStore, project: Project, unverified: bool = False,
          hunk_ids: dict[str, list[str]] | None = None) -> list[str]:
    """The patch written (restore point first), or only the chosen hunks ({path: [hunk ids]}). A patch its checks
    did not verify, or a part of one, only with unverified=True: the user's explicit word, logged as such."""
    from engine.agents.projects import checks
    from engine.coding.strategies.arena import ArenaError

    _not_running(project)
    state = checks.state_of(project)
    try:
        written = integration.apply(services, project, unverified=unverified, hunk_ids=hunk_ids)
    except ArenaError as exc:
        store.save_project(project)              # the user's edits merged into the patch are kept
        raise ProjectError(str(exc)) from exc
    store.save_project(project)
    partial = project.integration.get("partial") or {}
    unchecked = "part of the patch" if partial else state
    store.log(project.id, YOU, "apply", f"integrated patch applied: {len(written)} file(s)"
              + (f", {partial['hunks']} of {partial['of']} hunks" if partial else "")
              + ("" if state == checks.VERIFIED and not partial else f", UNVERIFIED ({unchecked})"),
              why=f"restore point {project.integration.get('checkpoint')}")
    return written


def undo(services: "ChatWorkspace", store: ProjectStore, project: Project) -> list[str]:
    """The applied patch undone from its restore point; the files restored (the patch is ready again)."""
    from engine.coding.strategies.arena import ArenaError

    _not_running(project)
    checkpoint = project.integration.get("checkpoint")
    try:
        restored = integration.undo(services, project)
    except ArenaError as exc:
        raise ProjectError(str(exc)) from exc
    store.save_project(project)
    store.log(project.id, YOU, "undo", f"applied patch undone: {len(restored)} file(s) restored",
              why=f"restore point {checkpoint}")
    return restored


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
    """The project, its tasks, its log and its saved patch (the Arena record kept for it)."""
    _not_running(project)
    integration.forget(services, project)
    base.release(project.folder, project.id)
    store.delete(project.id)


async def forget_account(services: "AccountData", user_id: str) -> int:
    """Every project of the account removed (the account is deleted): a running one is stopped first, its running
    tasks with it, then its tasks, decisions and saved patch go. The number removed."""
    store = ProjectStore(services.database)
    removed = 0
    for project_id in store.ids_of(user_id):
        await runtime.stop(project_id)
        project = store.load(project_id)
        if project is None:
            continue
        try:
            integration.forget(services, project)
            base.release(project.folder, project.id)
        except OSError as exc:                  # the rows go all the same: a file left behind ages out with the Arena's
            logger.warning("Project %s: its saved patch was not removed: %s", project_id, exc)
        store.delete(project_id)
        removed += 1
    return removed
