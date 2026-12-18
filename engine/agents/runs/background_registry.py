"""
Background tasks of the chats: the work that goes on after the tool call that started it (like Claude Code's
run_in_background), one registry for the whole engine, its entries grouped by chat.

  BackgroundTask          id, conversation, kind ("shell": shell_session start; "watch": shell_session watch, a
                          streaming watch of an output, engine/agents/runs/output_watch.py; "agent": delegate_task
                          background=true, engine/agents/delegation/background.py), label, command, started_at /
                          ended_at, status (running, exited = code 0, failed = any other code or no code, stopped =
                          stopped by the person or the agent), exit code, output file (its tail is readable), summary
                          (a sub-agent's one-line result), notify_on_exit, noticed (the model already knows it ended),
                          hops (how many background wakes led to the turn that started it)
  BackgroundTaskRegistry
      register(...)       a new running task; `wait` (a coroutine function returning the exit code) is awaited by a
                          watcher task that finishes the entry; `stop` (a coroutine function) is how to stop it
      finish(task, code)  the task ended by itself (the watcher calls it; a kind without a process calls it itself)
      stop(cid, id)       stops a running task through its own `stop` (shell: ShellSessionManager.stop_background)
      tasks(cid) / get(cid, id) / unnoticed(cid) / take_unnoticed(cid) / output_tail(task)
      running()           every chat's running tasks ("Stop everything of mine", engine/agents/runs/stop_everything.py);
                          a task's `watcher` is the asyncio task awaiting its end (None without an event loop)
      subscribe(callback) called with every task that ENDED BY ITSELF (never a stopped one): the wake of the idle
                          chat (engine/agents/chat/background_wake.py) listens here
      events: a task may carry `events` (an OutputWatch: has_events / note / take_note / stop): its matched lines
      with_events(cid)    the chat's tasks with events the model was not told yet (start order)
      report_events(task) / subscribe_events(callback)   new events of a task (the wake of the idle chat listens)
      set_turn_hops(cid, n)  the hop count of the turn running in the chat (a woken turn: one more than its tasks)
      forget(cid)         the chat was deleted

Only metadata is kept (the processes belong to their owner, e.g. the chat terminals, a Releasable of their own); a chat
keeps at most MAX_FINISHED_PER_CHAT finished entries (the oldest go first), running ones are never dropped.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from engine.core.ids import new_id, utc_now_iso

logger = logging.getLogger(__name__)

RUNNING, EXITED, FAILED, STOPPED = "running", "exited", "failed", "stopped"
KIND_SHELL, KIND_AGENT = "shell", "agent"
KIND_WATCH = "watch"
MAX_FINISHED_PER_CHAT = 32
TAIL_WINDOW = 64 * 1024              # bytes of the output read for its tail (an output can be huge: never read whole)


# --------------------------------------------------------------------------- #
# One task
# --------------------------------------------------------------------------- #

@dataclass
class BackgroundTask:
    conversation_id: str
    kind: str
    label: str
    command: str = ""
    output_path: str = ""
    user_id: str | None = None
    restricted: bool = False             # started in a turn of a user connected from the network
    notify_on_exit: bool = True
    hops: int = 0
    id: str = field(default_factory=new_id)
    started_at: str = field(default_factory=utc_now_iso)
    ended_at: str | None = None
    status: str = RUNNING
    exit_code: int | None = None
    summary: str = ""                    # set by the kind before it finishes (a sub-agent: its report in one line)
    cards: list = field(default_factory=list)   # its result cards (a container task's comparison), on the wake message
    noticed: bool = False
    on_noticed: Callable[[], None] | None = field(default=None, repr=False)   # the kind's own "seen" flag
    stop_with: Callable[[], Awaitable[bool]] | None = field(default=None, repr=False)
    events: Any = field(default=None, repr=False)        # its events not told yet (an OutputWatch), None for most kinds
    watcher: Any = field(default=None, repr=False)       # the asyncio task awaiting its end (registry._watch)

    @property
    def running(self) -> bool:
        return self.status == RUNNING

    def mark_noticed(self) -> None:
        """The model knows the task ended (a step note, a wake note, or the kind's own view of it)."""
        if not self.noticed:
            self.noticed = True
            if self.on_noticed is not None:
                self.on_noticed()

    def mark_stopped(self) -> None:
        """Stopped on purpose: never reported as finished (called before the process is killed)."""
        if self.running:
            self.status, self.ended_at = STOPPED, utc_now_iso()

    def public(self) -> dict[str, Any]:
        """The fields the interface and the clients read (GET /api/chat/{id}/background-tasks)."""
        return {"id": self.id, "kind": self.kind, "label": self.label, "command": self.command,
                "started_at": self.started_at, "ended_at": self.ended_at, "status": self.status,
                "exit_code": self.exit_code, "output_path": self.output_path, "notify_on_exit": self.notify_on_exit,
                "summary": self.summary}


# --------------------------------------------------------------------------- #
# The registry
# --------------------------------------------------------------------------- #

class BackgroundTaskRegistry:
    def __init__(self) -> None:
        self._tasks: dict[str, dict[str, BackgroundTask]] = {}     # chat -> task id -> task (insertion = start order)
        self._listeners: list[Callable[[BackgroundTask], None]] = []
        self._event_listeners: list[Callable[[BackgroundTask], None]] = []
        self._watchers: set[asyncio.Task] = set()
        self._turn_hops: dict[str, int] = {}

    def register(self, conversation_id: str, kind: str, label: str, *, command: str = "", output_path: Path | str = "",
                 user_id: str | None = None, restricted: bool = False, notify_on_exit: bool = True,
                 wait: Callable[[], Awaitable[int | None]] | None = None,
                 stop: Callable[[], Awaitable[bool]] | None = None, events: Any = None) -> BackgroundTask:
        task = BackgroundTask(conversation_id, kind, label, command=command, output_path=str(output_path or ""),
                              user_id=user_id, restricted=restricted, notify_on_exit=notify_on_exit,
                              hops=self._turn_hops.get(conversation_id, 0), stop_with=stop, events=events)
        self._tasks.setdefault(conversation_id, {})[task.id] = task
        self._drop_old(conversation_id)
        if wait is not None:
            self._watch(task, wait)
        return task

    def _watch(self, task: BackgroundTask, wait: Callable[[], Awaitable[int | None]]) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:                        # no event loop: the owner finishes the task itself
            return

        async def watcher() -> None:
            try:
                code = await wait()
            except asyncio.CancelledError:          # the engine stops: the task is left as it is
                raise
            except Exception as exc:
                logger.warning("Background task %s: its end could not be awaited: %s", task.label, exc)
                code = None
            self.finish(task, code)

        watching = loop.create_task(watcher(), name=f"background-task-{task.id}")
        task.watcher = watching
        self._watchers.add(watching)
        watching.add_done_callback(self._watchers.discard)

    def finish(self, task: BackgroundTask, exit_code: int | None) -> None:
        """The task ended (status exited / failed); a stopped task keeps its status and tells nobody."""
        task.exit_code = exit_code
        if not task.running:
            return
        task.status = EXITED if exit_code == 0 else FAILED
        task.ended_at = utc_now_iso()
        for listener in list(self._listeners):
            try:
                listener(task)
            except Exception as exc:                # a listener never breaks the others
                logger.warning("Background task listener failed: %s", exc)

    async def stop(self, conversation_id: str, task_id: str) -> bool:
        task = self.get(conversation_id, task_id)
        if task is None or not task.running or task.stop_with is None:
            return False
        task.mark_stopped()
        return bool(await task.stop_with())

    # --------------------------------------------------------------- lookup
    def tasks(self, conversation_id: str) -> list[BackgroundTask]:
        return list(self._tasks.get(conversation_id, {}).values())

    def get(self, conversation_id: str, task_id: str) -> BackgroundTask | None:
        return self._tasks.get(conversation_id, {}).get(task_id)

    def running(self) -> list[BackgroundTask]:
        """The running tasks of every chat (start order within a chat)."""
        return [task for tasks in list(self._tasks.values()) for task in list(tasks.values()) if task.running]

    def unnoticed(self, conversation_id: str) -> list[BackgroundTask]:
        """Tasks that ended by themselves, ask to be told and the model does not know about yet (start order)."""
        return [task for task in self.tasks(conversation_id)
                if task.status in (EXITED, FAILED) and task.notify_on_exit and not task.noticed]

    def with_events(self, conversation_id: str) -> list[BackgroundTask]:
        """Tasks with events (matched lines of a watch, its end) the model was not told yet (start order)."""
        return [task for task in self.tasks(conversation_id) if task.events is not None and task.events.has_events()]

    def take_unnoticed(self, conversation_id: str) -> list[BackgroundTask]:
        taken = self.unnoticed(conversation_id)
        for task in taken:
            task.mark_noticed()
        return taken

    @staticmethod
    def output_tail(task: BackgroundTask, lines: int = 12) -> str:
        """The last `lines` lines of the task's output file ("" when there is none)."""
        from engine.coding.analysis.output_digest import tail_view

        if not task.output_path:
            return ""
        try:
            with open(task.output_path, "rb") as handle:
                size = handle.seek(0, 2)
                handle.seek(max(0, size - TAIL_WINDOW))
                data = handle.read()
        except OSError:
            return ""
        return tail_view(data, lines) if data else ""

    # --------------------------------------------------------------- listeners, hops, cleanup
    def subscribe(self, listener: Callable[[BackgroundTask], None]) -> None:
        self._listeners.append(listener)

    def subscribe_events(self, listener: Callable[[BackgroundTask], None]) -> None:
        self._event_listeners.append(listener)

    def report_events(self, task: BackgroundTask) -> None:
        """The task has new events (its watch calls this): the listeners decide when the model is told."""
        for listener in list(self._event_listeners):
            try:
                listener(task)
            except Exception as exc:                # a listener never breaks the watch
                logger.warning("Background task event listener failed: %s", exc)

    def set_turn_hops(self, conversation_id: str, hops: int | None) -> None:
        if hops:
            self._turn_hops[conversation_id] = hops
        else:
            self._turn_hops.pop(conversation_id, None)

    def forget(self, conversation_id: str) -> None:
        for task in self._tasks.pop(conversation_id, {}).values():
            if task.running and task.events is not None:
                task.mark_stopped()
                task.events.stop()                  # a watch of a deleted chat ends at once
        self._turn_hops.pop(conversation_id, None)

    def _drop_old(self, conversation_id: str) -> None:
        tasks = self._tasks.get(conversation_id, {})
        finished = [task_id for task_id, task in tasks.items() if not task.running]
        for task_id in finished[:max(0, len(finished) - MAX_FINISHED_PER_CHAT)]:
            tasks.pop(task_id, None)
