"""
WS /v1/responses (A63-05): the Responses API on a WebSocket, several responses multiplexed and steerable.
Off by default (integrations.openai_api.responses_websocket): the handshake is then refused (close code 4404).
Streams, cursors and bounds: engine/api/compat/responses_streams.py; for clients: docs/CLIENTS.md.

Client messages, one JSON object per text frame:
  {"type": "response.create", "request_id"?: str, ...the body of POST /v1/responses}
  {"type": "response.fork", "stream_id": str, "request_id"?: str, "input": ..., ...fields that change}
  {"type": "response.steer", "stream_id": str, "text": str, "steer_id"?: str}
  {"type": "response.cancel", "stream_id": str}                    idempotent; the other streams go on
  {"type": "stream.resume", "stream_id": str, "cursor": int}        the events after cursor (-1: all those kept)
Server frames: the stream events (each with "stream_id" and "cursor"), stream.resumed, and "error" with a code.

Security: the /v1 key rules at the handshake (check_api_key; a browser page, which always sends an Origin, is
refused), then every stream id against the caller (Stream.owned_by). One connection sends the frames of its streams
in turns of at most SEND_BATCH per stream, so a fast stream never holds the others back.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import deque

from fastapi import APIRouter, HTTPException, WebSocket

from engine.api.compat.common import MALFORMED_ERRORS, check_api_key
from engine.api.compat.responses import input_items, respond
from engine.api.compat.responses_state import request_caller
from engine.api.compat.responses_streams import (MAX_STEER_CHARS, STREAMS, MuxSettings, Stream, StreamError,
                                                 mux_settings)
from engine.core.ids import new_id
from engine.core.service_views import CompatStored

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1", tags=["OpenAI Responses compatibility"])

MAX_MESSAGE_CHARS = 8 * 1024 * 1024    # one client message (images in the input included)
MAX_LABEL = 200                        # request_id, steer_id
SEND_BATCH = 256                       # frames of one stream per turn of the sender
DIRECT_REPLIES = 64                    # frames of no stream (errors, resumed) waiting to be sent; older ones drop
CLOSE_OFF, CLOSE_UNAUTHORIZED, CLOSE_FORBIDDEN = 4404, 4401, 4403


@router.websocket("/responses")
async def responses_socket(websocket: WebSocket):
    """The multiplexed transport of /v1/responses (refused with the switch off, as an unknown route)."""
    services: CompatStored = websocket.app.state.services
    settings = mux_settings(services)
    if not settings.enabled:
        await websocket.close(code=CLOSE_OFF)
        return
    try:
        check_api_key(websocket, services)
    except HTTPException as exc:
        await websocket.close(code=CLOSE_UNAUTHORIZED if exc.status_code == 401 else CLOSE_FORBIDDEN)
        return
    await websocket.accept()
    await Connection(websocket, services, websocket.app.state.chat_runner, settings).serve()


def _label(message: dict, key: str) -> str | None:
    value = message.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value or len(value) > MAX_LABEL:
        raise StreamError("invalid_value", f"{key}: a string of 1 to {MAX_LABEL} characters")
    return value


class Connection:
    """One client connection: its messages in, the frames of the streams it is attached to out."""

    def __init__(self, websocket: WebSocket, services: CompatStored, runner, settings: MuxSettings):
        self.websocket, self.services, self.runner, self.settings = websocket, services, runner, settings
        self.caller = request_caller(websocket)
        self.wake = asyncio.Event()
        self.cursors: dict[str, int] = {}            # attached stream -> the last cursor sent
        self.streams: dict[str, Stream] = {}
        self.direct: deque[str] = deque(maxlen=DIRECT_REPLIES)

    async def serve(self) -> None:
        sender = asyncio.create_task(self._send_loop())
        try:
            while True:
                message = await self.websocket.receive()
                if message.get("type") == "websocket.disconnect":
                    break
                self.handle(message.get("text"))
        finally:
            sender.cancel()
            for stream in self.streams.values():     # the streams go on: a reconnect resumes them
                STREAMS.detach(stream, self.wake, self.settings)

    # ---------------------------------------------------------------- messages in
    def handle(self, text: str | None) -> None:
        message: dict = {}
        try:
            if text is None or len(text) > MAX_MESSAGE_CHARS:
                raise StreamError("invalid_message", f"one JSON object per text frame, at most {MAX_MESSAGE_CHARS} characters")
            try:
                message = json.loads(text)
            except ValueError as exc:
                raise StreamError("invalid_message", "invalid JSON") from exc
            if not isinstance(message, dict):
                message = {}
                raise StreamError("invalid_message", "a JSON object is expected")
            action = self.ACTIONS.get(message.get("type"))
            if action is None:
                raise StreamError("unknown_type", "type: response.create, response.fork, response.steer, "
                                                  "response.cancel or stream.resume")
            action(self, message)
        except StreamError as exc:
            self._error(message, exc.code, exc.message)
        except MALFORMED_ERRORS as exc:              # fields of the wrong type: the client's mistake, the connection stays
            self._error(message, "invalid_message", f"malformed message: {exc}")

    def _error(self, message: dict, code: str, text: str) -> None:
        self.reply({"type": "error", "stream_id": message.get("stream_id"), "request_id": message.get("request_id"),
                    "steer_id": message.get("steer_id"), "error": {"code": code, "message": text}})

    def create(self, message: dict) -> None:
        body = {key: value for key, value in message.items() if key not in ("type", "request_id")}
        self._start(body, _label(message, "request_id"), None)

    def fork(self, message: dict) -> None:
        source = STREAMS.find(self.caller, message.get("stream_id"))
        new_items = input_items(message)
        if not new_items:
            raise StreamError("invalid_value", "input: a fork needs at least one new item")
        self._start(source.fork_body(message, new_items), _label(message, "request_id"), source.stream_id)

    def steer(self, message: dict) -> None:
        stream = STREAMS.find(self.caller, message.get("stream_id"))
        text = message.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_STEER_CHARS:
            raise StreamError("invalid_value", f"text: 1 to {MAX_STEER_CHARS} characters")
        stream.steer(self.runner, _label(message, "steer_id") or f"steer_{new_id()}", text)

    def cancel(self, message: dict) -> None:
        stream = STREAMS.find(self.caller, message.get("stream_id"))
        if stream.running and stream.task is not None:
            stream.task.cancel()

    def resume(self, message: dict) -> None:
        stream = STREAMS.find(self.caller, message.get("stream_id"))
        cursor = message.get("cursor", -1)
        if not isinstance(cursor, int) or isinstance(cursor, bool) or not -1 <= cursor <= stream.last_cursor:
            raise StreamError("invalid_cursor", f"cursor: an integer from -1 to {stream.last_cursor}")
        self.reply({"type": "stream.resumed", "stream_id": stream.stream_id, "cursor": cursor,
                    "status": stream.status})
        self._attach(stream, cursor)

    ACTIONS = {"response.create": create, "response.fork": fork, "response.steer": steer,
               "response.cancel": cancel, "stream.resume": resume}

    def _start(self, body: dict, request_id: str | None, forked_from: str | None) -> None:
        if body.get("background"):
            raise StreamError("unsupported_parameter", "background: a WebSocket stream runs on its own already")
        STREAMS.admit(self.caller, self.settings)
        stream = Stream(self.caller, body)
        STREAMS.add(stream)
        stream.push({"type": "stream.created", "request_id": request_id, "forked_from": forked_from})
        self._attach(stream, -1)
        stream.task = asyncio.get_running_loop().create_task(
            stream.run(lambda: respond(self.websocket, self.services, self.runner, body, stream)))
        stream.task.add_done_callback(stream.settle)

    def _attach(self, stream: Stream, cursor: int) -> None:
        self.streams[stream.stream_id] = stream
        self.cursors[stream.stream_id] = cursor
        STREAMS.attach(stream, self.wake)
        self.wake.set()

    def reply(self, frame: dict) -> None:
        self.direct.append(json.dumps(frame, ensure_ascii=False))
        self.wake.set()

    # ---------------------------------------------------------------- frames out
    async def _send_loop(self) -> None:
        try:
            while True:
                await self.wake.wait()
                self.wake.clear()
                while self.direct:
                    await self.websocket.send_text(self.direct.popleft())
                for stream_id, stream in list(self.streams.items()):
                    await self._send_stream(stream_id, stream)
        except asyncio.CancelledError:
            raise
        except Exception as exc:                     # the client went away mid-send: the receive loop ends too
            logger.debug("Responses WebSocket send stopped: %s", exc)

    async def _send_stream(self, stream_id: str, stream: Stream) -> None:
        start = self.cursors.get(stream_id, -1)
        frames, cursor, gap = stream.since(start, SEND_BATCH)
        if gap:                                      # past the ring: the response so far, then the live events
            frames, cursor = [stream.snapshot()], stream.last_cursor
        for frame in frames:
            await self.websocket.send_text(frame)
        if self.cursors.get(stream_id) != start:     # a stream.resume moved it meanwhile: that one wins
            self.wake.set()
            return
        self.cursors[stream_id] = cursor
        if cursor < stream.last_cursor:
            self.wake.set()                          # more of it after the other streams' turn
        elif not stream.running and self.streams.pop(stream_id, None) is not None:
            self.cursors.pop(stream_id, None)        # stream.ended sent: nothing follows
            STREAMS.detach(stream, self.wake, self.settings)
