"""
CarlEgid's answers in VS Code to his companion window (engine/integrations/companion_feed.py, the owner 2026-11-21):
  - only the kinds the page knows pass, text only on "text" and bounded, a batch bounded;
  - with no window open a batch goes nowhere and publish() says 0 (the editor stops relaying the turn);
  - an open window gets every batch in order, a keep-alive while nothing happens, and stops listening when its
    stream closes; a page that stopped reading loses its oldest batches, never blocks the turn;
  - a window whose stream never read is forgotten; at most MAX_LISTENERS windows.
"""

from __future__ import annotations

import asyncio

import pytest

from engine.integrations import companion_feed
from engine.integrations.companion_feed import CompanionFeed, clean


def test_clean_keeps_only_what_the_page_understands():
    events = [{"kind": "start", "text": "dropped"}, {"kind": "text", "text": "Hello"}, {"kind": "text", "text": ""},
              {"kind": "shout"}, "not an event", {"kind": "flush"}, {"kind": "withdraw"}, {"kind": "end"}]
    assert clean(events) == [{"kind": "start"}, {"kind": "text", "text": "Hello"}, {"kind": "flush"},
                             {"kind": "withdraw"}, {"kind": "end"}]
    assert len(clean([{"kind": "text", "text": "x" * 50000}])[0]["text"]) == companion_feed.MAX_TEXT
    assert len(clean([{"kind": "end"}] * 1000)) == companion_feed.MAX_EVENTS
    assert clean(None) == []


def test_nobody_listening_keeps_nothing():
    feed = CompanionFeed()
    assert feed.publish([{"kind": "start"}]) == 0
    assert feed.listeners == 0


def test_a_window_gets_the_batches_in_order_and_stops_with_its_stream():
    async def scenario():
        feed = CompanionFeed()
        queue = feed.subscribe()
        assert feed.publish([{"kind": "start"}]) == 1
        assert feed.publish([{"kind": "text", "text": "One."}, {"kind": "end"}]) == 1
        stream = feed.batches(queue, idle_s=0.05)
        first, second, idle = await stream.__anext__(), await stream.__anext__(), await stream.__anext__()
        await stream.aclose()
        return feed, first, second, idle

    feed, first, second, idle = asyncio.run(scenario())
    assert first == [{"kind": "start"}]
    assert second == [{"kind": "text", "text": "One."}, {"kind": "end"}]
    assert idle is None                                             # a keep-alive
    assert feed.listeners == 0


def test_a_page_that_stopped_reading_loses_its_oldest_batches(monkeypatch):
    monkeypatch.setattr(companion_feed, "QUEUE_BATCHES", 3)

    async def scenario():
        feed = CompanionFeed()
        queue = feed.subscribe()
        for index in range(5):
            feed.publish([{"kind": "text", "text": str(index)}])
        return [queue.get_nowait()[0]["text"] for _ in range(queue.qsize())]

    assert asyncio.run(scenario()) == ["2", "3", "4"]


def test_a_stream_that_never_read_is_forgotten_and_windows_are_bounded(monkeypatch):
    async def scenario():
        feed = CompanionFeed()
        stale = feed.subscribe()
        feed.publish([{"kind": "start"}])
        feed._queues[stale] -= companion_feed.STALE_S + 1           # it never read for longer than STALE_S
        assert feed.listeners == 0
        for _ in range(companion_feed.MAX_LISTENERS):
            feed.subscribe()
        with pytest.raises(OverflowError):
            feed.subscribe()

    asyncio.run(scenario())


def test_a_spoken_request_goes_to_the_editor_that_listened_last_only():
    from engine.integrations.companion_asks import MAX_TEXT, CompanionAsks

    async def scenario():
        asks = CompanionAsks()
        assert asks.ask("hello") is False                          # no editor: the page says so
        first, last = asks.subscribe(), asks.subscribe()
        assert asks.ask("  run the tests  ") is True
        assert asks.ask("") is False
        asks.ask("x" * (MAX_TEXT + 50))
        got = [last.get_nowait(), len(last.get_nowait())]
        asks.unsubscribe(last)
        asks.ask("again")
        return got, first.qsize(), first.get_nowait(), asks.editors

    got, before, after, editors = asyncio.run(scenario())
    assert got == ["run the tests", MAX_TEXT]
    assert before == 1 and after == "again" and editors == 1     # the first editor only once the last one left
