"""
The engine's tracker of fire-and-forget tasks (AR-18).

A task started and not awaited by its caller (a push notification being sent, the saved-voice worker's idle stop)
needs a strong reference until it ends (the event loop keeps only weak ones) and must not outlive the engine: they are
all tracked HERE, by the one module-level `background` tracker, and the engine's shutdown cancels and awaits them with
a deadline (engine/app/main.py shutdown_services). A failed task's exception is retrieved and logged at debug level,
never left as an "exception was never retrieved" error.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Coroutine

logger = logging.getLogger(__name__)


class TaskTracker:
    def __init__(self) -> None:
        self._tasks: set[asyncio.Task] = set()

    def track(self, task: asyncio.Task) -> asyncio.Task:
        """Keeps the task until it ends (a strong reference); returns it."""
        self._tasks.add(task)
        task.add_done_callback(self._finished)
        return task

    def spawn(self, coroutine: Coroutine[Any, Any, Any], name: str | None = None) -> asyncio.Task:
        """The coroutine started as a tracked task of the running loop."""
        return self.track(asyncio.get_running_loop().create_task(coroutine, name=name))

    def _finished(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logger.debug("Background task %s failed: %r", task.get_name(), task.exception())

    def pending(self) -> list[asyncio.Task]:
        """The tracked tasks of the running loop not finished yet (tasks of a loop that is gone are forgotten)."""
        loop = asyncio.get_running_loop()
        for task in [task for task in self._tasks if task.get_loop() is not loop or task.done()]:
            self._tasks.discard(task)
        return list(self._tasks)

    async def cancel_all(self, timeout: float) -> int:
        """Cancels every pending task and waits for them up to `timeout` seconds; returns how many are still alive."""
        tasks = self.pending()
        for task in tasks:
            task.cancel()
        if not tasks:
            return 0
        _, alive = await asyncio.wait(tasks, timeout=timeout)
        if alive:
            logger.warning("Shutdown: %d background task(s) did not stop within %.0f s", len(alive), timeout)
        return len(alive)


background = TaskTracker()          # the engine's one tracker


async def run_to_end(coroutine: Coroutine[Any, Any, Any]) -> Any:
    """
    Awaits the coroutine to its end even when the caller is cancelled meanwhile (I218 P1-1: a Stop arriving during a
    turn's cleanup cut it at its first await and the turn slot was never released). The coroutine runs as its own task
    the cancellations cannot reach; the caller keeps waiting for it (nothing outlives the caller), and the cancel
    requests that arrived are withdrawn from the caller (Task.uncancel), since the work they wanted to stop is over.
    """
    task = asyncio.ensure_future(coroutine)
    absorbed = 0
    try:
        while True:
            try:
                return await asyncio.shield(task)
            except asyncio.CancelledError:
                if task.done():                       # the coroutine itself was cancelled: that is its outcome
                    raise
                absorbed += 1
    finally:
        current = asyncio.current_task()
        for _ in range(absorbed if current is not None else 0):
            current.uncancel()
