"""
A side call in flight gives way when a chat turn comes in (residency.side_calls_yield).

Found live (2026-10-31, lfm2.5:24b with 38% of it on an 8 GB GPU): the memory extractor waited for the chat to be quiet
as it should, started at 05:42:52 and was still reading at 05:45:29 when the next message came. Ollama serves one
request at a time, so the turn queued behind it until 05:48:55, then behind the chat-topics call that had started at
05:43:30: first token after 464 s, 74 of them its own reading. The checks before a side call cannot see a message that
comes later: only stopping the call can.

SideCalls runs a job (a whole auxiliary job, or one request of it) as a task of its own, known by model. At the start of
a turn on that model (ResidencyPolicy.chat_turn_on) the tasks are cancelled: closing the stream makes Ollama drop the
request. The job's caller gets SideCallYielded and tries again when the chat is quiet (run_aux), or leaves the work for
later (the summary keeps the chunks it finished; the chat topics stay stale until the next round). A job on another
model gives way only when the turn's model does not fit beside it (make_way: the load would wait for it).
With a second Ollama slot nothing queues, so nothing is cancelled. Off = side calls run to their end, as before.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable

logger = logging.getLogger(__name__)


class SideCallYielded(Exception):
    """The job was stopped for a chat turn: nothing it was still doing happened; it may run again."""


class SideCalls:
    def __init__(self, enabled: bool = True):
        self.enabled = enabled
        self._running: dict[asyncio.Task, str] = {}
        self._yielding: set[asyncio.Task] = set()
        self.yielded = 0                     # how many calls gave way (diagnostics, tests)

    async def run(self, model: str | None, job: Callable[[], Awaitable[Any]]) -> Any:
        """The job's result; SideCallYielded when a chat turn stopped it. Cancelling the caller cancels the job."""
        if not self.enabled or not model:
            return await job()
        task = asyncio.ensure_future(job())
        self._running[task] = model
        try:
            return await task
        except asyncio.CancelledError:
            if task in self._yielding:
                raise SideCallYielded(model) from None
            raise
        finally:
            self._running.pop(task, None)
            self._yielding.discard(task)

    def models(self) -> set[str]:
        return set(self._running.values())

    def give_way(self, model: str | None = None) -> int:
        """Stops the side calls on the model (None = on every model). How many were stopped."""
        stopped = [task for task, name in self._running.items()
                   if (model is None or name == model) and task not in self._yielding and not task.done()]
        for task in stopped:
            self._yielding.add(task)
            task.cancel()
        if stopped:
            self.yielded += len(stopped)
            logger.info("Side calls: %d stopped for a chat turn on %s", len(stopped), model or "another model")
        return len(stopped)


async def make_way(residency: Any, model_name: str) -> int:
    """Before a turn loads its model: side calls on OTHER models stop when it does not fit beside them."""
    calls = getattr(residency, "side_calls", None)
    if calls is None or not calls.models() - {model_name}:
        return 0
    try:
        if await residency.fits_alongside(model_name):
            return 0
    except Exception as exc:                 # unknown: the turn comes first, the side call runs again later
        logger.debug("Side calls: room for %s not known: %s", model_name, exc)
    return sum(calls.give_way(name) for name in calls.models() - {model_name})
