"""
CarlEgid's answers in VS Code read aloud by his companion window (the owner, 2026-11-21): the extension relays the text
of each of its turns here, the companion page (interface/companion.html) listens and speaks it with his voice and his
animated face. Owner only (engine/api/routes/devices/companion_feed.py): one channel, the owner's.

Nothing runs while no companion window is open: publish() finds no listener and drops the events at once (the
extension then stops relaying that turn); a listener's queue is bounded, a slow page loses the oldest pieces, never
blocks the turn that relays them.

  KINDS          start (a turn begins: he thinks), text (a piece of his answer), withdraw (the message being written was
                 dropped: what of it is not read yet is never read), flush (a message ended: its last words are read),
                 end (the turn is over)
  clean(...)     the events kept from a relayed batch: known kinds, text only where it belongs, bounded
  FEED           the process's feed: subscribe() a window, batches(queue) its batches until the stream closes,
                 publish(events) -> how many windows listen
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator, Iterable
from typing import Any

KINDS = ("start", "text", "withdraw", "flush", "end")
MAX_TEXT = 20000                       # one relayed piece (the extension sends a few hundred characters at a time)
MAX_EVENTS = 200                       # one batch
QUEUE_BATCHES = 256                    # per window: a page that stopped reading keeps at most this many batches
MAX_LISTENERS = 8                      # companion windows open at once (each its own stream)
STALE_S = 60.0                         # a window holding unread batches this long is gone (its stream never read)


def clean(events: Iterable[Any]) -> list[dict[str, str]]:
    """The events of a batch that the page understands: {kind} or {kind: "text", text}; the rest dropped."""
    kept: list[dict[str, str]] = []
    for event in list(events or [])[:MAX_EVENTS]:
        kind = event.get("kind") if isinstance(event, dict) else None
        if kind not in KINDS:
            continue
        if kind == "text":
            text = str(event.get("text") or "")[:MAX_TEXT]
            if text:
                kept.append({"kind": kind, "text": text})
        else:
            kept.append({"kind": kind})
    return kept


class CompanionFeed:
    """Batches of events from the editor to the companion windows listening now (one event loop: the engine's)."""

    def __init__(self) -> None:
        self._queues: dict[asyncio.Queue, float] = {}           # each window's queue -> when it last read

    @property
    def listeners(self) -> int:
        self._prune()
        return len(self._queues)

    def _prune(self, now: float | None = None) -> None:
        """Forgets a window whose stream stopped reading (closed before it ever started, or stuck)."""
        now = time.monotonic() if now is None else now
        for queue, read_at in list(self._queues.items()):
            if queue.qsize() and now - read_at > STALE_S:
                self._queues.pop(queue, None)

    def publish(self, events: Iterable[Any]) -> int:
        """Hands the batch to every open window; how many windows listen (0: nobody, nothing kept)."""
        batch = clean(events)
        self._prune()
        if batch:
            for queue in list(self._queues):
                if queue.full():                     # a page that stopped reading: its oldest piece goes
                    with contextlib.suppress(asyncio.QueueEmpty):
                        queue.get_nowait()
                queue.put_nowait(batch)
        return len(self._queues)

    def subscribe(self) -> asyncio.Queue:
        """A window starts listening (at once: nothing published from now on is missed). Raises OverflowError when
        MAX_LISTENERS windows already listen."""
        if self.listeners >= MAX_LISTENERS:
            raise OverflowError("too many companion windows")
        queue: asyncio.Queue = asyncio.Queue(maxsize=QUEUE_BATCHES)
        self._queues[queue] = time.monotonic()
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self._queues.pop(queue, None)

    async def batches(self, queue: asyncio.Queue, idle_s: float = 15.0) -> AsyncIterator[list[dict[str, str]] | None]:
        """The batches of one window, in order; None every `idle_s` without any (a keep-alive for the stream). The
        window stops listening when the iteration ends (the stream closed)."""
        try:
            while True:
                try:
                    batch = await asyncio.wait_for(queue.get(), timeout=idle_s)
                except asyncio.TimeoutError:
                    batch = None
                if queue in self._queues:
                    self._queues[queue] = time.monotonic()
                yield batch
        finally:
            self.unsubscribe(queue)


FEED = CompanionFeed()
