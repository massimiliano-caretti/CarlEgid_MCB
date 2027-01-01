"""engine/core/background_tasks.run_to_end (I218 P1-1): the work ends whatever cancels the caller meanwhile."""

from __future__ import annotations

import asyncio

import pytest

from engine.core.background_tasks import run_to_end


def test_the_callers_cancellations_never_cut_the_work_and_are_withdrawn():
    steps: list[str] = []

    async def work():
        for name in ("a", "b", "c"):
            await asyncio.sleep(0.01)
            steps.append(name)
        return "ok"

    async def caller():
        result = await run_to_end(work())
        await asyncio.sleep(0)                           # the withdrawn cancels do not fire at the next await
        return result, asyncio.current_task().cancelling()

    async def scenario():
        task = asyncio.create_task(caller())
        await asyncio.sleep(0.005)
        task.cancel()
        await asyncio.sleep(0.01)
        task.cancel()                                    # a second Stop
        return await task

    assert asyncio.run(scenario()) == ("ok", 0)
    assert steps == ["a", "b", "c"]


def test_the_works_own_outcome_reaches_the_caller():
    async def fails():
        raise ValueError("boom")

    async def cancelled_inside():
        raise asyncio.CancelledError

    with pytest.raises(ValueError):
        asyncio.run(run_to_end(fails()))
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(run_to_end(cancelled_inside()))
