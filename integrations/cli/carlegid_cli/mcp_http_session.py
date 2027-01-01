"""
The sessions of `carlegid mcp-serve --http` (carlegid_cli/mcp_http.py): the SAME McpServer as the stdio transport
(carlegid_cli/mcp_serve.py: versions, tools, permissions through elicitation, cancellation, resources, 2026-07-28),
with its messages carried by HTTP instead of stdout.

  Outlet        the answer channel of one POST: the responses to its requests and every message the server sends
                while serving them (a permission question, elicitation/create, goes out on the stream of the
                tools/call that asks it, as the Streamable HTTP transport requires: "The server MAY send JSON-RPC
                requests and notifications before sending the JSON-RPC response")
  HttpSession   an McpServer whose send() writes into the outlet of the request its thread serves (each request runs
                in its own worker thread); a message with no request to ride on (a cancellation notice after the
                client went away) is dropped and logged: this transport offers no standalone GET stream
  ScopedClient  the engine client of a read_only API key's session: GET /api/mcp-serve/tools?read_only=true and
                "read_only": true in every /api/mcp-serve/call body, so the engine itself offers and runs only the
                tools that change nothing (engine/integrations/mcp_server.py exposed_tools / run_call)
"""

from __future__ import annotations

import queue
import threading
import time
from typing import Any, Callable

from carlegid_cli.mcp_serve import McpServer

READ_ONLY_PATHS = ("/api/mcp-serve/tools",)
CALL_PATH = "/api/mcp-serve/call"


class ScopedClient:
    """An engine client (or a test double) that asks only for read-only tools (module docstring)."""

    def __init__(self, inner: Any):
        self._inner = inner

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def get(self, path: str) -> Any:
        if path in READ_ONLY_PATHS:
            path += "?read_only=true"
        return self._inner.get(path)

    def stream_chat(self, body: dict, path: str = "/api/chat"):
        if path == CALL_PATH:
            body = {**body, "read_only": True}
        return self._inner.stream_chat(body, path=path)


class Outlet:
    """One POST's messages, in order; done when every request of the POST has its response."""

    def __init__(self, request_ids: set):
        self.waiting = set(request_ids)
        self.messages: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        self.done = threading.Event()
        self._changed = threading.Event()               # a message came or the POST is done (wakes its stream)
        if not self.waiting:
            self.done.set()

    def put(self, message: dict) -> None:
        self.messages.put(message)
        self._changed.set()

    def reply(self, message: dict) -> None:
        """A response to one of the POST's requests (the last message of that request)."""
        self.messages.put({"jsonrpc": "2.0", **message})
        self.finish(message.get("id"))

    def finish(self, request_id: Any) -> None:
        """This request needs nothing more (answered, or cancelled by the client: answered by silence)."""
        with self._lock:
            self.waiting.discard(request_id)
            if not self.waiting:
                self.done.set()
        self._changed.set()

    def wait(self, timeout: float) -> bool:
        """
        Until a message comes or the POST is done (True), or `timeout` passes with neither (False). Call drain() after
        it: what came while it returned is then taken, and anything later wakes the next wait at once.
        """
        changed = self._changed.wait(timeout)
        self._changed.clear()
        return changed

    def drain(self) -> list[dict]:
        found = []
        while True:
            try:
                found.append(self.messages.get_nowait())
            except queue.Empty:
                return found


class HttpSession(McpServer):
    log_prefix = "carlegid mcp-serve --http"

    def __init__(self, client_factory: Callable[[], Any], folder: str, key_id: str, **options: Any):
        super().__init__(client_factory, folder, write=self._nowhere, **options)
        self.key_id = key_id
        self.session_id = ""
        self.last_used = time.monotonic()
        self._outlets: dict[Any, Outlet] = {}
        self._outlets_lock = threading.Lock()
        self._route = threading.local()

    def _nowhere(self, line: str) -> None:
        self.log(f"a message with no request to carry it was dropped: {line[:120]}")

    def send(self, message: dict) -> None:
        outlet = getattr(self._route, "outlet", None)
        if outlet is None:
            super().send(message)                            # -> _nowhere (logged)
            return
        outlet.put({"jsonrpc": "2.0", **message})

    def _serve_request(self, request_id: Any, method: str, params: dict, reply=None) -> None:
        with self._outlets_lock:
            self._route.outlet = self._outlets.pop(request_id, None)
        try:
            super()._serve_request(request_id, method, params, reply)
        finally:
            self._route.outlet = None

    def suppressed(self, request_id: Any) -> bool:
        if not super().suppressed(request_id):
            return False
        outlet = getattr(self._route, "outlet", None)
        if outlet is not None:
            outlet.finish(request_id)                        # cancelled: no response, the POST's stream may end
        return True

    def accept(self, messages: list) -> Outlet:
        """Hands the POST's messages to the server; their responses (and what they send meanwhile) fill the outlet."""
        self.last_used = time.monotonic()
        requests = {message.get("id") for message in messages
                    if isinstance(message, dict) and "method" in message and message.get("id") is not None}
        outlet = Outlet(requests)
        for message in messages:
            if not isinstance(message, dict):
                outlet.put({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}})
                continue
            if message.get("id") is not None and "method" in message:
                with self._outlets_lock:
                    self._outlets[message.get("id")] = outlet
            self.handle_message(message, reply=outlet.reply)
        return outlet

    def close(self) -> None:
        """The session ends (DELETE, idle, the server stops): its running calls are stopped and nothing waits."""
        with self._calls_lock:
            running = [request_id for request_id, state in self._calls.items() if not state.cancelled]
        for request_id in running:
            self.cancel_call(request_id, "the session ended")
        self.modern.close()
