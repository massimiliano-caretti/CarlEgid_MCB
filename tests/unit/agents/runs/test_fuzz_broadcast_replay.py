"""
Fuzz of the turn broadcast's reconnection replay (engine/agents/runs/turn_broadcast.py, T14 / AR-25).

A seeded random turn (text and thinking fragments, tool calls and results, statuses, attachments, permission requests
decided or not) is emitted while listeners connect, read a random number of events, fall behind (a small
MAX_QUEUED_EVENTS: the resync marker), disconnect and reconnect with a replay at random points; one more listener
connects after the end. Properties, for every connection, from its last "resume" on (from the start for a listener
that was there from the beginning):
  - what it received is the turn in order: the same tool events, attachments and text (merged runs compared), no
    event lost, none duplicated; a connection that left early received a prefix of it;
  - every permission still undecided at the end reached it exactly once, a decided one never in a replay;
  - with a tiny stored budget (compaction, "replay_gap") a replay still never duplicates nor reorders an event.
Seed: CARLEGID_FUZZ_SEED (tests/support/fuzz_seed.py); the failure message names it.
"""

from __future__ import annotations

import asyncio

import pytest

from engine.agents.runs import turn_broadcast
from engine.agents.runs.turn_broadcast import TurnBroadcast
from engine.core import stream_events as ev
from tests.support.fuzz_seed import cases, fuzz_rng, seed_note

NAME = "broadcast_replay"
MARKERS = {"resume", "resync", "replay_gap", "status", "activity", "agents", "permission_request",
           "permission_resolved"}


def _turn(rng, length: int) -> list:
    events, open_requests = [], []
    for index in range(length):
        roll = rng.random()
        if roll < 0.35:
            events.append(ev.token(rng.choice(["", "a", "bc ", "déf", "x" * rng.randint(1, 1500)])))
        elif roll < 0.45:
            events.append(ev.thinking(rng.choice(["t", "hmm ", "y" * rng.randint(1, 50)])))
        elif roll < 0.6:
            events.append(ev.tool_call(f"call{index}", "read_file", {"path": f"f{index}"}))
        elif roll < 0.72:
            events.append(ev.tool_result(f"res{index}", "read_file", "out" * rng.randint(0, 40), rng.random() < 0.8))
        elif roll < 0.8:
            events.append(ev.status(f"status {index}"))
        elif roll < 0.85:
            events.append(ev.attachment({"id": f"file{index}", "name": f"f{index}.png"}))
        elif roll < 0.93:
            open_requests.append(f"req{index}")
            events.append(ev.permission_request(f"req{index}", "run_shell", {"command": "ls"}, "list"))
        elif open_requests:
            events.append(ev.permission_resolved(open_requests.pop(rng.randrange(len(open_requests))), "allow"))
    return events


def _canonical(events: list) -> list[tuple[str, str]]:
    """The content of a stream: text runs merged, tool events / attachments by identity, markers left out."""
    found: list[tuple[str, str]] = []
    for event in events:
        if event is None or event.type in MARKERS:
            continue
        if event.type in ("token", "thinking"):
            text = event.data.get("text") or ""
            if not text:
                continue
            if found and found[-1][0] == event.type:
                found[-1] = (event.type, found[-1][1] + text)
            else:
                found.append((event.type, text))
            continue
        key = event.data.get("call_id") or event.data.get("id") or repr(sorted(event.data.items()))
        found.append((event.type, str(key)))
    return found


def _after_last_resume(received: list) -> tuple[list, bool]:
    resumes = [index for index, event in enumerate(received) if event is not None and event.type == "resume"]
    return (received[resumes[-1] + 1:], True) if resumes else (received, False)


def _is_prefix(got: list, full: list) -> bool:
    if len(got) > len(full):
        return False
    for index, item in enumerate(got):
        last = index == len(got) - 1
        if item != full[index] and not (last and item[0] == full[index][0] and full[index][1].startswith(item[1])):
            return False
    return True


class _Connection:
    def __init__(self, broadcast: TurnBroadcast, replay: bool):
        self.queue = broadcast.subscribe(replay=replay)
        self.received: list = []
        self.closed = False

    def read(self, count: int) -> None:
        for _ in range(count):
            if self.queue.qsize() == 0:
                return
            event = self.queue.get_nowait()
            self.received.append(event)
            if event is None:
                self.closed = True
                return


async def _scenario(rng, compact: bool) -> tuple[list, list, list]:
    broadcast = TurnBroadcast("c1", None, coalesce_seconds=rng.choice((0.0, 0.0, turn_broadcast.COALESCE_SECONDS)))
    events = _turn(rng, rng.randint(20, 260))
    live = [_Connection(broadcast, replay=False)] if rng.random() < 0.7 else []
    finished: list[_Connection] = []
    left: list[_Connection] = []
    for event in events:
        await broadcast.emit(event)
        roll = rng.random()
        if roll < 0.06:
            live.append(_Connection(broadcast, replay=True))
        elif roll < 0.1 and live:
            gone = live.pop(rng.randrange(len(live)))
            broadcast.unsubscribe(gone.queue)
            left.append(gone)
        for connection in live:
            if rng.random() < 0.5:
                connection.read(rng.randint(0, 12))
        if rng.random() < 0.05:
            await asyncio.sleep(0)
    broadcast.finish()
    late = _Connection(broadcast, replay=True)
    for connection in [*live, late]:
        connection.read(10 ** 6)
        finished.append(connection)
    undecided = [e.data["request_id"] for e in broadcast.replay_events() if e.type == "permission_request"]
    return events, [(c, "end") for c in finished] + [(c, "left") for c in left], undecided


@pytest.mark.parametrize("compact", [False, True], ids=["full_replay", "compacted"])
def test_reconnections_never_lose_nor_duplicate_events(compact, monkeypatch):
    rng = fuzz_rng(f"{NAME}_{compact}")
    monkeypatch.setattr(turn_broadcast, "MAX_QUEUED_EVENTS", 8)
    if compact:
        monkeypatch.setattr(turn_broadcast, "STORED_BUDGET_BYTES", 6000)
        monkeypatch.setattr(turn_broadcast, "STORED_HEAD_BYTES", 1500)
    checked, seen = 0, {"resync": 0, "replay_gap": 0, "resume": 0}
    for index in cases(120):
        events, connections, undecided = asyncio.run(_scenario(rng, compact))
        full = _canonical(events)
        note = f"{seed_note(f'{NAME}_{compact}')} case {index} ({len(events)} events)"
        for connection, kind in connections:
            for event in connection.received:
                if event is not None and event.type in seen:
                    seen[event.type] += 1
            tail, resumed = _after_last_resume(connection.received)
            got = _canonical(tail)
            gap = any(event is not None and event.type == "replay_gap" for event in tail)
            if kind == "end":
                assert connection.closed, f"a connection never got the end of the turn {note}"
                if gap:
                    keys = [key for key in got if key[0] not in ("token", "thinking")]
                    order = [key for key in full if key in keys]
                    assert keys == order and len(set(keys)) == len(keys), f"compacted replay reordered {note}"
                else:
                    assert got == full, f"lost / duplicated / reordered events (resumed {resumed}) {note}"
                requests = [e.data["request_id"] for e in tail if e is not None and e.type == "permission_request"]
                for request_id in undecided:
                    assert requests.count(request_id) == 1, f"undecided {request_id} not exactly once {note}"
                if resumed:
                    replayed = [e for e in tail if e is not None and e.type == "permission_resolved"]
                    assert all(e.data["request_id"] not in undecided for e in replayed), note
            elif not gap:
                assert _is_prefix(got, full), f"a connection that left got something else than a prefix {note}"
            checked += 1
    assert checked and seen["resync"] and seen["resume"] and (seen["replay_gap"] or not compact), \
        f"{seen} {seed_note(NAME)}"
