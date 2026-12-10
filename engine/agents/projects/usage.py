"""
What one task of a project uses while it works, measured by the coordinator, never taken from a role's own word:

  Clock        a task's clock: working seconds are the wall time since it started MINUS the time it waited for the
               model (the project's generation gate, a background slot, a chat turn holding the model). The seconds
               budget counts only the working time; the waiting time is kept apart (Spent.waiting) and shown beside it
  TokenMeter   the send() of the attempt's agents registry (engine/agents/runs/agent_runs.py): the tokens of every
               sub-agent that ended, from the trace of each of its model calls (agent_board.LoopWatch)
  attempt()    one attempt's scope: the clock is the current one (waiting() and the Gate read it) and an agents
               registry with a TokenMeter is installed, so every model call of the task's sub-agents is counted, also
               when the attempt is stopped or runs out of time (a stopped sub-agent still ends in the registry)
  waiting()    an async block whose time is waiting, not work (nothing when no attempt is current)
"""

from __future__ import annotations

import contextlib
import time
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any, AsyncIterator, Callable, Iterator

if TYPE_CHECKING:
    from engine.agents.projects.model import Project

_CURRENT: ContextVar["Clock | None"] = ContextVar("project_task_clock", default=None)


class Clock:
    """Working and waiting seconds of one task (all its attempts), on a monotonic clock."""

    def __init__(self, now: Callable[[], float] = time.monotonic):
        self._now = now
        self.started = now()
        self._waited = 0.0
        self._depth = 0
        self._since = 0.0

    def waited(self) -> float:
        """Seconds spent waiting so far, the wait going on now included."""
        return self._waited + (self._now() - self._since if self._depth else 0.0)

    def working(self) -> float:
        return max(0.0, self._now() - self.started - self.waited())

    @contextlib.contextmanager
    def wait(self) -> Iterator[None]:
        if not self._depth:
            self._since = self._now()
        self._depth += 1
        try:
            yield
        finally:
            self._depth -= 1
            if not self._depth:
                self._waited += self._now() - self._since


def current() -> Clock | None:
    return _CURRENT.get()


@contextlib.contextmanager
def waiting() -> Iterator[None]:
    """The block's time is waiting for the model, not work (no attempt current: a plain block)."""
    clock = current()
    if clock is None:
        yield
        return
    with clock.wait():
        yield


@contextlib.asynccontextmanager
async def entered(manager: Any) -> AsyncIterator[Any]:
    """`async with manager`, the time spent entering it counted as waiting (a slot, a gate)."""
    async with contextlib.AsyncExitStack() as stack:
        with waiting():
            value = await stack.enter_async_context(manager)
        yield value


class TokenMeter:
    """The send() of the attempt's own agents registry: the tokens of every sub-agent that ended."""

    def __init__(self):
        self.tokens = 0

    def __call__(self, event: Any) -> None:
        for entry in (getattr(event, "data", None) or {}).get("done") or []:
            self.tokens += int(entry.get("tokens") or 0)


@contextlib.contextmanager
def attempt(project: "Project", clock: Clock) -> Iterator[TokenMeter]:
    """One attempt of a task: the clock current and a metered agents registry installed (the previous one back
    after it)."""
    from engine.agents.runs import agent_runs

    meter = TokenMeter()
    previous = agent_runs.current()
    token = _CURRENT.set(clock)
    agent_runs.install(agent_runs.AgentRegistry(meter, conversation_id=project.conversation_id,
                                                user_id=project.user_id, background=True))
    try:
        yield meter
    finally:
        agent_runs.install(previous)
        _CURRENT.reset(token)
