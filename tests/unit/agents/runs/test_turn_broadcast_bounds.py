"""
AR-19: the turn broadcast stays bounded.
  - a listener that never reads costs nothing after MAX_QUEUED_EVENTS: one "resync" marker, emit is not slowed;
  - reading the marker refills the queue with the replay (final text, every undecided permission), live follows;
  - the stored copy of the turn is compacted on write (last status, decided permissions) and kept under a byte
    budget (head and tail kept, one "replay_gap" event where events were dropped).
"""

from __future__ import annotations

import asyncio
import json
import time
import tracemalloc

from engine.agents.runs import turn_broadcast
from engine.agents.runs.turn_broadcast import MAX_QUEUED_EVENTS, STORED_BUDGET_BYTES, TurnBroadcast
from engine.core import stream_events as ev

TOOL_EVENTS = 50_000          # the probe of the review
LONG_TURN = 16_000            # x ~1 KB: four times the byte budget (traced, so kept shorter)


def drain(queue) -> list:
    return [queue.get_nowait() for _ in range(queue.qsize())]


def tool_events(count: int, size: int = 200):
    for index in range(count):
        yield ev.tool_result(f"t{index}", "read_file", f"line {index}: " + "x" * size, True)


def test_a_listener_that_never_reads_holds_one_marker_and_does_not_slow_emit():
    async def run(with_listener: bool) -> tuple[float, object]:
        broadcast = TurnBroadcast("c1", None, coalesce_seconds=0)
        queue = broadcast.subscribe() if with_listener else None
        events = list(tool_events(TOOL_EVENTS))
        started = time.perf_counter()
        for event in events:
            await broadcast.emit(event)
        return time.perf_counter() - started, queue

    alone, _ = asyncio.run(run(False))
    slowed, queue = asyncio.run(run(True))
    assert queue.qsize() == 1 and queue.marker is not None and queue.marker.type == "resync"
    assert queue.marker.data["dropped"] == MAX_QUEUED_EVENTS
    assert slowed < alone * 2 + 0.5, (alone, slowed)        # a never-reading listener is not served any more


def test_the_stored_turn_stays_under_its_byte_budget_on_a_long_turn():
    async def scenario():
        broadcast = TurnBroadcast("c1", None, coalesce_seconds=0)
        broadcast.subscribe()                                # one listener that never reads
        tracemalloc.start()
        before = tracemalloc.get_traced_memory()[0]
        for event in tool_events(LONG_TURN, 1000):
            await broadcast.emit(event)
        await broadcast.emit(ev.token("final answer"))
        held = tracemalloc.get_traced_memory()[0] - before
        tracemalloc.stop()
        return broadcast, held

    broadcast, held = asyncio.run(scenario())
    assert broadcast.stored_bytes <= STORED_BUDGET_BYTES
    assert held < 3 * STORED_BUDGET_BYTES, held             # ~15 MB before AR-19 (the probe of the review)
    stored = broadcast.events
    assert stored[0].data["call_id"] == "t0"                # the head of the turn is kept
    gaps = [e for e in stored if e.type == "replay_gap"]
    assert len(gaps) == 1 and gaps[0].data["omitted"] > 0   # one marker, wherever the compactions dropped events
    assert stored[-1].type == "token" and stored[-1].data["text"] == "final answer"
    assert stored[-2].data["call_id"] == f"t{LONG_TURN - 1}"   # ...and its tail


def test_a_lagging_listener_reloads_the_turn_with_the_final_text_and_every_open_permission():
    async def scenario():
        broadcast = TurnBroadcast("c1", None, coalesce_seconds=0)
        broadcast.start_seq = 4
        queue = broadcast.subscribe()
        await broadcast.emit(ev.permission_request("open", "run_shell", {}, "early, still waiting"))
        await broadcast.emit(ev.permission_request("done", "run_shell", {}, "decided"))
        await broadcast.emit(ev.permission_resolved("done", "allow_once"))
        for event in tool_events(MAX_QUEUED_EVENTS + 10):
            await broadcast.emit(event)
        await broadcast.emit(ev.token("The "))
        await broadcast.emit(ev.token("end"))
        first = await queue.get()                            # the async read path refills the queue too
        replay = drain(queue)
        await broadcast.emit(ev.token("!"))
        live = queue.get_nowait()
        broadcast.finish()
        return first, replay, live, queue.get_nowait()

    first, replay, live, closing = asyncio.run(scenario())
    assert first.type == "resync"
    assert replay[0].type == "resume" and replay[0].data["after_seq"] == 4
    requests = [e.data["request_id"] for e in replay if e.type == "permission_request"]
    assert requests == ["open"]                              # the decided one is not shown again
    assert replay[-1].type == "token" and replay[-1].data["text"] == "The end"
    assert live.data["text"] == "!" and closing is None


def test_a_lagging_listener_of_a_finished_turn_gets_the_replay_then_the_end():
    async def scenario():
        broadcast = TurnBroadcast("c1", None, coalesce_seconds=0)
        queue = broadcast.subscribe()
        for event in tool_events(MAX_QUEUED_EVENTS + 1):
            await broadcast.emit(event)
        await broadcast.emit(ev.token("answer"))
        broadcast.finish()
        return drain(queue) + drain(queue)                   # the marker, then what reading it put in

    received = asyncio.run(scenario())
    assert [e.type for e in received[:2]] == ["resync", "resume"]
    assert received[-1] is None and received[-2].data["text"] == "answer"
    assert received.count(None) == 1


def test_a_large_replay_alone_never_counts_as_falling_behind(monkeypatch):
    monkeypatch.setattr(turn_broadcast, "MAX_QUEUED_EVENTS", 5)

    async def scenario():
        broadcast = TurnBroadcast("c1", None, coalesce_seconds=0)
        for event in tool_events(20):
            await broadcast.emit(event)
        queue = broadcast.subscribe(replay=True)             # 21 events already in the queue
        for event in tool_events(5):
            await broadcast.emit(event)
        return queue

    queue = asyncio.run(scenario())
    assert queue.marker is None and queue.qsize() == 26


def test_the_stored_copy_is_compacted_on_write():
    async def scenario():
        broadcast = TurnBroadcast("c1", None, coalesce_seconds=0)
        await broadcast.emit(ev.status("one"))
        await broadcast.emit(ev.permission_request("r1", "run_shell", {}, "x"))
        await broadcast.emit(ev.status("two"))
        await broadcast.emit(ev.permission_resolved("r1", "deny"))
        await broadcast.emit(ev.token("ok"))
        return broadcast

    broadcast = asyncio.run(scenario())
    assert [(e.type, e.data.get("text")) for e in broadcast.events] == [("status", "two"), ("token", "ok")]
    status = broadcast.events[0]
    assert broadcast.stored_bytes == len("status") + len(json.dumps(status.data, ensure_ascii=False)) + len("ok")
