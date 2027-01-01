"""
An in-memory engine transport for the clients' tests: the CLI's EngineClient with its HTTP layer replaced (no
server, no socket). The routes the CLI and the SDK (carlegid_sdk) use are answered in memory and every request is
recorded; `script` is the list of events a chat turn streams (between the "conversation" and "done" events).
The SDK reads it through stream(path, body), the CLI through stream_chat(body).
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT / "integrations" / "cli", ROOT / "integrations" / "python-client"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from carlegid_cli.client import EngineClient  # noqa: E402

ANSWER = [{"type": "token", "text": "The answer is 42."},
          {"type": "message_end", "message": {"id": "m1", "content": "The answer is 42."}},
          {"type": "activity", "phase": "done", "turn": {"elapsed_s": 3, "output_tokens": 12}}]
DENIED = [{"type": "permission_request", "request_id": "r1", "tool": "run_shell", "summary": "Run: git push"},
          {"type": "permission_resolved", "request_id": "r1", "decision": "deny"},
          {"type": "token", "text": "I could not push."}]
VERSION = "G:001.0027"


class InMemoryEngine(EngineClient):
    """The engine routes the clients use, answered in memory; every request recorded."""

    def __init__(self, base_url: str = "http://engine.test", token: str | None = None, timeout: float = 30.0):
        self.base_url, self.token, self.timeout = base_url, token, timeout
        self.requests: list[tuple[str, str, object]] = []
        self.chats: list[dict] = []
        self.script: list[dict] = list(ANSWER)
        self.counter = 0

    def request(self, method, path, body=None, timeout=None):
        self.requests.append((method, path, body))
        if method == "POST" and path == "/api/conversations":
            self.counter += 1
            return {"id": f"c-{self.counter}", "title": "New chat"}
        if method == "PATCH" and path.startswith("/api/conversations/"):
            return {"id": path.rsplit("/", 1)[1], **(body or {})}
        if path == "/api/health":
            return {"ok": True}
        if path == "/api/version":
            return {"version": VERSION}
        if method == "GET" and path == "/api/conversations":
            return [{"id": "c-recent"}, {"id": "c-older"}]
        if path.startswith("/api/conversations/"):
            return {"id": path.rsplit("/", 1)[1], "title": "Old chat", "messages": []}
        if path.endswith("/interrupted"):
            return {"interrupted": None}
        if path.endswith("/stop"):
            return {"stopped": True}
        return {"ok": True}

    def stream_chat(self, body, path="/api/chat"):
        self.chats.append(body)
        conversation = {"id": body.get("conversation_id") or "c-auto", "title": "x"}
        yield {"type": "conversation", "conversation": conversation}
        for event in self.script:
            yield dict(event)
        yield {"type": "done"}

    def stream(self, path, body):
        return self.stream_chat(body, path)

    def decisions(self) -> dict[str, str]:
        """The permission answers sent: {request id: decision}."""
        return {path.rsplit("/", 1)[1]: body["decision"] for method, path, body in self.requests
                if method == "POST" and path.startswith("/api/permissions/")}
