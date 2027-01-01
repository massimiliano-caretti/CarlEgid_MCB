"""
Multiplexed /v1/responses streams (A63-05), on only with integrations.openai_api.responses_websocket.

A stream is one response made by the same respond() as POST /v1/responses (compaction, stored responses, the agent,
the local models): only the delivery differs. Its events are kept in order under a cursor, so a client can run
several streams on one WebSocket (engine/api/compat/responses_ws.py), drop, reconnect and go on from its last cursor
without the work being done again.

  stream id   "strm_" + 24 random url-safe characters, derived from nothing. Only its owner, the same account AND
              the same key (or the same keyless local client), can resume, steer, cancel or fork it: for anybody
              else it does not exist ("not_found", never "forbidden")
  events      every event of the SSE route, with the same type, fields and order, plus "stream_id" and "cursor"
              (0, 1, 2 ... per stream, without gaps); then the stream's own: stream.created, response.steer.accepted /
              .applied / .not_applied, stream.cancelled, error, and stream.ended always last
  bounds      RING_SIZE events kept per stream (a cursor older than those gets a stream.snapshot of the response so
              far, then the live events); responses_websocket_streams running at once per caller (one more: the
              error too_many_streams); RETAINED_PER_CALLER streams kept per caller (the oldest finished are
              forgotten); MAX_PENDING_STEERS steers waiting per stream; a stream without any connection for
              responses_websocket_resume_s is cancelled (still running) or forgotten (finished)
  steer       a message for an agent turn ("carlegid"), taken in at the turn's next safe point exactly as the chat's
              interjection (ChatRunner.interject): response.steer.accepted at once, response.steer.applied when a
              safe point took it in, response.steer.not_applied when the turn ended first (the chat keeps it as a
              message). A local model's stream has no safe point: its steer is refused (steer_unsupported)
  fork        a new stream from what its caller can read of one of its own streams: that stream's input and the
              output items finished so far, then the fork's new input

The streams live in this process only (STREAMS): an engine restart stops their work and forgets them; a stored
response among them (store: true) is reported interrupted as any other (responses_state.visible).
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import secrets
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, AsyncIterator, Awaitable, Callable

from fastapi.responses import Response

from engine.api.compat import responses_state
from engine.api.compat.common import AGENT_MODEL_ID, integration_settings
from engine.api.compat.responses_store import Caller
from engine.core.ids import new_id
from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

RING_SIZE = 4096                 # events kept per stream for a reconnect
RETAINED_PER_CALLER = 32         # streams kept per caller, running and finished
MAX_PENDING_STEERS = 8           # steers accepted and not yet taken in, per stream
MAX_STEER_CHARS = 20_000
DEFAULT_STREAMS = 4
DEFAULT_RESUME_S = 600.0
RUNNING = "running"
NOT_INHERITED = ("input", "previous_response_id", "store", "background", "stream")
NOT_FIELDS = ("type", "stream_id", "request_id", "input", "previous_response_id")


class StreamError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


@dataclass(frozen=True)
class MuxSettings:
    enabled: bool = False
    max_streams: int = DEFAULT_STREAMS
    resume_s: float = DEFAULT_RESUME_S


def mux_settings(services: SettingsView) -> MuxSettings:
    """integrations.openai_api.responses_websocket(_streams, _resume_s), with safe defaults for malformed values."""
    raw = integration_settings(services)
    try:
        streams = min(RETAINED_PER_CALLER, max(1, int(raw.get("responses_websocket_streams", DEFAULT_STREAMS))))
    except (TypeError, ValueError):
        streams = DEFAULT_STREAMS
    try:
        resume_s = max(0.0, float(raw.get("responses_websocket_resume_s", DEFAULT_RESUME_S)))
    except (TypeError, ValueError):
        resume_s = DEFAULT_RESUME_S
    return MuxSettings(enabled=raw.get("responses_websocket") is True, max_streams=streams, resume_s=resume_s)


def plain_event(kind: str, event: dict) -> dict:
    """The ResponseBuilder's encoder for a stream: the event object itself (the HTTP route encodes it as SSE)."""
    return event


def partial_item(current: dict) -> dict:
    """The item a builder is writing, with its text so far (a snapshot after a gap)."""
    from engine.api.compat.responses import message_item, reasoning_item

    text = "".join(current["parts"])
    if current["kind"] == "reasoning":
        return reasoning_item(current["id"], text)
    return {**message_item(current["id"], text), "status": "in_progress"}


class Stream:
    """One multiplexed response: its ordered events (a bounded ring under cursors), its task and its steers.
    For responses.py it is the run of answer() (response_id, extra, deliver, conversation_id, observe)."""

    background = True            # answer() awaits it: the stream is its own task, no HTTP request to watch

    def __init__(self, owner: Caller, body: dict, ring_size: int = RING_SIZE):
        self.stream_id = "strm_" + secrets.token_urlsafe(18)
        self.owner = owner
        self.body = body
        self.response_id = f"resp_{new_id()}"
        self.stored: responses_state.StatefulRun | None = None
        self.conversation_in: list[dict] = []
        self.conversation_id: str | None = None      # set by run_agent: the chat whose turn a steer reaches
        self.builder: Any = None
        self.task: asyncio.Task | None = None
        self.status = RUNNING
        self.finished_at: float | None = None
        self.listeners: set[asyncio.Event] = set()   # the connections attached: woken at every event
        self.steers: deque[tuple[str, str]] = deque()
        self.expiry: asyncio.TimerHandle | None = None
        self._ring: deque[tuple[int, str]] = deque(maxlen=ring_size)
        self._next = 0

    # ---------------------------------------------------------------- owner and state
    def owned_by(self, caller: Caller) -> bool:
        return caller.account == self.owner.account and caller.key_id == self.owner.key_id

    @property
    def running(self) -> bool:
        return self.status == RUNNING

    @property
    def last_cursor(self) -> int:
        return self._next - 1

    # ---------------------------------------------------------------- events
    def push(self, event: dict) -> int:
        """Appends an event under the next cursor, serialized now (the builder changes its objects later)."""
        cursor = self._next
        self._next += 1
        frame = {"type": event.get("type"), "stream_id": self.stream_id, "cursor": cursor, **event}
        self._ring.append((cursor, json.dumps(frame, ensure_ascii=False)))
        for listener in self.listeners:
            listener.set()
        return cursor

    def since(self, cursor: int, limit: int) -> tuple[list[str], int, bool]:
        """(frames after cursor, at most limit; the cursor they reach; True when some of them were dropped already)."""
        if not self._ring or cursor >= self.last_cursor:
            return [], cursor, False
        oldest = self._ring[0][0]
        if cursor + 1 < oldest:
            return [], cursor, True
        start = cursor + 1 - oldest
        frames = [text for _, text in itertools.islice(self._ring, start, start + limit)]
        return frames, cursor + len(frames), False

    def snapshot(self) -> str:
        """The response so far, the item being written included, at the newest cursor: what a late reader gets."""
        response = None
        if self.builder is not None:
            response = self.builder.final()
            output = list(response["output"])
            current = self.builder._open
            if current:
                output[current["index"]] = partial_item(current)
            response["output"] = [item for item in output if item]
        return json.dumps({"type": "stream.snapshot", "stream_id": self.stream_id, "cursor": self.last_cursor,
                           "status": self.status, "response": response}, ensure_ascii=False)

    # ---------------------------------------------------------------- the run of responses.answer()
    def extra(self) -> dict | None:
        return self.stored.extra() if self.stored is not None else None

    def attach_stored(self, stored: responses_state.StatefulRun | None, items: list[dict]) -> None:
        """What respond() decided: the stored run (store: true with stored responses on) and the input sent."""
        self.stored = stored
        self.conversation_in = list(items)
        if stored is not None:
            self.response_id = stored.response_id

    async def deliver(self, builder: Any, fragments: AsyncIterator[dict], stream: bool) -> dict:
        builder.encode = plain_event
        self.builder = builder
        stored = self.stored
        if stored is not None:
            stored.conversation_id = self.conversation_id
            responses_state.LIVE[self.response_id] = None
            stored._save(builder.final(), "in_progress")
        try:
            async for event in builder.stream(fragments):
                self.push(event)
        except asyncio.CancelledError:
            builder.output = [item for item in builder.output if item]
            builder.status = "cancelled"
            raise
        finally:
            if stored is not None:
                responses_state.LIVE.pop(self.response_id, None)
                if builder.status == "cancelled":
                    stored._save(builder.final(), "cancelled")
                else:
                    stored._finish(builder.final())
        return builder.final()

    def observe(self, event: dict) -> None:
        """A user_interjection of the turn: the oldest steer it carries has been taken in at a safe point."""
        content = str((event.get("message") or {}).get("content") or "")
        for steer in self.steers:
            if content.endswith(steer[1]):
                self.steers.remove(steer)
                self.push({"type": "response.steer.applied", "steer_id": steer[0]})
                return

    # ---------------------------------------------------------------- the stream's task
    async def run(self, make: Callable[[], Awaitable[Any]]) -> None:
        """The response, then the stream's end; an error answered before any event becomes an "error" event."""
        try:
            result = await make()
            if isinstance(result, Response) and result.status_code >= 400:
                self.push({"type": "error", "status": result.status_code, **json.loads(bytes(result.body))})
                self.status = "failed"
            else:
                self.status = self.builder.status if self.builder is not None else "completed"
        except asyncio.CancelledError:
            self.status = "cancelled"
            self.push({"type": "stream.cancelled", "response": self.builder.final() if self.builder else None})
        except Exception as exc:
            logger.warning("Response stream %s failed: %s", self.stream_id, exc)
            self.status = "failed"
            self.push({"type": "error", "error": {"code": "server_error", "message": f"{type(exc).__name__}: {exc}"}})
        finally:
            self._end()

    def settle(self, task: asyncio.Task) -> None:
        """Done callback: a task cancelled before its first step never ran run(); its end is written here."""
        if self.running:
            self.status = "cancelled"
            self.push({"type": "stream.cancelled", "response": None})
            self._end()

    def _end(self) -> None:
        if self.status == RUNNING or self.status == "in_progress":
            self.status = "incomplete"
        for steer_id, _ in self.steers:          # the chat keeps them as messages after the turn
            self.push({"type": "response.steer.not_applied", "steer_id": steer_id, "reason": "turn_ended"})
        self.steers.clear()
        self.finished_at = time.time()
        self.push({"type": "stream.ended", "status": self.status})

    # ---------------------------------------------------------------- steering
    def steer(self, runner: Any, steer_id: str, text: str) -> None:
        """Queues text for the turn's next safe point (the chat's interjection) and acknowledges the acceptance."""
        if not self.running:
            raise StreamError("stream_finished", f"The stream has ended ({self.status}).")
        if self.body.get("model") != AGENT_MODEL_ID:
            raise StreamError("steer_unsupported", f"Only the agent model \"{AGENT_MODEL_ID}\" has safe points to steer at.")
        if self.conversation_id is None:
            raise StreamError("not_ready", "The turn has not started yet: steer again in a moment.")
        if len(self.steers) >= MAX_PENDING_STEERS:
            raise StreamError("too_many_steers", f"At most {MAX_PENDING_STEERS} steers wait for a safe point.")
        if not runner.interject(self.conversation_id, text):
            raise StreamError("no_safe_point", "The turn has no safe point left: send the text as a new response.")
        self.steers.append((steer_id, text))
        self.push({"type": "response.steer.accepted", "steer_id": steer_id})

    def fork_body(self, message: dict, new_items: list[dict]) -> dict:
        """The request of a fork: this stream's fields, what its caller can read of it (its input and the output items
        finished so far), then the new input; the message's other fields override the inherited ones."""
        if not self.conversation_in:
            raise StreamError("not_ready", "The stream has no state to fork yet.")
        finished = [item for item in (self.builder.output if self.builder is not None else []) if item]
        inherited = {key: value for key, value in self.body.items() if key not in NOT_INHERITED}
        fields = {key: value for key, value in message.items() if key not in NOT_FIELDS}
        return {**inherited, **fields, "input": self.conversation_in + finished + new_items}


class StreamRegistry:
    """The streams of this process, by id; every lookup is checked against the caller."""

    def __init__(self) -> None:
        self._streams: dict[str, Stream] = {}

    def find(self, caller: Caller, stream_id: Any) -> Stream:
        stream = self._streams.get(stream_id) if isinstance(stream_id, str) else None
        if stream is None or not stream.owned_by(caller):
            raise StreamError("not_found", "Stream not found.")
        return stream

    def admit(self, caller: Caller, settings: MuxSettings) -> None:
        """Room for one more stream of the caller: refused when too many run; the oldest finished are forgotten."""
        mine = [stream for stream in self._streams.values() if stream.owned_by(caller)]
        if sum(stream.running for stream in mine) >= settings.max_streams:
            raise StreamError("too_many_streams", f"At most {settings.max_streams} streams run at once.")
        finished = sorted((stream for stream in mine if not stream.running), key=lambda stream: stream.finished_at or 0)
        for stream in finished[:max(0, len(mine) + 1 - RETAINED_PER_CALLER)]:
            self.forget(stream)

    def add(self, stream: Stream) -> None:
        self._streams[stream.stream_id] = stream

    def forget(self, stream: Stream) -> None:
        self._streams.pop(stream.stream_id, None)
        if stream.expiry is not None:
            stream.expiry.cancel()
            stream.expiry = None

    def attach(self, stream: Stream, listener: asyncio.Event) -> None:
        stream.listeners.add(listener)
        if stream.expiry is not None:
            stream.expiry.cancel()
            stream.expiry = None

    def detach(self, stream: Stream, listener: asyncio.Event, settings: MuxSettings) -> None:
        """The last connection gone: the stream waits responses_websocket_resume_s for a reconnect."""
        stream.listeners.discard(listener)
        if not stream.listeners and stream.expiry is None and self._streams.get(stream.stream_id) is stream:
            stream.expiry = asyncio.get_running_loop().call_later(settings.resume_s, self.expire, stream)

    def expire(self, stream: Stream) -> None:
        stream.expiry = None
        if stream.listeners:
            return
        if stream.running and stream.task is not None:
            stream.task.cancel()
        self.forget(stream)

    def running(self) -> int:
        return sum(stream.running for stream in self._streams.values())


STREAMS = StreamRegistry()
