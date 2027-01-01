"""
engine/core/perf (I217 M0): the phase statistics, the event-loop stall monitor (a real blocking call is caught with
its stack), the chat turn's phases recorded through the real ChatRunner over two turns, and the owner-only
GET /api/system/performance read-out. Measuring only: the turn's events are the same with the timings off.
"""

from __future__ import annotations

import asyncio
import time

from engine.agents.chat.request import ChatTurnRequest
from engine.agents.chat.runner import ChatRunner
from engine.core.perf import PHASES, LoopLagMonitor, PhaseStats
from tests.support.reliability_chat import MODEL, drain, final_chunk, offline

TURN_PHASES = {"turn.prepare", "turn.select_tools", "turn.gather_context", "turn.plan_prompt", "turn.run_loop",
               "turn.finalize", "turn.cleanup", "turn.total"}


# --------------------------------------------------------------------------- #
# Phase statistics
# --------------------------------------------------------------------------- #

def test_phase_stats_summarise_the_last_samples():
    stats = PhaseStats(window=3)
    for ms in (10, 20, 30, 40):
        stats.add("a", ms / 1000)
    summary = stats.summary()["a"]
    assert summary == {"count": 4, "window": 3, "p50_ms": 30.0, "p90_ms": 40.0, "max_ms": 40.0}
    with stats.timed("b"):
        time.sleep(0.01)
    assert stats.summary()["b"]["max_ms"] >= 9
    stats.enabled = False
    with stats.timed("c"):
        pass
    assert "c" not in stats.summary()


def test_a_failing_block_is_timed_too():
    stats = PhaseStats()
    try:
        with stats.timed("boom"):
            raise ValueError("x")
    except ValueError:
        pass
    assert stats.summary()["boom"]["count"] == 1


# --------------------------------------------------------------------------- #
# Event-loop stall monitor
# --------------------------------------------------------------------------- #

def _blocking_sleep():
    time.sleep(0.25)                           # a synchronous call on the loop: what the monitor exists to catch


def test_a_blocking_call_on_the_loop_is_caught_with_its_stack(caplog):
    async def main():
        monitor = LoopLagMonitor(threshold_ms=80)
        monitor.start()
        await asyncio.sleep(0.1)
        _blocking_sleep()
        await asyncio.sleep(0.15)
        await monitor.stop()
        return monitor.stats()

    stats = asyncio.run(main())
    assert stats["stalls"] == 1 and stats["max_ms"] >= 150
    assert "_blocking_sleep" in stats["last"][0]["stack"]
    assert any("Event loop blocked" in record.message for record in caplog.records)


def test_a_quiet_loop_and_the_off_switch_record_nothing():
    async def main(threshold):
        monitor = LoopLagMonitor(threshold_ms=threshold)
        monitor.start()
        await asyncio.sleep(0.2)
        await monitor.stop()
        return monitor.stats()

    assert asyncio.run(main(150))["stalls"] == 0
    off = asyncio.run(main(0))
    assert off["stalls"] == 0 and off["threshold_ms"] == 0


def test_the_monitor_keeps_twenty_stalls_unless_a_bench_asks_for_more():
    assert LoopLagMonitor(threshold_ms=80)._stalls.maxlen == 20
    assert LoopLagMonitor(threshold_ms=80, keep=10_000)._stalls.maxlen == 10_000
    assert LoopLagMonitor(threshold_ms=80, keep=0)._stalls.maxlen == 1


# --------------------------------------------------------------------------- #
# The chat turn's phases (real ChatRunner, two turns)
# --------------------------------------------------------------------------- #

def _two_turns(services):
    offline(services, [[final_chunk("First answer.")], [final_chunk("Second answer.")]], [])
    runner = ChatRunner(services)
    chat = services.conversations.create_conversation(model=MODEL)

    async def main():
        events = []
        for text in ("hello", "and again"):
            events.append(await drain(runner.stream_turn(ChatTurnRequest(
                conversation_id=chat["id"], message=text, model=MODEL))))
        return events

    return asyncio.run(main()), services.conversations.list_messages(chat["id"])


def _types(events):
    """The events of each turn; "activity" says what is running, so how many depends on the machine's load."""
    return [[event.get("type") for event in turn if event.get("type") != "activity"] for turn in events]


def test_two_turns_record_every_phase_and_change_nothing(services):
    PHASES.reset()
    PHASES.enabled = True
    events, messages = _two_turns(services)
    summary = PHASES.summary()
    assert TURN_PHASES <= set(summary) and summary["turn.total"]["count"] == 2
    assert summary["turn.total"]["max_ms"] >= summary["turn.run_loop"]["max_ms"]
    assert [m["role"] for m in messages] == ["user", "assistant", "user", "assistant"]
    PHASES.reset()
    PHASES.enabled = False
    try:
        off_events, _ = _two_turns(services)
    finally:
        PHASES.enabled = True
    assert PHASES.summary() == {} and _types(off_events) == _types(events)


def test_the_performance_read_out_is_owner_only(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as owner:
        PHASES.reset()
        PHASES.add("turn.total", 0.05)
        body = owner.get("/api/system/performance").json()
    assert body["phases"]["turn.total"]["count"] == 1 and body["loop_lag"]["threshold_ms"] == 200
    with TestClient(create_app(), client=("192.168.1.50", 50000)) as network_user:
        assert network_user.get("/api/system/performance").status_code in (401, 403)


def test_a_blind_stall_names_the_busy_threads_not_the_idle_ones():
    """P1-9 (22d): the loop waiting in the selector shows nothing; the thread holding the CPU is what matters."""
    import sys
    import threading

    from engine.core.perf.loop_lag import blind, busy_threads

    stop, idle = threading.Event(), threading.Event()

    def spin():
        while not stop.is_set():
            sum(range(1000))

    workers = [threading.Thread(target=spin, name="cpu-hog"), threading.Thread(target=idle.wait, name="sleeper")]
    for worker in workers:
        worker.start()
    try:
        assert blind(None) and not blind(sys._getframe())
        names = {thread.ident: thread.name for thread in threading.enumerate()}
        shown = busy_threads(sys._current_frames(), {threading.get_ident()}, names)
        assert "--- thread cpu-hog" in shown and "sleeper" not in shown
    finally:
        stop.set()
        idle.set()
        for worker in workers:
            worker.join()


def test_timed_lock_is_reentrant_and_names_a_slow_holder():
    """P2-4: waits and holds of the database lock per caller; fast acquisitions only counted."""
    import threading
    import time as clock

    from engine.core.perf.lock_stats import LOCKS, TimedLock

    LOCKS.forget()
    lock = TimedLock("test-lock")
    with lock:
        with lock:                                         # reentrant, like the RLock it replaces
            pass

    def slow_holder():
        with lock:
            clock.sleep(0.06)

    worker = threading.Thread(target=slow_holder)
    worker.start()
    clock.sleep(0.01)
    with lock:                                             # waits for the holder
        pass
    worker.join()
    summary = LOCKS.summary()["test-lock"]
    callers = {item["caller"]: item for item in summary["callers"]}
    holder = next(item for name, item in callers.items() if name.endswith(":slow_holder"))
    assert holder["hold_ms_max"] >= 50 and summary["slow"] >= 1 and summary["wait_ms_max"] >= 30
    assert summary["calls"] == 3
    LOCKS.forget()



def test_a_stall_deep_in_a_library_names_carlegids_own_line_that_led_there():
    import sys

    from engine.core.perf.loop_lag import origin

    def library_call():                                                 # stands for an import / a library frame
        return sys._getframe()

    scope = {"library_call": library_call}
    exec(compile("def own():\n    return library_call()\n", "/home/x/CarlEgid/engine/agents/own.py", "exec"), scope)
    assert origin(scope["own"]()) == "engine/agents/own.py:2 in own"   # the library frame innermost: walked up
    exec(compile("def own2():\n    import sys\n    return sys._getframe()\n", "/home/x/CarlEgid/engine/agents/own.py",
                 "exec"), scope)
    assert origin(scope["own2"]()) == "engine/agents/own.py:3 in own2"
    assert origin(sys._getframe()) == ""                                # no engine code at all
