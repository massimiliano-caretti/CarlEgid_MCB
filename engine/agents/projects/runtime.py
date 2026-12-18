"""
The coordinators running in this engine, one per project at most, and what a restart left behind.

  start(services, runner, project)   the coordinator as an asyncio task of the engine (it outlives the request and
                                     any chat); the real workers (workers.py), the batch's room rule, one generation
                                     at a time (concurrency.py)
  start_checks(services, store, p)   the integration checks of the ready patch again (checks.py), as a job of the
                                     engine; the project counts as running until they end
  stop(project_id)                   the project stops: its running tasks are stopped and saved, then it ends (or its
                                     checks stop: the patch stays unverified)
  stop_task(project_id, task_id)     one worker stops; the others go on
  pause / cancel                     a long run (long_run.py, A63-01) stops as stop() does, its state "paused" (a
                                     Run resumes it in the same window) or "cancelled" (never resumed by itself)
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
_CHECKING: dict[str, asyncio.Task] = {}             # the integration checks run again on their own (start_checks)
Verify = Callable[[Project, list[Task]], Awaitable[dict]]
CHECKS_INTERRUPTED = "the engine stopped while the checks ran: run them again"


def coordinator_of(project_id: str) -> Coordinator | None:
    entry = _RUNNING.get(project_id)
    return entry[1] if entry is not None and not entry[0].done() else None


def checking(project_id: str) -> bool:
    job = _CHECKING.get(project_id)
    return job is not None and not job.done()


def is_running(project_id: str) -> bool:
    return coordinator_of(project_id) is not None or checking(project_id)


def running_ids() -> list[str]:
    """The projects whose coordinator or checks run now ("Stop everything of mine")."""
    return [project_id for project_id in {*_RUNNING, *_CHECKING} if is_running(project_id)]


def reconcile(store: ProjectStore, project: Project) -> Project:
    from engine.agents.projects import checks

    if checks.state_of(project) == checks.RUNNING and not is_running(project.id):
        checks.set_state(project, checks.UNVERIFIED, CHECKS_INTERRUPTED)
        store.save_project(project)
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
                    known: Callable[[str], bool] | None = None, room: Callable[[], Awaitable[int]] | None = None,
                    verify: Verify | None = None) -> Coordinator:
    """The coordinator of a project, with the integrated patch kept in the Arena store (and checked by `verify`); a
    long run's (long_run.py) with its checkpoints, its deadline and the chat turns first."""
    from engine.agents.projects import long_run

    run = long_run.controller(getattr(services, "settings", None), store.database, project.id)
    return Coordinator(
        store, project.id, executor, gate=Gate(generations(services.settings)), room=room, known=known,
        changes=lambda current, task, changes: integration.save_changes(services, current, task, changes),
        integrate=lambda current, tasks: integration.prepare(services, current, tasks, _ancestors(tasks)),
        verify=verify, long_run=run, yield_to=None if run is None else _chat_turn_running(services))


def _chat_turn_running(services: "AgentJobs") -> Callable[[], bool]:
    """True while a chat turn runs (the residency policy's count): a long run starts no new task meanwhile."""
    return lambda: bool(getattr(getattr(services, "residency", None), "turn_active", False))


async def start(services: "AgentJobs", runner: Any, store: ProjectStore, project: Project,
                executor: Executor | None = None, known: Callable[[str], bool] | None = None,
                verify: Verify | None = None) -> Coordinator:
    """Starts the project's coordinator (RuntimeError when it already runs or its chat is gone)."""
    if is_running(project.id):
        raise RuntimeError("the project is already running")
    room = None
    if executor is None:
        workers = _workers(services, project)
        executor, known, verify = workers, workers.known, getattr(workers, "verify_patch", None)
        room = batch_room(services, runner, workers.context.model_name)
    coordinator = coordinator_for(services, store, project, executor, known=known, room=room, verify=verify)
    job = asyncio.get_running_loop().create_task(_run(store, coordinator), name=f"project-{project.id}")
    _RUNNING[project.id] = (job, coordinator)
    await asyncio.sleep(0)                         # the run marks the project running before the answer
    return coordinator


def _workers(services: "AgentJobs", project: Project) -> Any:
    from engine.agents.projects.workers import executor_for

    workers = executor_for(services, project)  # type: ignore[arg-type]
    if workers is None:
        raise RuntimeError("the project's chat no longer exists")
    return workers


async def start_checks(services: "AgentJobs", store: ProjectStore, project: Project,
                       verify: Verify | None = None) -> None:
    """The integration checks of the project's ready patch again, as a job of the engine (the project counts as
    running meanwhile: nothing is applied, run or deleted under them). RuntimeError when it runs or its chat is gone;
    ValueError when it has no ready patch."""
    from engine.agents.projects import checks

    if is_running(project.id):
        raise RuntimeError("the project is running: its checks wait until it ends")
    if project.integration.get("status") != integration.READY:
        raise ValueError("the project has no integrated patch ready to check")
    verify = verify or getattr(_workers(services, project), "verify_patch", None)
    if verify is None:
        raise RuntimeError("the project's workers cannot run its checks")
    tasks = store.tasks(project.id)
    checks.set_state(project, checks.RUNNING, "the project's tests run on the combined change")
    store.save_project(project)
    job = asyncio.get_running_loop().create_task(checks.run_and_log(store, project, tasks, verify),
                                                 name=f"project-checks-{project.id}")
    _CHECKING[project.id] = job
    job.add_done_callback(lambda done: _CHECKING.pop(project.id, None) if _CHECKING.get(project.id) is done
                          else None)
    await asyncio.sleep(0)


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
        if coordinator.long_run is not None:       # a decision of the user, never an automatic resume
            from engine.agents.projects.long_run import WAITING

            coordinator.long_run.mark(WAITING, f"the coordinator failed: {type(exc).__name__}")
    finally:
        entry = _RUNNING.get(coordinator.project_id)
        if entry is not None and entry[1] is coordinator:
            _RUNNING.pop(coordinator.project_id, None)


async def stop(project_id: str) -> bool:
    entry = _RUNNING.get(project_id)
    job = entry[0] if entry is not None else _CHECKING.get(project_id)
    if job is None or job.done():
        return False
    job.cancel()
    await asyncio.gather(job, return_exceptions=True)
    return True


async def pause(store: ProjectStore, project: Project, cancel: bool = False) -> bool:
    """A long run pauses (Run resumes it in its window) or is cancelled: its running tasks stop and are saved, as
    stop() does, under the pause's or the cancel's note. False when the project is not a long run."""
    from engine.agents.projects import long_run
    from engine.agents.projects.model import CANCEL_NOTE, PAUSE_NOTE

    note, kind = (CANCEL_NOTE, long_run.CANCELLED) if cancel else (PAUSE_NOTE, long_run.PAUSED)
    coordinator = coordinator_of(project.id)
    run = coordinator.long_run if coordinator is not None else None
    if run is None:
        rows = long_run.LongRunStore(store.database)
        state = rows.get(project.id)
        if state is None:
            return False
        run = long_run.LongRun(rows, state)
    if not cancel and coordinator is None and run.state.state != long_run.ACTIVE:
        return True                                 # nothing runs nor waits to resume: nothing to pause
    run.mark(kind, note)
    if coordinator is not None:
        coordinator.stop_note = note
        await stop(project.id)
    elif cancel and project.status != P_FAILED:
        project.status, project.note = P_STOPPED, note
        store.save_project(project)
    store.log(project.id, "you", "cancel" if cancel else "pause", "long run cancelled" if cancel else "long run paused")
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
    job = _CHECKING.get(project_id)
    if job is not None:
        await asyncio.gather(job, return_exceptions=True)
