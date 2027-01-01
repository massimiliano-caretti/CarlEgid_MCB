"""
Broadcast of the events of a turn to zero, one or more listeners.

A turn no longer depends on the page that started it: if the browser is
closed the work goes on, and whoever reopens the chat reconnects and sees the turn
again from the beginning (as in Claude and ChatGPT). All the events of the turn stay in
memory while the turn is running; on reconnection they are sent again in compact
form (text fragments merged, permissions already decided omitted, a single status).

Text fragments ("token" / "thinking") are coalesced before they reach the listeners:
the first fragment of a burst goes out at once (no added latency for the first token),
the following ones are gathered for COALESCE_SECONDS (or until COALESCE_CHARS) and sent
as ONE event with the concatenated text. The event schema does not change (a token event
simply carries a longer "text"), so every client that appends the text keeps working.
Any other event first flushes the pending text: the order of the events is preserved.
The stored copy of the turn keeps consecutive fragments merged, so a replay stays small.

Live activity indicator (agents/activity.py): every event is shown to the ActivityTracker of the turn
before it is sent; the tracker sends "activity" events (phase, elapsed time, tokens, context gauge).
They bypass the text coalescing and are not stored with the turn: only the latest one is kept and a
reconnecting listener receives it after the replay.

Running sub-agents (agents/agent_runs.py): the AgentRegistry of the turn sends an "agents" event with the
current list whenever a sub-agent starts, changes state or ends. Like the activity events they are not
stored with the turn: a reconnecting listener receives the latest non-empty list after the replay.

Bounded memory (AR-19): a listener's queue holds at most MAX_QUEUED_EVENTS live events. A listener that falls
that far behind (a stalled page, a slow channel) is not served any more: its queue is emptied and holds ONE
"resync" marker; when the listener reads it, the queue refills itself with the replay ("resume" + the turn so
far) and the live events follow, so emit never waits for a slow listener and a never-reading one costs nothing.
The stored copy of the turn is compacted on write by the replay rules (only the last status, a decided
permission dropped with its request) and kept under STORED_BUDGET_BYTES: the head of the turn and its tail stay,
the events in between are dropped and one "replay_gap" event marks where (an undecided permission is never
dropped). The journal and the database stay the source of truth; this copy only serves reconnections.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time

from engine.agents.runs import activity, agent_runs
from engine.core.stream_events import StreamEvent
from engine.llm.residency import warm_state

MERGEABLE = {"token", "thinking"}
COALESCE_SECONDS = 0.04        # at most ~25 text events per second per listener
COALESCE_CHARS = 1024          # a pending fragment this long is sent without waiting
MAX_QUEUED_EVENTS = 2000       # live events waiting in one listener's queue before it is resynchronised
STORED_BUDGET_BYTES = 4 * 1024 * 1024   # the stored copy of a turn (estimated as JSON) ...
STORED_HEAD_BYTES = 256 * 1024          # ... of which the start of the turn is always kept
COMPACT_TO = 0.75              # a compaction drops events until the copy is at this share of the budget

logger = logging.getLogger(__name__)


def _pure_text(event: StreamEvent) -> bool:
    """Only plain text fragments are merged (events with extra fields keep their identity)."""
    return event.type in MERGEABLE and set(event.data) == {"text"} and isinstance(event.data.get("text"), str)


class _TextRun:
    """Consecutive text fragments of the same type, stored as pieces (joined only when read)."""

    __slots__ = ("type", "parts")

    def __init__(self, kind: str, text: str):
        self.type = kind
        self.parts = [text]

    def event(self) -> StreamEvent:
        return StreamEvent(self.type, {"text": "".join(self.parts)})


def _size(item: StreamEvent | _TextRun) -> int:
    """Estimated bytes of a stored item (its JSON length): what the byte budget of the stored turn counts."""
    if isinstance(item, _TextRun):
        return sum(len(part) for part in item.parts)
    return len(item.type) + len(json.dumps(item.data, ensure_ascii=False, default=str))


class ListenerQueue(asyncio.Queue):
    """
    The queue of one listener. After an overflow it holds only the "resync" marker; reading the marker refills
    the queue with the replay of the turn and the listener is served live again (asyncio.Queue.get reads through
    get_nowait, so both ways of reading do it).
    """

    def __init__(self, broadcast: TurnBroadcast):
        super().__init__()
        self._broadcast = broadcast
        self.limit = MAX_QUEUED_EVENTS             # raised by the size of a replay put in at once
        self.marker: StreamEvent | None = None     # the resync marker waiting to be read (the listener is lagging)

    def get_nowait(self):
        event = super().get_nowait()
        if event is not None and event is self.marker:
            self.marker = None
            self._broadcast._resync(self)
        return event

    def clear(self) -> int:
        """Empties the queue; returns how many events were dropped."""
        dropped = 0
        while not self.empty():
            super().get_nowait()
            dropped += 1
        return dropped


class TurnBroadcast:
    def __init__(self, conversation_id: str, user_id: str | None, coalesce_seconds: float = COALESCE_SECONDS):
        self.conversation_id = conversation_id
        self.user_id = user_id
        self._stored: list[StreamEvent | _TextRun | None] = []   # None: an event compacted away on write
        self._stored_bytes = 0
        self._head_end: int | None = None         # the stored items before this index are the head (always kept)
        self._last_status: int | None = None      # index of the stored status (only the last one is kept)
        self._open_requests: dict = {}            # request_id -> index of a permission request not yet decided
        self.finished = False
        self.start_seq: int | None = None        # seq of the last message saved BEFORE the output of the turn
        self._subscribers: set[ListenerQueue] = set()
        self._observers: set[ListenerQueue] = set()   # passive listeners (a channel replica): not "somebody watching"
        self._coalesce = max(0.0, coalesce_seconds)
        self._pending: _TextRun | None = None     # text not yet sent to the listeners
        self._pending_chars = 0
        self._last_text_sent = float("-inf")      # monotonic time of the last text event sent
        self._timer: asyncio.TimerHandle | None = None
        # Live activity indicator: inactive until the agent loop starts (activity.begin)
        self.activity = activity.ActivityTracker(self._send_activity)
        self.last_activity: StreamEvent | None = None
        activity.install(self.activity)                     # the turn task (created after this) inherits it
        # Running sub-agents ("● 2 agents running" under the input box)
        self.agents = agent_runs.AgentRegistry(self._send_live, conversation_id=conversation_id, user_id=user_id)
        agent_runs.install(self.agents)
        # The model requests of the turn belong to this chat (which chat each model's cache holds: memory clock)
        warm_state.bind_conversation(conversation_id)

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers - self._observers)

    @property
    def events(self) -> list[StreamEvent]:
        """The events of the turn sent so far (consecutive text fragments already merged)."""
        return [item.event() if isinstance(item, _TextRun) else item for item in self._stored if item is not None]

    @property
    def stored_bytes(self) -> int:
        """Estimated size of the stored copy of the turn (kept under STORED_BUDGET_BYTES)."""
        return self._stored_bytes

    async def emit(self, event: StreamEvent) -> None:
        tracker = self.activity
        if tracker.intercept(event):                        # a phase reported through the emit of the turn
            return
        tracker.observe(event)
        if self._coalesce and _pure_text(event):
            self._emit_text(event)
            return
        self.flush()
        self._last_text_sent = float("-inf")             # after any other event a new burst of text starts
        self._dispatch(event)

    def flush(self) -> None:
        """Sends the pending text fragment now (before any other event and at the end of the turn)."""
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        pending, self._pending = self._pending, None
        if pending is not None:
            self._last_text_sent = time.monotonic()
            self._dispatch(pending.event())

    def finish(self) -> None:
        """End of the turn: the listeners receive the closing signal (None)."""
        self.flush()
        self.activity.close()
        self.agents.close()                                 # an agent still listed (stopped turn) is cleared
        self.finished = True
        for queue in self._subscribers:
            if queue.marker is None:                       # a lagging listener gets the end after its replay
                queue.put_nowait(None)

    def subscribe(self, replay: bool = False) -> ListenerQueue:
        """Queue of a new listener; with replay it already contains the turn up to this moment."""
        self.flush()                                       # the replay includes every fragment received so far
        queue = ListenerQueue(self)
        if replay:
            self._fill_replay(queue)
        if self.finished:
            queue.put_nowait(None)
        else:
            self._subscribers.add(queue)
        return queue

    def _fill_replay(self, queue: ListenerQueue) -> None:
        queue.put_nowait(StreamEvent("resume", {"conversation_id": self.conversation_id, "after_seq": self.start_seq}))
        for event in self.replay_events():
            queue.put_nowait(event)
        if self.last_activity is not None and not self.finished:
            queue.put_nowait(self.last_activity)          # the indicator as it is now
        if self.agents.count and not self.finished:
            queue.put_nowait(self.agents.event())         # the sub-agents running now
        queue.limit = queue.qsize() + MAX_QUEUED_EVENTS   # the replay itself never counts as falling behind

    def _resync(self, queue: ListenerQueue) -> None:
        """A lagging listener read its resync marker: the turn so far again, then the live events (or the end)."""
        self.flush()
        self._fill_replay(queue)
        if self.finished:
            queue.put_nowait(None)

    def _put(self, queue: ListenerQueue, event: StreamEvent) -> None:
        """Hands a live event to one listener: never blocks; a listener too far behind is resynchronised."""
        if queue.marker is not None:
            return                                         # lagging: it will read the replay instead
        if queue.qsize() < queue.limit:
            queue.put_nowait(event)
            return
        dropped = queue.clear()
        queue.marker = StreamEvent("resync", {"conversation_id": self.conversation_id, "dropped": dropped})
        queue.put_nowait(queue.marker)
        logger.info("Turn %s: a listener fell %d events behind, it will reload the turn", self.conversation_id, dropped)

    def observe(self) -> ListenerQueue:
        """A passive listener (the live replica on a chat channel): it gets every event, but the turn still counts
        as unwatched (the "Answer ready" notification of the PC is not lost)."""
        queue = self.subscribe(replay=True)
        self._observers.add(queue)
        return queue

    def unsubscribe(self, queue: ListenerQueue) -> None:
        self._subscribers.discard(queue)
        self._observers.discard(queue)

    def open_requests(self) -> list[StreamEvent]:
        """The turn's permission requests not decided yet, oldest first (the agents board offers them to decide in
        the chat's own dialog)."""
        found = (self._stored[index] for index in sorted(self._open_requests.values()) if index < len(self._stored))
        return [item for item in found if isinstance(item, StreamEvent)]

    def replay_events(self) -> list[StreamEvent]:
        """Events of the turn in compact form for whoever reconnects."""
        events = self.events
        resolved = {e.data.get("request_id") for e in events if e.type == "permission_resolved"}
        last_status = max((i for i, e in enumerate(events) if e.type == "status"), default=-1)
        compact: list[StreamEvent] = []
        for index, event in enumerate(events):
            if event.type in ("permission_request", "permission_resolved") and event.data.get("request_id") in resolved:
                continue                                   # permission already decided: no dialog
            if event.type == "status" and index != last_status:
                continue
            if event.type in ("history", "conversation"):
                continue                                   # whoever reconnects has already loaded the chat
            if compact and _pure_text(event) and compact[-1].type == event.type and _pure_text(compact[-1]):
                compact[-1] = StreamEvent(event.type, {"text": compact[-1].data["text"] + event.data["text"]})
            else:
                compact.append(event)
        return compact

    # ------------------------------------------------------------------ #

    def _emit_text(self, event: StreamEvent) -> None:
        text = event.data["text"]
        if not text:
            return
        if self._pending is not None and self._pending.type != event.type:
            self.flush()                                   # "thinking" then "token": two separate events, in order
        if self._pending is None:
            now = time.monotonic()
            if now - self._last_text_sent >= self._coalesce:
                self._last_text_sent = now                 # leading edge: the first fragment goes out at once
                self._dispatch(event)
                return
            self._pending = _TextRun(event.type, text)
            self._pending_chars = 0
            self._schedule_flush(self._last_text_sent + self._coalesce - now)
        else:
            self._pending.parts.append(text)
        self._pending_chars += len(text)
        if self._pending_chars >= COALESCE_CHARS:
            self.flush()

    def _schedule_flush(self, delay: float) -> None:
        if self._timer is not None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:                               # no loop (synchronous use): no waiting
            self.flush()
            return
        self._timer = loop.call_later(max(0.0, delay), self._timer_fired)

    def _timer_fired(self) -> None:
        self._timer = None
        self.flush()

    def _send_activity(self, event: StreamEvent) -> None:
        """Activity events: straight to the listeners (no coalescing flush, not stored, no journal)."""
        self.last_activity = event
        for queue in self._subscribers:
            self._put(queue, event)

    def _send_live(self, event: StreamEvent) -> None:
        """Agents events: straight to the listeners (not stored, no journal, never sent to a model)."""
        for queue in self._subscribers:
            self._put(queue, event)

    def _dispatch(self, event: StreamEvent) -> None:
        """Stores the event (merging consecutive text, compacted on write) and hands it to the listeners."""
        self._store(event)
        for queue in self._subscribers:
            self._put(queue, event)

    def _store(self, event: StreamEvent) -> None:
        last = self._stored[-1] if self._stored else None
        if _pure_text(event):
            text = event.data["text"]
            if isinstance(last, _TextRun) and last.type == event.type:
                last.parts.append(text)
            else:
                self._stored.append(_TextRun(event.type, text))
            self._stored_bytes += len(text)
        elif event.type == "permission_resolved":          # decided: neither it nor its request is replayed
            index = self._open_requests.pop(event.data.get("request_id"), None)
            if index is not None:
                self._drop(index)
            return
        else:
            if event.type == "status" and self._last_status is not None:
                self._drop(self._last_status)              # only the last status is replayed
            index = len(self._stored)
            self._stored.append(event)
            self._stored_bytes += _size(event)
            if event.type == "status":
                self._last_status = index
            elif event.type == "permission_request":
                self._open_requests[event.data.get("request_id")] = index
        if self._stored_bytes > STORED_BUDGET_BYTES:
            self._compact()

    def _drop(self, index: int) -> None:
        item = self._stored[index]
        if item is not None:
            self._stored_bytes -= _size(item)
            self._stored[index] = None

    def _compact(self) -> None:
        """Over the byte budget: keeps the head and the tail of the turn, drops the events in between (an
        undecided permission and the last item always stay) and marks the gap with one "replay_gap" event."""
        items = self._stored
        if self._head_end is None:
            total, end = 0, 0
            while end < len(items) - 1 and total < STORED_HEAD_BYTES:
                total += _size(items[end]) if items[end] is not None else 0
                end += 1
            self._head_end = end
        head, rest = items[:self._head_end], items[self._head_end:]
        omitted, offset = 0, self._head_end
        if rest and isinstance(rest[0], StreamEvent) and rest[0].type == "replay_gap":
            omitted = rest[0].data["omitted"]
            self._stored_bytes -= _size(rest.pop(0))
            offset += 1
        pinned = set(self._open_requests.values())
        target = int(STORED_BUDGET_BYTES * COMPACT_TO)
        kept: list = []
        for position, item in enumerate(rest):
            if item is None:
                continue
            if self._stored_bytes > target and offset + position not in pinned and position < len(rest) - 1:
                self._stored_bytes -= _size(item)
                omitted += 1
                continue
            kept.append(item)
        gap = StreamEvent("replay_gap", {"omitted": omitted})
        self._stored = head + [gap] + kept
        self._stored_bytes += _size(gap)
        self._last_status, self._open_requests = None, {}
        for index, item in enumerate(self._stored):
            if isinstance(item, StreamEvent) and item.type == "status":
                self._last_status = index
            elif isinstance(item, StreamEvent) and item.type == "permission_request":
                self._open_requests[item.data.get("request_id")] = index
