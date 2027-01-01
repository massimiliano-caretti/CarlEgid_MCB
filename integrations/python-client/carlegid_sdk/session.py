"""
The asynchronous session (CarlEgidClient, also AsyncCarlEgid) and the one-shot query().

    async for message in query("Fix the failing test", CarlEgidOptions(cwd="~/project", permission_mode="accept_edits")):
        ...

    async with CarlEgidClient(options) as client:            # one chat, several turns
        await client.query("Read README.md")
        async for message in client.receive_response():      # ends with a ResultMessage
            ...
        await client.set_permission_mode("plan")              # from the next turn
        await client.interrupt()                              # POST /api/chat/{id}/stop (from another task)
        result = await client.measure("Fix the test")         # one turn and its TurnResult (turn_result.py)

A turn is over only at its final event ("done"). A stream that drops before it is followed again
(GET /api/chat/{id}/stream, at most turn_follow.MAX_REATTACH times, when the transport has follow(path)); a turn whose
end never arrived ends with an incomplete ResultMessage (is_error), never a silent success.

Every call goes through the engine's HTTP API (a Transport: carlegid_client.CarlEgidClient by default, any object
with request(method, path, body) and stream(path, body) in tests), so permissions, sandbox and network gate stay the
engine's. The blocking stream is read in a worker thread; permission requests are answered here with the options'
can_use_tool (permissions.py) while the engine waits. The SDK's own MCP servers (tools.py) are started at connect
and stopped at close; they travel with every turn of the session (registered for that chat only).
"""

from __future__ import annotations

import asyncio
import http.client
import threading
import time
import urllib.parse
from typing import Any, AsyncIterator, Protocol

from carlegid_sdk import compat
from carlegid_sdk import turn_follow
from carlegid_sdk.messages import END_TYPES, Message, ResultCollector, parse_event
from carlegid_sdk.options import PERMISSION_MODES, CarlEgidOptions
from carlegid_sdk.permissions import DENY, decide
from carlegid_sdk.tools import SdkMcpServer
from carlegid_sdk.turn_result import TurnResult, turn_result

_END = object()


class Transport(Protocol):
    def request(self, method: str, path: str, body: Any = None) -> Any: ...

    def stream(self, path: str, body: dict) -> Any: ...

    # optional: follow(path) -> the events of a GET streaming route (a dropped turn is then followed again)


def default_transport(options: CarlEgidOptions) -> Transport:
    from carlegid_client import CarlEgidClient as HttpClient
    return HttpClient(options.base_url, token=options.token, timeout=options.timeout)


def _quoted(value: str) -> str:
    return urllib.parse.quote(value, safe="")


# --------------------------------------------------------------------------- #
# The session
# --------------------------------------------------------------------------- #

class CarlEgidClient:
    def __init__(self, options: CarlEgidOptions | None = None, transport: Transport | None = None):
        self.options = options or CarlEgidOptions()
        self.options.validate()
        self.transport = transport
        self.conversation_id: str | None = self.options.resume
        self._pending: AsyncIterator[Message] | None = None
        self._interrupted = False
        self._connected = False
        self._own_servers: list[SdkMcpServer] = []
        self.last_events: list[dict] = []                  # the raw events of the last turn (measure(), TurnResult)

    # -- life ---------------------------------------------------------------

    async def connect(self) -> None:
        if self._connected:
            return
        if self.transport is None:
            self.transport = default_transport(self.options)
        await asyncio.to_thread(compat.check, self.transport)
        if self.options.continue_conversation and not self.conversation_id:
            chats = await asyncio.to_thread(self.transport.request, "GET", "/api/conversations") or []
            self.conversation_id = chats[0].get("id") if chats and isinstance(chats[0], dict) else None
        for server in self.options.mcp_servers.values():
            if isinstance(server, SdkMcpServer):
                server.start()
                self._own_servers.append(server)
        self._connected = True

    async def disconnect(self) -> None:
        for server in self._own_servers:
            server.stop()
        self._own_servers, self._connected = [], False

    async def __aenter__(self) -> "CarlEgidClient":
        await self.connect()
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        await self.disconnect()

    # -- controls -----------------------------------------------------------

    async def set_permission_mode(self, mode: str) -> None:
        """The permission mode of the next turns (ask | accept_edits | plan | full)."""
        if mode not in PERMISSION_MODES:
            raise ValueError(f"permission_mode must be one of {', '.join(PERMISSION_MODES)}")
        self.options.permission_mode = mode

    async def set_model(self, model: str | None) -> None:
        self.options.model = model

    async def interrupt(self) -> bool:
        """Stops the running turn of the chat (its stream then ends with an interrupted ResultMessage)."""
        if not self.conversation_id or self.transport is None:
            return False
        self._interrupted = True
        reply = await asyncio.to_thread(self.transport.request, "POST",
                                        f"/api/chat/{_quoted(self.conversation_id)}/stop", {}) or {}
        return bool(reply.get("stopped"))

    # -- turns --------------------------------------------------------------

    async def query(self, prompt: str) -> None:
        """Starts a turn; read it with receive_response()."""
        await self.connect()
        self._pending = self._turn(prompt)

    async def receive_response(self) -> AsyncIterator[Message]:
        """The messages of the turn started by query(), ending with its ResultMessage."""
        if self._pending is None:
            raise RuntimeError("call query() first")
        pending, self._pending = self._pending, None
        async for message in pending:
            yield message

    receive_messages = receive_response

    async def ask(self, prompt: str) -> Any:
        """One turn, collected: its ResultMessage."""
        await self.query(prompt)
        result = None
        async for message in self.receive_response():
            result = message
        return result

    async def measure(self, prompt: str, peak_vram_mb: int | None = None) -> TurnResult:
        """One turn, then what it did: files changed, diff, tests run, resources (turn_result.py)."""
        result = await self.ask(prompt)
        wall_s = result.duration_s if result is not None else None
        return await turn_result(self.transport, self.conversation_id or "", self.last_events, wall_s=wall_s,
                                 peak_vram_mb=peak_vram_mb)

    def _mcp_configs(self) -> dict[str, dict]:
        return {name: server.config() if isinstance(server, SdkMcpServer) else dict(server)
                for name, server in self.options.mcp_servers.items()}

    async def _ensure_chat(self) -> None:
        """A code folder (cwd) needs the chat first: created, then its code folder set (as `carlegid --cwd`)."""
        if self.conversation_id or not self.options.cwd:
            return
        import os
        folder = os.path.realpath(os.path.expanduser(self.options.cwd))
        if not os.path.isdir(folder):
            raise ValueError(f"cwd: not a folder: {self.options.cwd}")
        chat = await asyncio.to_thread(self.transport.request, "POST", "/api/conversations",
                                       {"title": None, "model": self.options.model, "project_id": None})
        self.conversation_id = chat["id"]
        await asyncio.to_thread(self.transport.request, "PATCH", f"/api/conversations/{_quoted(self.conversation_id)}",
                                {"code_folder": folder})

    async def _turn(self, prompt: str) -> AsyncIterator[Message]:
        await self._ensure_chat()
        options, started = self.options, time.monotonic()
        body = options.body(prompt, self.conversation_id, self._mcp_configs())
        collector = ResultCollector(self.conversation_id)
        self._interrupted = False
        self.last_events = []
        source, replay, attempts = _events(self.transport.stream, "/api/chat", body), None, 0
        while True:
            async for event in _dropped_quietly(source, self.last_events):
                if replay is not None:
                    if event.get("type") in END_TYPES and not replay.resumed:
                        self._ended_unseen(collector)   # the turn ended while the stream was down
                        attempts = turn_follow.MAX_REATTACH
                        break
                    event = replay.admit(event)
                    if event is None:
                        continue
                if event.get("type") == "permission_request":
                    await self._answer(event)            # the decision is in the event before it is counted
                collector.add(event)
                self.last_events.append(event)
                if event.get("type") == "conversation":
                    self.conversation_id = collector.conversation_id
                message = parse_event(event, options.include_partial_messages)
                if message is not None:
                    yield message
            follow = getattr(self.transport, "follow", None)
            if (collector.finished or self._interrupted or follow is None or not self.conversation_id
                    or attempts >= turn_follow.MAX_REATTACH):
                break
            attempts += 1                                # dropped before its end: the turn's stream again
            source, replay = _events(follow, turn_follow.follow_path(self.conversation_id)), \
                turn_follow.Replay(self.last_events)
        yield collector.result(time.monotonic() - started, interrupted=self._interrupted)

    def _ended_unseen(self, collector: ResultCollector) -> None:
        """The turn ended while the stream was down: complete only when its saved answer can be read."""
        answer = turn_follow.saved_answer(self.transport, self.conversation_id or "", collector.turn_seq)
        if answer is not None:
            collector.text, collector.finished = answer, True

    async def _answer(self, event: dict) -> None:
        request_id = str(event.get("request_id") or "")
        try:
            decision = await decide(self.options.can_use_tool, self.options.fallback(), event, self.conversation_id)
        except BaseException:
            await asyncio.to_thread(self._resolve, request_id, DENY)    # the engine is never left waiting
            raise
        event["decision"] = decision
        if decision:
            await asyncio.to_thread(self._resolve, request_id, decision)

    def _resolve(self, request_id: str, decision: str) -> None:
        self.transport.request("POST", f"/api/permissions/{_quoted(request_id)}", {"decision": decision, "by": "script"})


AsyncCarlEgid = CarlEgidClient


# --------------------------------------------------------------------------- #
# The blocking stream, read in a worker thread
# --------------------------------------------------------------------------- #

async def _events(open_stream: Any, *arguments: Any) -> AsyncIterator[dict]:
    """The events of open_stream(*arguments) (a blocking generator), read in a worker thread."""
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()

    def read() -> None:
        try:
            for event in open_stream(*arguments):
                loop.call_soon_threadsafe(queue.put_nowait, event)
        except BaseException as exc:                       # handed to the reader
            loop.call_soon_threadsafe(queue.put_nowait, exc)
        loop.call_soon_threadsafe(queue.put_nowait, _END)

    threading.Thread(target=read, name="carlegid-sdk-stream", daemon=True).start()
    while True:
        item = await queue.get()
        if item is _END:
            return
        if isinstance(item, BaseException):
            raise item
        yield item


async def _dropped_quietly(source: AsyncIterator[dict], received: list) -> AsyncIterator[dict]:
    """
    The events of a turn's stream; a connection that breaks once the turn has started ends the stream like a cut
    (followed again, else incomplete) instead of raising. Before the first event, and on a reattachment that the engine
    refuses (no turn running, a 404), the failure ends the stream too when the turn was already under way.
    """
    try:
        async for event in source:
            yield event
    except (OSError, http.client.HTTPException):
        if not received:
            raise
    except Exception as exc:                               # the transport's own error (CarlEgidError: a status)
        if not received or not hasattr(exc, "status"):
            raise


async def query(prompt: str, options: CarlEgidOptions | None = None,
                transport: Transport | None = None) -> AsyncIterator[Message]:
    """One turn in a new chat (or options.resume / continue_conversation): its typed messages, then the result."""
    async with CarlEgidClient(options, transport) as client:
        await client.query(prompt)
        async for message in client.receive_response():
            yield message
