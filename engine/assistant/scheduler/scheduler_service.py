"""
Scheduling service: runs at the right time

  - the user's tasks
      reminder    -> notification (in the interface and on the desktop)
      agent_task  -> CarlEgid carries out the task in a dedicated chat "⏰ <title>"
                     and notifies the result (e.g. "every morning summarise the emails")
      recipe      -> a recipe run (engine/agents/recipes): its turns, its checks in the sandbox, its retries
      loop        -> one iteration of a loop in its own chat (engine/assistant/scheduler/loops.py)
      callback    -> CarlEgid writes first in the chat where the person asked for it (scheduler/callbacks.py)
  - the periodic system jobs (backup, document index refresh,
    learning from feedback...) registered with `add_system_job` (one per name: registering a name again
    updates that job, TM6).

It also keeps track of the running jobs, shown in the Activity panel. The user tasks of a user whose runs are held
("Stop everything of mine", engine/core/platform/agents_block.py held_for) stay due without firing until he resumes;
cancel_job() is how that action ends a running job (engine/agents/runs/stop_everything.py).

A system job is SINGLE-FLIGHT (R11.3): one run at a time; a tick that falls due while the job still runs is skipped
and counted (late ticks coalesce into the next run, they never queue). Per job the metrics of system_jobs(): last
start, last and maximum duration, runs, skipped ticks, failures and the class of the last error (never its text).
Distinct jobs stay independent.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Awaitable, Callable

from engine.core import log_context, stream_events
from engine.core.platform import agents_block
from engine.core.i18n import msg
from engine.core.ids import new_id
from engine.llm.residency import quiet
from engine.security.permissions.permission_manager import INSTALL_FIELD, MANDATE_FIELD, REPEAT_FIELD
from engine.assistant.scheduler import cut_runs
from engine.assistant.scheduler.automations import deliver_run, task_run_prompt
from engine.assistant.scheduler.event_triggers import detect_event, for_a_person
from engine.assistant.scheduler.inbox import COMPLETED, FAILED, InboxStore, record, task_source
from engine.assistant.scheduler.task_store import TaskStore

if TYPE_CHECKING:
    from engine.agents.chat.runner import ChatRunner
    from engine.assistant.scheduler.run_outcome import RunOutcome
    from engine.core.service_views import ScheduledWork

logger = logging.getLogger(__name__)

TICK_SECONDS = 30
# The system jobs due at the first tick (run_soon: backup, checkpoint, index upgrade, cleanups...) start this far apart,
# not all at once on top of the start-up's own work and the first requests (PERF1: their database and file work on the
# loop piled up into 100-300 ms stalls in the first seconds, measured 2026-12-10)
STARTUP_SPREAD_S = 0.5
AGENT_TASK_NOTE = (
    "[Scheduled task run automatically: the user is not present. Carry out the task and end with "
    "a short, clear report; actions that require permission will be denied.]\n\n"
)


@dataclass
class SystemJob:
    name: str
    interval_s: float
    action: Callable[[], Awaitable[None]]
    last_run: float = 0.0
    task: asyncio.Task | None = None       # the run in progress (single-flight)
    last_start: float | None = None
    last_duration_s: float | None = None
    max_duration_s: float = 0.0
    runs: int = 0
    skipped: int = 0                       # ticks that fell due while the job was still running
    failures: int = 0
    last_error: str = ""                   # the class of the last exception (never its text)

    def metrics(self) -> dict:
        return {"name": self.name, "interval_s": self.interval_s,
                "running": self.task is not None and not self.task.done(), "last_start": self.last_start, "last_duration_s": self.last_duration_s,
                "max_duration_s": round(self.max_duration_s, 3), "runs": self.runs, "skipped": self.skipped,
                "failures": self.failures, "last_error": self.last_error}


@dataclass
class RunningJob:
    id: str
    title: str
    kind: str
    user_id: str | None
    started_at: float = field(default_factory=time.time)
    detail: str = ""
    tokens: int = 0                    # tokens the model wrote in the running turn (activity events; goals' budget)
    outcome: RunOutcome | None = None  # the last unattended turn's outcome (run_outcome.py), set by _consume


class SchedulerService:
    def __init__(self, services: "ScheduledWork", tasks: TaskStore):
        self._services = services
        self.tasks = tasks
        # What ran while the person was away (inbox.py); none over a stand-in store (tests)
        self.inbox = InboxStore(tasks.database) if isinstance(tasks, TaskStore) else None
        self._runner: "ChatRunner | None" = None
        self._system_jobs: list[SystemJob] = []
        self._loop_task: asyncio.Task | None = None
        self._job_tasks: set[asyncio.Task] = set()
        self._by_job: dict[str, asyncio.Task] = {}      # job id -> its task (the jobs spawned with an id: cancel_job)
        self.running: dict[str, RunningJob] = {}

    # ------------------------------------------------------------------ #
    # Configuration and main loop
    # ------------------------------------------------------------------ #

    def attach_runner(self, runner: "ChatRunner") -> None:
        self._runner = runner

    @property
    def runner(self) -> "ChatRunner | None":
        """The chat runner (system jobs that start background work: a long project run resumed)."""
        return self._runner

    def add_system_job(self, name: str, interval_s: float, action: Callable[[], Awaitable[None]], run_soon: bool = False) -> None:
        """A periodic system job. Its name is its id (TM6): a second registration of a name updates that job (interval
        and action; its metrics, its schedule and a run in progress are kept), it never adds a second one."""
        known = next((job for job in self._system_jobs if job.name == name), None)
        if known is not None:
            known.interval_s, known.action = interval_s, action
            logger.info("System job registered again, updated (not duplicated): %s", name)
            return
        job = SystemJob(name, interval_s, action)
        if not run_soon:
            job.last_run = time.time()
        self._system_jobs.append(job)

    def start(self) -> None:
        if self._loop_task is not None and not self._loop_task.done():
            return                                 # already running: a second start never adds a second loop
        cut_runs.settle(self.tasks)
        self._loop_task = asyncio.create_task(self._loop())

    def is_running(self) -> bool:
        """The main loop runs (started and neither stopped nor crashed)."""
        return self._loop_task is not None and not self._loop_task.done()

    async def stop(self) -> None:
        tasks = [t for t in [self._loop_task, *self._job_tasks] if t and not t.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks, timeout=10)

    async def _loop(self) -> None:
        spread_s = STARTUP_SPREAD_S                # the first tick only (the start-up)
        while True:
            try:
                await self._tick(spread_s)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Scheduler error")
            spread_s = 0.0
            await asyncio.sleep(TICK_SECONDS)

    async def _tick(self, spread_s: float = 0.0) -> None:
        """Starts what is due; with `spread_s` the system jobs due together start that many seconds apart."""
        if quiet.active():                         # a benchmark runs (B1): the due work waits, then runs as usual
            self._hold_for_quiet()
            return
        for task in self.tasks.due(datetime.now().astimezone()):
            if any(job.id == task["id"] for job in self.running.values()):
                continue           # already running (e.g. a long task with a short interval)
            if agents_block.held_for(task.get("user_id")):
                continue           # his runs are held (Stop everything of mine): due again at the next tick
            self._spawn(self._run_user_task(task), job_id=task["id"])
        now, delay_s = time.time(), 0.0
        for job in self._system_jobs:
            if now - job.last_run >= job.interval_s:
                job.last_run = now
                if job.task is not None and not job.task.done():
                    job.skipped += 1           # still running: this tick coalesces into the next run
                    continue
                job.task = self._spawn(self._run_system_job(job, delay_s), job_id=job.name)
                delay_s += spread_s

    def _hold_for_quiet(self) -> None:
        """Counts what quiet benchmark mode held back this tick (a job counted once per tick it was due)."""
        now = time.time()
        for _ in self.tasks.due(datetime.now().astimezone()):
            quiet.deferred("user_task")
        for job in self._system_jobs:
            if now - job.last_run >= job.interval_s:
                quiet.deferred("system_job")

    def _spawn(self, coroutine, job_id: str | None = None) -> asyncio.Task:
        """A tracked job task; its log lines carry the job's id ("j=", a fresh one when none is given)."""
        task = asyncio.create_task(log_context.bound(coroutine, job_id=job_id or log_context.new_turn_id()))
        self._job_tasks.add(task)
        task.add_done_callback(self._job_tasks.discard)
        by_job = getattr(self, "_by_job", None)          # None: a stand-in scheduler (tests)
        if job_id and by_job is not None:
            by_job[job_id] = task
            task.add_done_callback(lambda done: by_job.pop(job_id, None) if by_job.get(job_id) is done else None)
        return task

    def cancel_job(self, job_id: str) -> asyncio.Task | None:
        """Cancels the running job spawned with this id (its turns are stopped by the caller first); its task, to
        await, or None when no such job runs."""
        task = self._by_job.get(job_id)
        if task is None or task.done():
            return None
        task.cancel()
        return task

    # ------------------------------------------------------------------ #
    # Execution
    # ------------------------------------------------------------------ #

    async def _run_system_job(self, job: SystemJob, delay_s: float = 0.0) -> None:
        if delay_s > 0:
            await asyncio.sleep(delay_s)           # spread over the start-up (STARTUP_SPREAD_S); single-flight already
        running = RunningJob(new_id(), job.name, "system", None, detail=self._job_detail(job))
        self.running[running.id] = running
        job.last_start, started = time.time(), time.monotonic()
        try:
            await job.action()
        except Exception as exc:
            job.failures += 1
            job.last_error = type(exc).__name__
            logger.exception("System job failed: %s", job.name)
        finally:
            job.runs += 1
            job.last_duration_s = round(time.monotonic() - started, 3)
            job.max_duration_s = max(job.max_duration_s, job.last_duration_s)
            self.running.pop(running.id, None)

    @staticmethod
    def _job_detail(job: SystemJob) -> str:
        """What the Activity panel shows of a system job: its previous duration and the late ticks it skipped."""
        if not job.runs:
            return ""
        detail = msg("last run {last} s, longest {longest} s", last=f"{job.last_duration_s or 0:.1f}",
                     longest=f"{job.max_duration_s:.1f}")
        return detail + (msg(", {count} late ticks skipped", count=job.skipped) if job.skipped else "")

    def system_jobs(self) -> list[dict]:
        """The metrics of every system job (single-flight runs, durations, skipped ticks, failures)."""
        return [job.metrics() for job in self._system_jobs]

    async def _run_user_task(self, task: dict) -> None:
        from engine.assistant.scheduler.run_outcome import RunFailed   # on first use: not a start-up module

        running = RunningJob(task["id"], task["title"], task["kind"], task["user_id"])
        self.running[running.id] = running
        if task["kind"] == "loop":                     # a loop decides its own next run (engine/assistant/scheduler/loops.py)
            from engine.assistant.scheduler.loops import run_iteration
            try:
                await run_iteration(self, task, running)
            finally:
                self.running.pop(running.id, None)
            return
        try:
            if task["schedule_type"] == "event":
                # Event trigger: the task runs only when its event happened since the last check
                happened, state = await detect_event(self._services, task, self._is_restricted(task))
                self.tasks.set_state(task["id"], state)
                if not happened:
                    self.tasks.schedule_next_check(task)
                    return
                if task["kind"] == "reminder":                 # a person reads it, no model does
                    happened = for_a_person(happened)
                task = {**task, "prompt": f"{task['prompt']}\n\n[Event detected]\n{happened}".strip()}
            if task["kind"] == "reminder":
                self.tasks.notify(task["user_id"], msg("⏰ {title}", title=task["title"]), task["prompt"] or task["title"])
                self.tasks.mark_run(task, "reminder sent")
            elif task["kind"] == "callback":
                from engine.assistant.scheduler import callbacks
                conversation_id, status = await callbacks.run(self, task, running)
                self.tasks.mark_run(task, status, conversation_id)
                record(self._services, task["user_id"], task["title"], task_source(task), COMPLETED, conversation_id,
                       task_id=task["id"], detail=status)
            else:
                run = self.run_recipe_task if task["kind"] == "recipe" else self.run_agent_task
                conversation_id, report = await run(task, running)
                from engine.assistant.personal.pick_up import add_to_briefing
                # Morning briefing: the "Picking up where you left off" section (memory.briefing_pick_up; off = as is)
                report = await add_to_briefing(self._services, task, conversation_id, report)
                # Notification (and push / email), the task's last status and the inbox item: by the turn's outcome
                status = await deliver_run(self._services, task, task_source(task), report, conversation_id,
                                           running.outcome)
                self.tasks.mark_run(task, status, conversation_id)
        except Exception as exc:
            logger.exception("Scheduled task failed: %s", task["title"])
            chat = getattr(exc, "conversation_id", "") or task.get("conversation_id")
            outcome = exc.outcome.summary() if isinstance(exc, RunFailed) else {"status": "error", "why": str(exc)}
            if task["kind"] != "reminder":
                record(self._services, task["user_id"], task["title"], task_source(task), FAILED,
                       chat, task_id=task["id"], detail=str(exc), payload={"outcome": outcome})
            self.tasks.notify(task["user_id"], msg("⚠️ {title}", title=task["title"]),
                              msg("Task failed: {error}", error=str(exc)), chat)
            self.tasks.mark_run(task, f"error: {exc}", chat)
            from engine.integrations.webhooks import schedule_automation_webhooks
            schedule_automation_webhooks(self._services, task, "failed", chat, error=str(exc))
        finally:
            self.running.pop(running.id, None)

    def _is_restricted(self, task: dict) -> bool:
        """Tasks of network users keep their limits (also when the account no longer exists)."""
        from engine.security.auth.access_policy import user_is_owner

        user = self._services.users.get(task["user_id"]) if task["user_id"] else None
        return task["user_id"] is not None and (user is None or not user_is_owner(user))

    async def run_agent_task(self, task: dict, running: RunningJob) -> tuple[str, str]:
        """Carries out the task with the agent in a dedicated chat; returns (chat, report)."""
        from engine.agents.chat.runner import ChatTurnRequest
        from engine.assistant.scheduler.run_outcome import RunFailed

        if not self._runner:
            raise RuntimeError("engine not ready")
        store = self._services.conversations
        conversation = store.get_conversation(task["conversation_id"]) if task["conversation_id"] else None
        if not conversation:
            conversation = store.create_conversation(title=f"⏰ {task['title']}", user_id=task["user_id"])
        user = self._services.users.get(task["user_id"]) if task["user_id"] else None
        restricted = self._is_restricted(task)
        from engine.memory.memory_extractor import mark_automation_conversation
        mark_automation_conversation(conversation["id"])          # unattended turn: never a source of memories
        request = ChatTurnRequest(
            conversation_id=conversation["id"], message=AGENT_TASK_NOTE + task_run_prompt(self._services, task),
            user_id=task["user_id"], user_display_name=user["display_name"] if user else None,
            computer_access=not restricted, restricted=restricted,
            autonomous=True,                                       # unattended: nobody can answer a question
        )
        request = cut_runs.request(self, task, request)
        try:
            report = await self._consume(self._runner.stream_turn(request), task, running)
        except RunFailed as exc:
            exc.conversation_id = conversation["id"]
            raise
        return conversation["id"], report

    async def run_recipe_task(self, task: dict, running: RunningJob) -> tuple[str, str]:
        """A scheduled recipe (prompt = the recipe YAML): its turns and checks unattended; returns (chat, report)."""
        from engine.agents.recipes.recipe import parse_recipe, render
        from engine.agents.recipes.runner import run_recipe
        from engine.assistant.scheduler.run_outcome import RunFailed

        if not self._runner:
            raise RuntimeError("engine not ready")
        rendered = render(parse_recipe(task["prompt"]), task.get("recipe_params") or {})
        user = self._services.users.get(task["user_id"]) if task["user_id"] else None
        restricted = self._is_restricted(task)
        conversations: list[str] = []
        cut_runs.refuse_repeat(self.tasks, task)

        def remember(conversation_id: str) -> None:
            from engine.memory.memory_extractor import mark_automation_conversation
            mark_automation_conversation(conversation_id)       # unattended turn: never a source of memories
            conversations.append(conversation_id)

        folder = task.get("recipe_folder") or ""
        stream = run_recipe(self._runner, self._services, rendered, user_id=task["user_id"],
                            user_display_name=user["display_name"] if user else None, restricted=restricted,
                            conversation_id=task["conversation_id"], project_folder=Path(folder) if folder else None,
                            autonomous=True, on_conversation=remember)
        try:
            report = await self._consume(stream, task, running, keep_errors=True)
        except RunFailed as exc:
            exc.conversation_id = conversations[0] if conversations else ""
            raise
        return (conversations[0] if conversations else ""), report

    async def _consume(self, stream, task: dict, running: RunningJob, keep_errors: bool = False) -> str:
        """
        Reads an unattended turn stream: permissions answered from the task's grants, the final answer kept
        (keep_errors: the error events are appended to it, e.g. a recipe whose checks still fail). The turn's outcome
        (run_outcome.py) goes to running.outcome; an ERROR one (the model unavailable, a crash, a stream cut, no
        answer) raises RunFailed: an unattended turn that failed is never taken for an answer (CRIT-6).
        """
        from engine.assistant.scheduler.run_outcome import ERROR, RunFailed, RunOutcome

        outcome = RunOutcome()
        async for sse in stream:
            event = stream_events.from_sse(sse)
            outcome.observe(event)
            if event["type"] == "permission_request":
                # Nobody is there to approve: only the tools the user granted when creating the task are allowed;
                # a package install never is (agent.confirm_installs: it needs the user's explicit OK every time), nor
                # an action whose target only a tool result named (SEC-16a: an instruction read in content)
                # nor an action the run had already done when it was cut (cut_runs.py)
                granted = (event.get("tool") in task.get("allowed_tools", []) and not event.get(INSTALL_FIELD)
                           and not event.get(MANDATE_FIELD) and not event.get(REPEAT_FIELD))
                self._services.permissions.resolve(event["request_id"], "allow_once" if granted else "deny")
            elif event["type"] == "status":
                running.detail = event["text"]
            elif event["type"] == "activity":
                running.tokens = max(running.tokens, int(event.get("output_tokens") or 0))
        running.outcome = outcome
        if outcome.status == ERROR:
            raise RunFailed(outcome)
        report = outcome.report.strip()
        return "\n\n".join([report, *outcome.errors]).strip() if keep_errors else report

    def start_background_job(self, title: str, kind: str, user_id: str | None, work) -> str:
        """
        Starts a background job visible in the Activity panel.
        `work(progress)` is an asynchronous function; progress(text) updates the detail shown.
        """
        job = RunningJob(new_id(), title, kind, user_id)
        self.running[job.id] = job

        async def progress(text: str) -> None:
            job.detail = text

        async def runner() -> None:
            try:
                await work(progress)
            except Exception:
                logger.exception("Background job failed: %s", title)
            finally:
                self.running.pop(job.id, None)

        self._spawn(runner(), job_id=job.id)
        return job.id

    # ------------------------------------------------------------------ #
    # State for the interface
    # ------------------------------------------------------------------ #

    def running_jobs(self, user_id: str | None) -> list[dict]:
        return [
            {"id": job.id, "title": job.title, "kind": job.kind, "detail": job.detail,
             "elapsed_s": int(time.time() - job.started_at)}
            for job in self.running.values() if job.user_id == user_id or job.kind == "system"
        ]
