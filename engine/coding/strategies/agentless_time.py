"""
The safe mode (agentless.py) in a turn with a time budget from its caller (engine/agents/strategy/turn_deadline.py).

The pipeline runs before the first step, so it may start no new sample past TURN_SHARE of the time left: the agent
loop needs the rest. An answer or a test run stopped by the budget raises OutOfTime: it is never "fails now" for the
reproduction, never the baseline the patches are compared with, never a verdict on a patch. No budget = no limit, as
before (agent.agentless_max_s alone).
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

MIN_RUN_S, MIN_ANSWER_S = 40.0, 10.0      # less than this is not started
TURN_SHARE = 0.5


class OutOfTime(RuntimeError):
    """The caller's time budget of the turn stopped a test run or an answer: nothing is known about the code."""


def allowance(loop, own_s: float) -> float:
    """Seconds the pipeline may go on starting samples: own_s, less under a time budget; 0 = not worth starting."""
    from engine.agents.strategy import turn_deadline

    fitting = turn_deadline.limit(loop, float("inf")).seconds * TURN_SHARE
    return own_s if own_s <= fitting else fitting if fitting >= MIN_RUN_S else 0.0


@asynccontextmanager
async def answer_time(loop):
    """The time one answer of the model may take."""
    from engine.agents.strategy import turn_deadline

    limit = turn_deadline.limit(loop, float("inf"), least=MIN_ANSWER_S)
    if limit.too_short:
        raise OutOfTime(turn_deadline.NOT_STARTED)
    scope = asyncio.timeout(limit.seconds if limit.clamped else None)
    try:
        async with scope:
            yield
    except TimeoutError as exc:
        if scope.expired():
            raise OutOfTime(turn_deadline.NOT_FINISHED) from exc
        raise


def check(results: dict[str, dict | None]) -> None:
    """A test run of an isolated copy that the turn's time stopped proves nothing (scoring.run_worktree_tests)."""
    if any(result and result.get("proves_nothing") for result in results.values()):
        raise OutOfTime("tests not finished: time limit of the turn")
