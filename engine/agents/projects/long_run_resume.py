"""
A long run cut by an engine restart resumes by itself (A63-01): the scheduler's system job "Resume long project runs"
(engine/app/main.py, registered only with agent.project_long_runs on) calls resume_interrupted every minute.

WHICH RUNS: a long run still "active" (long_run.py) whose project no coordinator of this engine runs: the engine
stopped under it (a crash, a restart). A paused, cancelled, waiting or finished run is never touched, nor the run of
a user whose runs are held ("Stop everything of mine", engine/core/platform/agents_block.py held_for).

BEFORE IT RESUMES, in order (the first that fails leaves the run "waiting" for the user, with the reasons logged):
  deadline     past its deadline: the run ends "deadline" (a Run by the user opens a new window)
  resumes      at most long_run.MAX_AUTO_RESUMES automatic resumes in a window (a run that keeps dying waits)
  account      still there, not disabled, still allowed to run projects on this computer (the owner)
  chat         the project's chat (its workers' permissions and model) still exists
  workspace    its folder still exists and its fixed base is still in the repository (base.unchanged: read only)
Then a task with side effects the restart cut in the middle is marked "needs reconciliation" (never run again by
itself), the resume is logged with the checks, and the coordinator starts again (runtime.start): done tasks are never
run again, the stopped ones start again, the window and its deadline are the same.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Any, Callable

from engine.agents.projects import base, long_run, runtime
from engine.agents.projects.model import BLOCKED, DEADLINE_NOTE, P_STOPPED, RECONCILE_NOTE, Project
from engine.agents.projects.store import ProjectStore
from engine.core.platform import agents_block

if TYPE_CHECKING:
    from engine.core.service_views import ScheduledWork

logger = logging.getLogger(__name__)


async def recheck(services: "ScheduledWork", project: Project) -> list[str]:
    """Why the project may not resume unattended ([] = it may): its account, its chat, its folder and base."""
    from engine.security.auth.access_policy import user_is_owner

    problems = []
    if project.user_id is not None:
        user = services.users.get(project.user_id)
        if user is None:
            problems.append("its account no longer exists")
        elif user.get("disabled"):
            problems.append("its account is disabled")
        elif not user_is_owner(user):
            problems.append("its account may no longer run projects on this computer")
    if not project.conversation_id or not services.conversations.get_conversation(project.conversation_id):
        problems.append("its chat no longer exists")
    why = await asyncio.to_thread(base.unchanged, project)
    if why:
        problems.append(why)
    return problems


def reconcile_cut(store: ProjectStore, project: Project) -> list[str]:
    """The tasks with side effects the restart cut (runtime.reconcile blocked them): marked "needs reconciliation"."""
    marked = []
    for task in store.tasks(project.id):
        if task.side_effects and task.status == BLOCKED and task.note == runtime.INTERRUPTED_SIDE_EFFECTS:
            task.note = RECONCILE_NOTE
            store.save_task(task)
            store.log(project.id, "coordinator", "reconcile", f"{task.id} needs reconciliation",
                      why="the engine stopped while it ran", task_id=task.id)
            marked.append(task.id)
    return marked


async def resume_interrupted(services: "ScheduledWork", runner: Any, clock: Callable[[], float] = time.time) -> list[str]:
    """The long runs a restart cut, checked again and resumed (see the module docstring). The resumed project ids."""
    if not long_run.enabled(getattr(services, "settings", None)):
        return []
    rows, projects = long_run.LongRunStore(services.database), ProjectStore(services.database)
    resumed = []
    for state in rows.active():
        if runtime.is_running(state.project_id):
            continue
        project = projects.load(state.project_id)
        if project is None or agents_block.held_for(project.user_id):
            continue                                # gone, or its user's runs are held (Stop everything of mine)
        try:
            if await _resume_one(services, runner, rows, projects, runtime.reconcile(projects, project),
                                 long_run.LongRun(rows, state, clock)):
                resumed.append(project.id)
        except Exception as exc:                    # one run's trouble never stops the others' resume
            logger.warning("Long run of project %s not resumed: %s", project.id, exc)
    return resumed


async def _resume_one(services: "ScheduledWork", runner: Any, rows: long_run.LongRunStore, projects: ProjectStore,
                      project: Project, run: long_run.LongRun) -> bool:
    state = run.state
    reconcile_cut(projects, project)
    if run.expired():
        project.status, project.note = P_STOPPED, DEADLINE_NOTE + f"the long run's {state.hours:g} h are over"
        projects.save_project(project)
        run.mark(long_run.DEADLINE, project.note)
        run.safe_point(project, projects.tasks(project.id))
        projects.log(project.id, "coordinator", "deadline", "the long run reached its deadline while the engine "
                     "was stopped")
        return False
    if state.resumes >= long_run.MAX_AUTO_RESUMES:
        return _wait(run, projects, project, [f"it was resumed {state.resumes} times after a restart in this window"])
    problems = await recheck(services, project)
    state.checks = {"at": long_run.iso(run.clock()), "ok": not problems, "problems": problems}
    if problems:
        return _wait(run, projects, project, problems)
    state.resumes += 1
    rows.save(state)
    projects.log(project.id, "coordinator", "resume", "the long run resumed after a restart",
                 why="account, chat, folder and base checked again")
    try:
        await runtime.start(services, runner, projects, project)
    except RuntimeError as exc:                     # its chat went meanwhile, or it runs already
        return _wait(run, projects, project, [str(exc)])
    return True


def _wait(run: long_run.LongRun, projects: ProjectStore, project: Project, problems: list[str]) -> bool:
    """Not resumed: the run waits for the user, the reasons kept in its state and in the log."""
    why = "; ".join(problems)
    run.state.checks = {**run.state.checks, "ok": False, "problems": problems}
    run.mark(long_run.WAITING, "not resumed after a restart: " + why)
    run.safe_point(project, projects.tasks(project.id))
    projects.log(project.id, "coordinator", "resume", "the long run was not resumed after a restart", why=why)
    return False
