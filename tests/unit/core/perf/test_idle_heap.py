"""
PERF-14, engine/core/perf/loop_lag.py IdleHeap: the full garbage collection between chat turns. It runs only once
CarlEgid has been idle (never inside a turn: a turn that starts meanwhile cancels it), only when something reached the
oldest generation, its timer keeps none of the turn's context variables, and off it does nothing at all (today's
behaviour). The collector is a fake here.
"""

from __future__ import annotations

import asyncio
import contextvars
from types import SimpleNamespace

import pytest

from engine.agents.chat import runner as runner_module
from engine.agents.chat.request import ChatTurnRequest
from engine.agents.chat.runner import ChatRunner
from engine.core.perf import loop_lag
from engine.core.perf.loop_lag import IdleHeap
from tests.support.reliability_chat import MODEL, drain, final_chunk, offline

TURN_VAR: contextvars.ContextVar = contextvars.ContextVar("perf14_turn", default=None)


class FakeCollector:
    """gc as IdleHeap uses it: the collections are recorded; `promoted` middle collections since the last full one."""

    def __init__(self, keeper: IdleHeap | None = None, promoted: int = 3):
        self.keeper, self.promoted = keeper, promoted
        self.collects, self.seen_in_context, self.running_at_collect = 0, [], []

    def collect(self, *args):
        self.collects += 1
        self.promoted = 0
        self.seen_in_context.append(TURN_VAR.get())
        if self.keeper is not None:
            self.running_at_collect.append(self.keeper._running)
        return 0

    def get_count(self):
        return (5, 2, self.promoted)


@pytest.fixture
def fake_gc(monkeypatch):
    collector = FakeCollector()
    monkeypatch.setattr(loop_lag, "gc", collector)
    return collector


def keeper_on(collector: FakeCollector) -> IdleHeap:
    keeper = IdleHeap()
    keeper.configure(True, idle_s=0.01)
    collector.keeper = keeper
    return keeper


async def one_turn(keeper: IdleHeap, hold_s: float = 0.0) -> None:
    with keeper.turn():
        TURN_VAR.set("the turn's context")
        loop_lag.gc.promoted += 1                    # the turn's objects reached the oldest generation
        await asyncio.sleep(hold_s)


# --------------------------------------------------------------------------- #
# Off: exactly as before
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("configured", [False, True])
def test_off_it_never_collects_or_arms_a_timer(fake_gc, configured):
    keeper = IdleHeap()                              # never configured: the start-up froze nothing
    if configured:
        keeper.configure(False, idle_s=0.01)         # performance.gc_idle_collect false

    async def main():
        await one_turn(keeper)
        assert keeper._pending is None
        await asyncio.sleep(0.05)

    asyncio.run(main())
    keeper.step(keeper._epoch)
    assert fake_gc.collects == 0 and keeper._running == 0
    assert keeper.stats() == {"enabled": False, "idle_collections": 0, "idle_skipped": 0,
                              "idle_collection_max_ms": 0.0, "idle_collection_last_ms": 0.0}


def test_switching_it_off_cancels_a_waiting_step(fake_gc):
    keeper = keeper_on(fake_gc)

    async def main():
        await one_turn(keeper)
        assert keeper._pending is not None
        keeper.configure(False)
        await asyncio.sleep(0.05)

    asyncio.run(main())
    assert fake_gc.collects == 0


# --------------------------------------------------------------------------- #
# Never inside a turn
# --------------------------------------------------------------------------- #

def test_it_runs_once_idle_and_outside_the_turns_context(fake_gc):
    keeper = keeper_on(fake_gc)

    async def main():
        await one_turn(keeper)
        assert fake_gc.collects == 0                 # not at the turn's end: only after the idle delay
        await asyncio.sleep(0.05)

    asyncio.run(main())
    assert fake_gc.collects == 1 and fake_gc.running_at_collect == [0]
    assert fake_gc.seen_in_context == [None]         # an empty context: the timer kept none of the turn's variables


def test_a_turn_that_starts_while_it_waits_cancels_it(fake_gc):
    keeper = keeper_on(fake_gc)

    async def main():
        await one_turn(keeper)
        second = asyncio.create_task(one_turn(keeper, hold_s=0.05))   # starts before the idle delay is over
        await asyncio.sleep(0.03)
        assert fake_gc.collects == 0                 # the delay passed inside the second turn: nothing ran
        await second
        await asyncio.sleep(0.05)

    asyncio.run(main())
    assert fake_gc.collects == 1 and fake_gc.running_at_collect == [0]


def test_a_step_armed_before_a_turn_started_or_during_one_does_nothing(fake_gc):
    keeper = keeper_on(fake_gc)
    stale = keeper._epoch
    keeper._epoch += 1                               # a turn started since the step was armed
    keeper.step(stale)
    keeper._running = 1                              # a turn is running
    keeper.step(keeper._epoch)
    assert fake_gc.collects == 0


def test_with_parallel_turns_it_waits_for_the_last_one(fake_gc):
    keeper = keeper_on(fake_gc)

    async def main():
        await asyncio.gather(one_turn(keeper, hold_s=0.0), one_turn(keeper, hold_s=0.05))
        await asyncio.sleep(0.05)

    asyncio.run(main())
    assert fake_gc.collects == 1 and fake_gc.running_at_collect == [0]


def test_nothing_promoted_since_the_last_full_collection_nothing_to_walk(fake_gc):
    keeper = keeper_on(fake_gc)
    fake_gc.promoted = 0
    keeper.step(keeper._epoch)
    assert fake_gc.collects == 0 and keeper.skipped == 1
    fake_gc.promoted = 1
    keeper.step(keeper._epoch)
    assert fake_gc.collects == 1 and keeper.stats()["idle_collections"] == 1


# --------------------------------------------------------------------------- #
# Through the real ChatRunner
# --------------------------------------------------------------------------- #

def test_the_chat_runner_collects_after_its_turns_never_during_them(services, monkeypatch, fake_gc):
    keeper = keeper_on(fake_gc)
    monkeypatch.setattr(runner_module, "IDLE_HEAP", keeper)
    offline(services, [[final_chunk("First answer.")], [final_chunk("Second answer.")]], [])
    runner = ChatRunner(services)
    chat = services.conversations.create_conversation(model=MODEL)

    async def main():
        for text in ("hello", "and again"):
            await drain(runner.stream_turn(ChatTurnRequest(conversation_id=chat["id"], message=text, model=MODEL)))
        assert keeper._running == 0
        await asyncio.sleep(0.1)

    asyncio.run(main())
    assert fake_gc.collects >= 1 and set(fake_gc.running_at_collect) == {0}
    assert keeper._epoch == 2


@pytest.mark.parametrize("freeze, idle, expected", [(False, True, None), (True, False, False), (True, True, True)])
def test_the_start_up_switches_it_on_only_after_its_own_freeze(monkeypatch, freeze, idle, expected):
    """gc_freeze off: nothing frozen, the keeper is never configured (off); else it follows gc_idle_collect."""
    from engine.app import warm_up
    from engine.core import perf

    frozen, keeper, calls = [], IdleHeap(), []
    monkeypatch.setattr(perf, "freeze_heap", lambda: frozen.append(True))
    monkeypatch.setattr(perf, "IDLE_HEAP", keeper)
    real_configure = keeper.configure
    monkeypatch.setattr(keeper, "configure", lambda *args: (calls.append((bool(frozen), *args)), real_configure(*args)))
    asyncio.run(warm_up.freeze_after_start(SimpleNamespace(gc_freeze=freeze, gc_idle_collect=idle)))
    if expected is None:
        assert (frozen, calls, keeper.enabled) == ([], [], False)
    else:
        assert calls == [(True, idle)] and keeper.enabled is expected
