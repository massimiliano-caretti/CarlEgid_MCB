"""
carlegid_client against a fake engine (a small HTTP server on 127.0.0.1): JSON routes, the token header, errors,
a streamed turn with a permission request answered by the callback (and denied without one).
"""

from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from carlegid_client import CarlEgidClient, CarlEgidError  # noqa: E402


class FakeEngine(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.requests: list[tuple[str, str, dict | None, str]] = []
        self.decisions: dict[str, str] = {}
        self.decided = threading.Event()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"


class Handler(BaseHTTPRequestHandler):
    server: FakeEngine

    def log_message(self, *args):
        pass

    def _json(self, data, status=200):
        raw = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(length)) if length else None

    def do_GET(self):
        self.server.requests.append(("GET", self.path, None, self.headers.get("Authorization") or ""))
        if self.path == "/api/health":
            return self._json({"engine": "ok", "ollama": True})
        if self.path == "/api/conversations?project_id=p%201":
            return self._json([{"id": "c1"}])
        self._json({"detail": "Conversation not found"}, 404)

    def do_POST(self):
        body = self._body()
        self.server.requests.append(("POST", self.path, body, self.headers.get("Authorization") or ""))
        if self.path.startswith("/api/permissions/"):
            self.server.decisions[self.path.rsplit("/", 1)[1]] = body["decision"]
            self.server.decided.set()
            return self._json({"ok": True})
        if self.path == "/api/loops/command":
            return self._json({"message": "Loop started", "loop": {"every_seconds": 120}})
        if self.path == "/api/chat":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()

            def send(event):
                self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
                self.wfile.flush()
            send({"type": "conversation", "conversation": {"id": "c9"}})
            send({"type": "message_start", "message_id": "m1"})
            send({"type": "permission_request", "request_id": "r1", "tool": "run_shell", "summary": "Run ls"})
            self.server.decided.wait(5)                      # the engine waits for the decision
            send({"type": "token", "text": "Hello "})
            send({"type": "token", "text": "there"})
            send({"type": "done"})
            return None
        self._json({"detail": "nope"}, 400)


@pytest.fixture()
def engine():
    server = FakeEngine()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()


def test_json_routes_and_token(engine):
    client = CarlEgidClient(engine.url, token="secret-token")
    assert client.health()["engine"] == "ok"
    assert client.conversations("p 1") == [{"id": "c1"}]
    assert engine.requests[0][3] == "Bearer secret-token"
    assert client.loop("c1", "2m check until done")["loop"]["every_seconds"] == 120


def test_errors_carry_the_engine_detail(engine):
    client = CarlEgidClient(engine.url)
    with pytest.raises(CarlEgidError) as caught:
        client.conversation("missing")
    assert caught.value.status == 404 and caught.value.detail == "Conversation not found"
    with pytest.raises(CarlEgidError) as unreachable:
        CarlEgidClient("http://127.0.0.1:9", timeout=2).health()
    assert unreachable.value.status == 0
    with pytest.raises(ValueError):
        CarlEgidClient("ftp://example.com")
    with pytest.raises(ValueError):
        client.resolve_permission("r1", "yes please")


def test_ask_answers_permissions_with_the_callback(engine):
    client = CarlEgidClient(engine.url)
    seen = []
    answer = client.ask("hi", on_permission=lambda event: seen.append(event["summary"]) or "allow_once")
    assert answer.text == "Hello there" and answer.conversation_id == "c9" and not answer.denied
    assert engine.decisions == {"r1": "allow_once"} and seen == ["Run ls"]
    chat = next(body for method, path, body, _ in engine.requests if path == "/api/chat")
    assert chat["message"] == "hi" and chat["computer_access"] is False


def test_without_a_callback_permissions_are_denied(engine):
    answer = CarlEgidClient(engine.url).ask("hi")
    assert engine.decisions == {"r1": "deny"} and answer.denied == ["run_shell"]


def test_an_unknown_decision_is_a_denial(engine):
    CarlEgidClient(engine.url).ask("hi", on_permission=lambda event: "sure")
    assert engine.decisions == {"r1": "deny"}


def test_a_failing_callback_denies_the_request_at_once_and_raises(engine):
    def broken(event):
        raise RuntimeError("callback bug")

    with pytest.raises(RuntimeError, match="callback bug"):
        CarlEgidClient(engine.url).ask("hi", on_permission=broken)
    assert engine.decisions == {"r1": "deny"}                # the engine is not left waiting for its timeout
