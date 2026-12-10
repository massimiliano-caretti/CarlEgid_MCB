"""
The coordinators running in this engine, one per project at most, and what a restart left behind.

  start(services, runner, project)   the coordinator as an asyncio task of the engine (it outlives the request and
                                     any chat); the real workers (workers.py), the batch's room rule, one generation
                                     at a time (concurrency.py)
  stop(project_id)                   the project stops: its running tasks are stopped and saved, then it ends
  stop_task(project_id, task_id)     one worker stops; the others go on
  reconcile(store, project)          a project the database says is running but no coordinator here runs (the
                                     engine stopped meanwhile): its running tasks become stopped (run again by the
                                     next run) or, with side effects, blocked until the user reopens them; the project
                                     is stopped, with a note and a decision. Read paths call it, so a restart needs no
                                     start-up hook
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from engine.agents.projects import integration, plan
from engine.agents.projects.concurrency import Gate, batch_room, generations
from engine.agents.projects.coordinator import Coordinator
from engine.agents.projects.model import BLOCKED, P_FAILED, P_RUNNING, P_STOPPED, RUNNING, STOPPED, Project, Task
from engine.agents.projects.roles import Executor
from engine.agents.projects.store import ProjectStore

if TYPE_CHECKING:
    from engine.core.service_views import AgentJobs

logger = logging.getLogger(__name__)

INTERRUPTED = "interrupted: the engine stopped while it ran; run it again to resume"
INTERRUPTED_SIDE_EFFECTS = ("interrupted while running: it may already have acted outside its worktree; reopen it "
                            "to run it again")
RESTART_NOTE = "stopped by an engine restart"

_RUNNING: dict[str, tuple[asyncio.Task, Coordinator]] = {}


def coordinator_of(project_id: str) -> Coordinator | None:
    entry = _RUNNING.get(project_id)
    return entry[1] if entry is not None and not entry[0].done() else None


def is_running(project_id: str) -> bool:
    return coordinator_of(project_id) is not None


def reconcile(store: ProjectStore, project: Project) -> Project:
    if project.status != P_RUNNING or is_running(project.id):
        return project
    for task in store.tasks(project.id):
        if task.status != RUNNING:
            continue
        if task.side_effects:
            task.status, task.note = BLOCKED, INTERRUPTED_SIDE_EFFECTS
        else:
            task.status, task.note = STOPPED, RESTART_NOTE
        store.save_task(task)
    project.status, project.note = P_STOPPED, INTERRUPTED
    store.save_project(project)
    store.log(project.id, "coordinator", "interrupted", "the project stopped with the engine", why=INTERRUPTED)
    return project


def _ancestors(tasks: list[Task]) -> dict[str, list[str]]:
    return {task.id: plan.ancestors(tasks, task.id) for task in tasks}


def coordinator_for(services: "AgentJobs", store: ProjectStore, project: Project, executor: Executor, *,
                    known: Callable[[str], bool] | None = None, room: Callable[[], Awaitable[int]] | None = None
                    ) -> Coordinator:
    """The coordinator of a project, with the integrated patch kept in the Arena store."""
    return Coordinator(
        store, project.id, executor, gate=Gate(generations(services.settings)), room=room, known=known,
        changes=lambda current, task, changes: integration.save_changes(services, current, task, changes),
        integrate=lambda current, tasks: integration.prepare(services, current, tasks, _ancestors(tasks)))


async def start(services: "AgentJobs", runner: Any, store: ProjectStore, project: Project,
                executor: Executor | None = None, known: Callable[[str], bool] | None = None) -> Coordinator:
    """Starts the project's coordinator (RuntimeError when it already runs or its chat is gone)."""
    if is_running(project.id):
        raise RuntimeError("the project is already running")
    room = None
    if executor is None:
        from engine.agents.projects.workers import executor_for

        workers = executor_for(services, project)  # type: ignore[arg-type]
        if workers is None:
            raise RuntimeError("the project's chat no longer exists")
        executor, known = workers, workers.known
        room = batch_room(services, runner, workers.context.model_name)
    coordinator = coordinator_for(services, store, project, executor, known=known, room=room)
    job = asyncio.get_running_loop().create_task(_run(store, coordinator), name=f"project-{project.id}")
    _RUNNING[project.id] = (job, coordinator)
    await asyncio.sleep(0)                         # the run marks the project running before the answer
    return coordinator


async def _run(store: ProjectStore, coordinator: Coordinator) -> None:
    try:
        await coordinator.run()
    except asyncio.CancelledError:
        pass
    except Exception as exc:                       # never the engine's: the project says it failed
        logger.exception("Project %s: the coordinator failed", coordinator.project_id)
        project = store.load(coordinator.project_id)
        if project is not None:
            project.status, project.note = P_FAILED, f"the coordinator failed: {type(exc).__name__}: {exc}"[:500]
            store.save_project(project)
    finally:
        entry = _RUNNING.get(coordinator.project_id)
        if entry is not None and entry[1] is coordinator:
            _RUNNING.pop(coordinator.project_id, None)


async def stop(project_id: str) -> bool:
    entry = _RUNNING.get(project_id)
    if entry is None or entry[0].done():
        return False
    entry[0].cancel()
    await asyncio.gather(entry[0], return_exceptions=True)
    return True


def stop_task(project_id: str, task_id: str) -> bool:
    coordinator = coordinator_of(project_id)
    return bool(coordinator is not None and coordinator.stop_task(task_id))


def poke(project_id: str) -> None:
    coordinator = coordinator_of(project_id)
    if coordinator is not None:
        coordinator.poke()


async def wait(project_id: str) -> None:
    """Until the project's coordinator ends (tests, the CLI's --wait)."""
    entry = _RUNNING.get(project_id)
    if entry is not None:
        await asyncio.gather(entry[0], return_exceptions=True)
