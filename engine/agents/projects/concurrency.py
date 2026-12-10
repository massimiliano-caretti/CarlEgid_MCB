"""
How many of a project's tasks work at once (PC-7.4), from the hardware, with the rule of `carlegid batch`:

  width       the batch capacity (engine/coding/batch/capacity.py measure): the model's server slots plus one (the
              model stays busy while another task runs its tests), the free RAM (MemAvailable minus the reserve,
              divided by one session's allowance), the engine's free turn slots. It is measured again before a task
              starts beside running ones, so a task that took RAM leaves less room for the next.
  generation  ONE model generation at a time by default (agent.project_gpu_generations, 1 when absent): a task's
              model work holds the gate; its tests, file I/O and CPU work run outside it, beside another task's
              generation. On one GPU, two generations at once only make both slower (docs/SCALE_OUT.md). The time a task
              waits for the gate is its waiting time, not its work (usage.py): its seconds budget counts only the work.

The gate is per project run; the model work also takes a background slot (agent.background_agents_max) and waits
while a chat turn holds its model (delegation/background.py), as every background sub-agent does.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from typing import TYPE_CHECKING, Any, AsyncIterator, Awaitable, Callable

from engine.agents.projects import usage

if TYPE_CHECKING:
    from engine.core.service_views import ModelAccess

ROOM_EVERY_S = 5.0                       # the capacity is measured at most this often


class Gate:
    """The generation gate of one project run: at most `generations` model generations at once."""

    def __init__(self, generations: int = 1):
        self.generations = max(1, int(generations or 1))
        self._semaphore = asyncio.Semaphore(self.generations)
        self.busy = 0                    # generations holding the gate now
        self.most = 0                    # the most ever held at once (tests, the board)

    @contextlib.asynccontextmanager
    async def generation(self) -> AsyncIterator[None]:
        """Held while a model generates; the time spent waiting for it is the task's waiting time (usage.py), never
        its working time."""
        async with usage.entered(self._semaphore):
            self.busy += 1
            self.most = max(self.most, self.busy)
            try:
                yield
            finally:
                self.busy -= 1


def generations(settings: Any) -> int:
    return max(1, int(getattr(getattr(settings, "agent", None), "project_gpu_generations", 1) or 1))


def batch_room(services: "ModelAccess", runner: Any, model: str) -> Callable[[], Awaitable[int]]:
    """room() of the coordinator: the batch capacity's `jobs`, measured again at most every ROOM_EVERY_S."""
    from engine.coding.batch import capacity

    last: dict[str, float] = {"at": 0.0, "jobs": 1}

    async def room() -> int:
        if time.monotonic() - last["at"] >= ROOM_EVERY_S:
            try:
                measured = await capacity.measure(services, runner, model)
                last["jobs"] = max(1, int(measured.get("jobs") or 1))
            except Exception:            # a figure that cannot be read: one task at a time, never more
                last["jobs"] = 1
            last["at"] = time.monotonic()
        return int(last["jobs"])

    return room
