"""
"Stop everything of mine" (SR26-19): ONE action that ends what runs for a user while he is not watching, and holds
what would start by itself until he presses Resume. Before it, the Agents button blocked new sub-agents only and the
chat's Stop ended the current turn: background runs, scheduled runs and their programs went on.

  stop_everything(services, runner, user_id)
      First his runs are HELD (engine/core/platform/agents_block.py set_held: nothing of his starts by itself
      meanwhile, see held_for there), then, his only (a turn, task or request without a user is the framework owner's:
      agents_block.user_key; another user's work is never touched):

        scheduled jobs    the running scheduler jobs that run agent turns (AGENT_JOB_KINDS: automations, recipes,
                          loops and goals, callbacks, also started with Run now): the turns started inside the job
                          (their task carries the job's id, log_context.field_of) end like the chat's Stop
                          (runner.stop: their open permission dialogs are refused), then the job's task is cancelled
                          (SchedulerService.cancel_job). A stopped automation run is recorded STOPPED_STATUS and its
                          schedule moves on to its next time (a 'once' one is switched off, as after a run); a loop or
                          a goal keeps its place and goes on after Resume. His other jobs (document indexing, a
                          recording's notes, the nightly batch) go on and are listed in `left`.
        background tasks  every running background task of his chats (engine/agents/runs/background_registry.py):
                          background sub-agents and workflows (their task is cancelled: it stops at its next await,
                          its next safe point), terminal commands started in the background (their process group is
                          killed, ShellSessionManager.stop_background) and watches.
        woken turns       a turn a background wake started in one of his chats (BackgroundWake.woken_turn): the Stop.
        detached turns    a turn he started to run on its own (a Reproduce run, engine/api/routes/chat/runs.py): its
                          task carries the job id log_context.DETACHED_JOB + chat; the Stop.
        project runs      his projects' coordinators (engine/agents/projects/runtime.py, only when that module was
                          ever loaded): a long run is paused (never resumed by itself), another one stops.

      Then it waits at most SETTLE_S for what was cancelled to end: a cancellation runs the engine's own cleanups,
      which kill the programs' whole process groups (engine/sandbox/core/process.py run_process, the shell sessions,
      the ProcessScope around a tool's threads); what is still ending is counted in `still_stopping`. Last, in the
      chats of what stopped, the open permission dialogs are refused and the "this command" / "this turn" grants end
      (GrantStore.end_turn_grants), except in a chat where a turn of his that is not one of these runs still works
      (his interactive chat: left alone, like that turn itself).

      Idempotent: a second press finds nothing of his running and keeps the first hold time. Two presses together
      run one after the other. What the runs already did (files written, messages sent) is not undone: the interface
      says so before and after.
  state(user_id) / resume(services, user_id)   the hold as the interface shows it; Resume lifts it. No burst: first
      (still held) every scheduled task of his that fell due while held moves on to its next normal time, recorded
      SKIPPED_STATUS (a 'once' one, or a callback, is switched off: the user stopped it for a reason); a loop or a
      goal keeps its place and goes on from there. Then the hold is lifted.

Loaded only by the action's route (engine/api/routes/chat/tasks.py): nothing here is on a turn's path.
"""

from __future__ import annotations

import asyncio
import logging
import sys
import weakref
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from engine.core import log_context
from engine.core.platform import agents_block

if TYPE_CHECKING:
    from engine.core.service_views import ChatProcesses, Scheduling

logger = logging.getLogger(__name__)

AGENT_JOB_KINDS = frozenset({"agent_task", "recipe", "loop", "callback"})
SYSTEM_KIND = "system"
LOOP_KIND = "loop"
SETTLE_S = 10.0
STOPPED_STATUS = "stopped by the user (Stop everything)"
SKIPPED_STATUS = "skipped while held (Stop everything)"

_serial: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = weakref.WeakKeyDictionary()


def state(user_id: str | None) -> dict[str, Any]:
    """The user's hold as the interface shows it."""
    return {"held": agents_block.held_for(user_id), "since": agents_block.held_since(user_id)}


def resume(services: "Scheduling | None", user_id: str | None) -> dict[str, Any]:
    """Resume: what fell due while held moves on to its next time (never a burst), then the hold is lifted; nothing
    stopped is started again. Returns the state and how many scheduled tasks were skipped."""
    skipped = _skip_due(getattr(getattr(services, "scheduler", None), "tasks", None), user_id) \
        if agents_block.held_for(user_id) else 0
    agents_block.set_held(user_id, False)
    logger.info("Runs resumed (Stop everything of mine lifted), %d scheduled task(s) skipped", skipped)
    return {**state(user_id), "skipped": skipped}


def _skip_due(tasks: Any, user_id: str | None) -> int:
    """His enabled scheduled tasks due now (they fell due while held): on to their next time (loops keep their place)."""
    if tasks is None:
        return 0
    owner = agents_block.user_key(None)
    ids = {user_id}
    if agents_block.user_key(user_id) == owner:          # the owner: also the tasks saved without a user, and his id
        ids |= {None} | ({owner} if owner != agents_block.OWNER else set())
    skipped = 0
    for task in [task for owner_id in ids for task in tasks.list(owner_id)]:
        if not task.get("enabled") or task.get("kind") == LOOP_KIND or not _due(task):
            continue
        try:
            tasks.mark_run(task, SKIPPED_STATUS)
            skipped += 1
        except Exception as exc:                          # that one fires at the next tick, as before
            logger.warning("A scheduled task due while held was not moved on: %s", exc)
    return skipped


async def stop_everything(services: "ChatProcesses", runner: Any, user_id: str | None) -> dict[str, Any]:
    """The action (see the module docstring); returns what it did, for the interface."""
    loop = asyncio.get_running_loop()
    lock = _serial.get(loop)
    if lock is None:
        lock = _serial[loop] = asyncio.Lock()
    async with lock:                                  # two presses together: one after the other
        return await _StopAll(services, runner, user_id).run()


class _StopAll:
    def __init__(self, services: "ChatProcesses", runner: Any, user_id: str | None):
        self.services, self.runner, self.user_id = services, runner, user_id
        self.who = agents_block.user_key(user_id)
        self.pending: list[asyncio.Future] = []      # what was cancelled, awaited at most SETTLE_S
        self.stopped_turns: set[asyncio.Task] = set()
        self.chats: set[str] = set()                  # the chats of what stopped: their dialogs and turn grants
        self.counts = {"scheduled": 0, "background": 0, "woken": 0, "detached": 0, "projects": 0}
        self.left: list[dict[str, str]] = []
        self.turns = runner.running_turns() if runner is not None and hasattr(runner, "running_turns") else []

    def mine(self, owner: str | None) -> bool:
        return agents_block.user_key(owner) == self.who

    async def run(self) -> dict[str, Any]:
        already = agents_block.held_for(self.user_id)
        agents_block.set_held(self.user_id, True)     # first: nothing of his starts by itself meanwhile
        jobs = self._scheduled_jobs()
        await self._background_tasks()
        self._woken_turns()
        self._project_runs()
        still = await self._settle()
        for job in jobs:
            self._record_stopped(job)
        revoked = self._revoke()
        result = {"held": True, "since": agents_block.held_since(self.user_id), "already_held": already,
                  "stopped": dict(self.counts), "revoked_grants": revoked, "still_stopping": still, "left": self.left}
        logger.info("Stop everything of mine: %s, %d turn grants ended, %d still stopping, %d jobs left running",
                    self.counts, revoked, still, len(self.left))
        return result

    # ------------------------------------------------------------------ what runs
    def _stop_turn(self, conversation_id: str, task: asyncio.Task) -> bool:
        if task in self.stopped_turns:
            return False
        self.runner.stop(conversation_id)             # the chat's Stop: its open permission dialogs are refused
        self.stopped_turns.add(task)
        self.pending.append(task)
        self.chats.add(conversation_id)
        return True

    def _scheduled_jobs(self) -> list[Any]:
        scheduler = getattr(self.services, "scheduler", None)
        stopped = []
        for job in list(getattr(scheduler, "running", {}).values()):
            if job.kind == SYSTEM_KIND or not self.mine(job.user_id):
                continue
            if job.kind not in AGENT_JOB_KINDS:
                self.left.append({"title": str(job.title), "kind": str(job.kind)})
                continue
            turns = [(cid, task) for cid, _, task in self.turns if log_context.field_of(task, "job_id") == job.id]
            for conversation_id, task in turns:
                self._stop_turn(conversation_id, task)
            cancelled = scheduler.cancel_job(job.id) if hasattr(scheduler, "cancel_job") else None
            if cancelled is not None:
                self.pending.append(cancelled)
            if cancelled is not None or turns:
                stopped.append(job)
                self.counts["scheduled"] += 1
        return stopped

    async def _background_tasks(self) -> None:
        registry = getattr(self.services, "background_tasks", None)
        mine = [task for task in (registry.running() if registry is not None else []) if self.mine(task.user_id)]
        stops = []
        for task in mine:
            if task.stop_with is not None:
                stops.append(registry.stop(task.conversation_id, task.id))   # a shell: its process group killed
            else:
                task.mark_stopped()
                if task.events is not None:
                    task.events.stop()
            if task.watcher is not None:
                self.pending.append(task.watcher)
            self.chats.add(task.conversation_id)
        self.counts["background"] += len(mine)
        for outcome in await asyncio.gather(*stops, return_exceptions=True):
            if isinstance(outcome, Exception):
                logger.warning("A background task did not stop cleanly: %s", outcome)

    def _woken_turns(self) -> None:
        """The turns a background wake started, and those he started to run on their own (a Reproduce run)."""
        wake = getattr(self.runner, "background_wake", None)
        for conversation_id, owner, task in self.turns:
            if not self.mine(owner):
                continue
            if wake is not None and wake.woken_turn(conversation_id) and self._stop_turn(conversation_id, task):
                self.counts["woken"] += 1
            elif log_context.field_of(task, "job_id").startswith(log_context.DETACHED_JOB) \
                    and self._stop_turn(conversation_id, task):
                self.counts["detached"] += 1

    def _project_runs(self) -> None:
        runtime = sys.modules.get("engine.agents.projects.runtime")       # never loaded: no project ever ran
        database = getattr(self.services, "database", None)
        if runtime is None or database is None:
            return
        from engine.agents.projects.store import ProjectStore

        store = ProjectStore(database)
        for project_id in runtime.running_ids():
            project = store.load(project_id)
            if project is None or not self.mine(project.user_id):
                continue
            self.pending.append(asyncio.ensure_future(_stop_project(runtime, store, project)))
            if project.conversation_id:
                self.chats.add(project.conversation_id)
            self.counts["projects"] += 1

    # ------------------------------------------------------------------ afterwards
    async def _settle(self) -> int:
        if not self.pending:
            return 0
        done, still = await asyncio.wait(set(self.pending), timeout=SETTLE_S)
        for future in done:                           # retrieved: no "exception never retrieved" in the log
            if not future.cancelled() and future.exception() is not None:
                logger.info("A stopped run ended with %s", type(future.exception()).__name__)
        return len(still)

    def _record_stopped(self, job: Any) -> None:
        """A stopped automation run: its outcome recorded, its schedule on to the next time (a loop keeps its place)."""
        tasks = getattr(getattr(self.services, "scheduler", None), "tasks", None)
        try:
            task = tasks.get(job.id) if tasks is not None else None    # None: a recipe run on demand
            if task is None or task["kind"] == LOOP_KIND:
                return
            if _due(task):
                tasks.mark_run(task, STOPPED_STATUS)
            else:
                tasks.record_run(job.id, STOPPED_STATUS)               # a Run now: the schedule does not move
        except Exception as exc:                      # the stop itself is done: only the record is missing
            logger.warning("The stopped run of a scheduled task was not recorded: %s", exc)

    def _revoke(self) -> int:
        permissions = getattr(self.services, "permissions", None)
        if permissions is None or not self.chats:
            return 0
        running = self.runner.running_turns() if self.runner is not None and hasattr(self.runner, "running_turns") \
            else []
        interactive = {cid for cid, _, task in running if task not in self.stopped_turns}
        revoked = 0
        for conversation_id in sorted(self.chats - interactive):
            permissions.cancel_conversation(conversation_id)
            revoked += permissions.grants.end_turn_grants(conversation_id)
        return revoked


async def _stop_project(runtime: Any, store: Any, project: Any) -> None:
    if not await runtime.pause(store, project):      # not a long run: it stops
        await runtime.stop(project.id)


def _due(task: dict) -> bool:
    """The task's scheduled time has come (it was a scheduled run, not a Run now)."""
    try:
        moment = datetime.fromisoformat(str(task.get("next_run_at") or ""))
    except ValueError:
        return False
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment <= datetime.now(timezone.utc)


__all__ = ["AGENT_JOB_KINDS", "SETTLE_S", "SKIPPED_STATUS", "STOPPED_STATUS", "resume", "state", "stop_everything"]
