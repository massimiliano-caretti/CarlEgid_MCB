"""
I218 P1-4 the turn journal while a long answer streams: the pieces are kept as a list (no copy of the whole text per
token) and the partial text is written at most every FLUSH_INTERVAL_S (never every few hundred characters of a fast
model); what a crash would find is the text up to the last write, whole and in order.
"""

from __future__ import annotations

from engine.agents.runs.turn_journal import FLUSH_INTERVAL_S, TurnJournal
from engine.core.stream_events import StreamEvent


def _journal(services, clock):
    with services.database.transaction() as conn:
        conn.execute("INSERT INTO conversations (id, title, created_at, updated_at) VALUES ('c', 't', 'x', 'x')")
    journal = TurnJournal(services.database, clock=lambda: clock[0])
    journal.begin("c", None, {}, request_text="hi", request_seq=1)
    journal.observe("c", StreamEvent("message_start", {"message_id": "m", "model": "x"}))
    return journal


def _partial(services) -> tuple[str | None, str | None]:
    row = services.database.query("SELECT partial_text, partial_thinking FROM turn_journal WHERE id = 'c'")[0]
    return row["partial_text"], row["partial_thinking"]


def test_a_fast_stream_is_written_by_time_whole_and_in_order(services):
    clock = [0.0]
    journal = _journal(services, clock)
    writes = []
    flush = journal._flush
    journal._flush = lambda cid, live: (writes.append(clock[0]), flush(cid, live))
    for index in range(2000):                                   # 400 pieces a second: ~1600 chars / s
        clock[0] += 0.0025
        journal.observe("c", StreamEvent("thinking" if index < 100 else "token", {"text": f"{index} "}))
    assert len(writes) == int(5.0 / FLUSH_INTERVAL_S)           # 5 s of streaming: one write per interval
    text, thinking = _partial(services)
    assert thinking == "".join(f"{i} " for i in range(100))
    assert text and "".join(f"{i} " for i in range(100, 2000)).startswith(text)   # up to the last write, in order
    journal.observe("c", StreamEvent("message_end", {}))
    assert _partial(services) == (None, None)                   # saved in the chat: nothing partial
