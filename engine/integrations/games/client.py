"""
CarlEgid's side of the bridge: one request at a time, each answered before the next, under the run's caps.

    BridgeClient(reader, writer, prefixed, limits)
        await hello(token) -> info        the first request (the bridge refuses everything before it)
        await call(cmd, **fields) -> dict the answer ({"ok": bool, ...}); BridgeError when the bridge does not answer
                                          in time or closes; RequestRefused (a BridgeError) for a request
                                          outside the protocol, never sent
        commands                          how many requests were sent
    open_tcp(port) -> (reader, writer)    a connection to the bridge's loopback listener (127.0.0.1 only)

Lines that are not the bridge's (the game's own printing on stdout) are kept, the last OUTPUT_LINES of them.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque

from engine.integrations.games.protocol import Limits, ProtocolError, bridge_line, encode, request

OUTPUT_LINES = 200
ANSWER_TIMEOUT_S = 30.0
LOOPBACK = "127.0.0.1"
LINE_LIMIT = 1 << 20             # one answer may carry a frame (base64 PNG): well above asyncio's 64 KiB default


class BridgeError(RuntimeError):
    """The bridge did not answer: closed, timed out, or a request outside the protocol."""


class RequestRefused(BridgeError):
    """A request outside the protocol, refused here before it was sent (the game is fine)."""


class BridgeClient:
    def __init__(self, reader: asyncio.StreamReader, writer, *, prefixed: bool, limits: Limits,
                 answer_timeout_s: float = ANSWER_TIMEOUT_S):
        self.reader = reader
        self.writer = writer
        self.prefixed = prefixed
        self.limits = limits
        self.answer_timeout_s = answer_timeout_s
        self.output: deque[str] = deque(maxlen=OUTPUT_LINES)
        self.commands = 0
        self._next_id = 0
        self._sent_at: deque[float] = deque()

    async def hello(self, token: str) -> dict:
        answer = await self.call("hello", token=token)
        if not answer.get("ok"):
            raise BridgeError(f"the bridge refused the hello: {answer.get('error')}")
        return answer.get("info") or {}

    async def call(self, cmd: str, *, timeout_s: float | None = None, **fields) -> dict:
        self._next_id += 1
        try:
            message = request(cmd, self._next_id, **fields)
        except ProtocolError as exc:
            raise RequestRefused(str(exc)) from None
        await self._pace()
        try:
            self.writer.write(encode(message))
            await self.writer.drain()
        except (ConnectionError, RuntimeError) as exc:
            raise BridgeError(f"the game closed the bridge ({exc})") from None
        self.commands += 1
        try:
            return await asyncio.wait_for(self._answer(self._next_id), timeout_s or self.answer_timeout_s)
        except asyncio.TimeoutError:
            raise BridgeError(f"no answer to {cmd} in time") from None

    async def _pace(self) -> None:
        """At most limits.max_commands_per_second requests in any second (a cap the bridge enforces too)."""
        now = time.monotonic()
        while self._sent_at and now - self._sent_at[0] >= 1.0:
            self._sent_at.popleft()
        if len(self._sent_at) >= self.limits.max_commands_per_second:
            await asyncio.sleep(1.0 - (now - self._sent_at[0]))
            self._sent_at.popleft()
        self._sent_at.append(time.monotonic())

    async def _answer(self, request_id: int) -> dict:
        while True:
            try:
                raw = await self.reader.readline()
            except ValueError:                           # a line over LINE_LIMIT: not the bridge's
                raise BridgeError("a line from the game exceeded the size limit") from None
            if not raw:
                raise BridgeError("the game closed the bridge")
            text = raw.decode("utf-8", "replace")
            message = bridge_line(text, self.prefixed)
            if message is None:
                if text.strip():
                    self.output.append(text.rstrip()[:500])
                continue
            if message.get("id") == request_id:
                return message
            # an answer without our id: the bridge's refusal of a malformed line, or a late answer; never ours


async def open_tcp(port: int, timeout_s: float = 10.0):
    """The bridge's listener: loopback only (the bridge listens on 127.0.0.1 and accepts one client)."""
    if not 0 < int(port) < 65536:
        raise BridgeError(f"not a port: {port}")
    try:
        return await asyncio.wait_for(asyncio.open_connection(LOOPBACK, int(port), limit=LINE_LIMIT), timeout_s)
    except (OSError, asyncio.TimeoutError) as exc:
        raise BridgeError(f"cannot reach the bridge on {LOOPBACK}:{port} ({exc})") from None
