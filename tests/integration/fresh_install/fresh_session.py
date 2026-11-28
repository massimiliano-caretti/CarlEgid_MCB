"""
The fresh-installation child's session: the settings it writes (the versioned defaults, the fake Ollama's address),
the engine it starts through create_app, the HTTP calls a new user's browser would make, and the record of every
failure (a step that fails is recorded and the next one still runs, so one run reports every broken path).
"""

from __future__ import annotations

import json
import re
import time
import traceback
from pathlib import Path

PASSWORD = "Una password lunga 2026!"
OLLAMA_LINE = re.compile(r"^(  base_url: )http://127\.0\.0\.1:11434\s*$", re.M)
SPACES_LINE = re.compile(r"^(  chat_spaces: )(?:true|false)\b", re.M)


def write_settings(root: Path, folder: Path, ollama_url: str, chat_spaces: bool) -> Path:
    """config/settings.yaml of the copied tree, unchanged but for Ollama's address (and storage.chat_spaces)."""
    text = (root / "config" / "settings.yaml").read_text(encoding="utf-8")
    text, found = OLLAMA_LINE.subn(rf"\g<1>{ollama_url}", text, count=1)
    assert found == 1, "ollama.base_url not found in config/settings.yaml"
    text, found = SPACES_LINE.subn(rf"\g<1>{'true' if chat_spaces else 'false'}", text, count=1)
    assert found == 1, "storage.chat_spaces not found in config/settings.yaml"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "settings.yaml"
    target.write_text(text, encoding="utf-8")
    return target


class Report:
    """What one phase found: failures (each with its step), notes, timings."""

    def __init__(self, phase: str):
        self.phase, self.failures, self.notes, self.steps = phase, [], [], {}
        self._started = time.monotonic()

    def check(self, condition, message: str, detail=None) -> bool:
        if not condition:
            self.failures.append(message + (f": {str(detail)[:1500]}" if detail is not None else ""))
        return bool(condition)

    def step(self, name: str, action):
        """Runs one step; an exception is a failure of that step, never the end of the phase."""
        start = time.monotonic()
        try:
            return action()
        except Exception as exc:                          # every broken path is reported
            self.failures.append(f"{name}: {type(exc).__name__}: {exc}\n{traceback.format_exc()[-2500:]}")
            return None
        finally:
            self.steps[name] = round(time.monotonic() - start, 2)

    def as_dict(self) -> dict:
        return {"failures": self.failures, "notes": self.notes, "steps": self.steps,
                "seconds": round(time.monotonic() - self._started, 1)}


class Browser:
    """The calls of the web interface, with the signed-in user's token."""

    def __init__(self, client):
        self.client, self.token = client, None

    @property
    def headers(self) -> dict:
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    def get(self, path: str, **kwargs):
        return self.client.get(path, headers=self.headers, **kwargs)

    def post(self, path: str, body: dict | None = None, **kwargs):
        return self.client.post(path, json=body or {}, headers=self.headers, **kwargs)

    def ok(self, response, what: str) -> dict:
        if response.status_code >= 400:
            raise AssertionError(f"{what}: HTTP {response.status_code} {response.text[:800]}")
        return response.json() if response.content else {}

    def chat(self, body: dict, on_event=None) -> list[dict]:
        """One turn's stream events; on_event(event) may answer a permission dialog."""
        events = []
        with self.client.stream("POST", "/api/chat", json={"language": "en", **body}, headers=self.headers) as stream:
            if stream.status_code >= 400:
                stream.read()
                raise AssertionError(f"chat: HTTP {stream.status_code} {stream.text[:800]}")
            for line in stream.iter_lines():
                if not line.startswith("data: "):
                    continue
                event = json.loads(line[6:])
                events.append(event)
                if on_event is not None:
                    on_event(event)
        return events


def errors_of(events: list[dict]) -> list[dict]:
    return [event for event in events if event.get("type") == "error"]


def conversation_of(events: list[dict]) -> str | None:
    for event in events:
        if isinstance(event.get("conversation"), dict):
            return event["conversation"].get("id")
        if event.get("conversation_id"):
            return event["conversation_id"]
    return None


def summary(events: list[dict]) -> str:
    """The turn's events in short: tools with their outcome, errors, the answer's start."""
    short = []
    for event in events:
        kind = event.get("type")
        if kind in ("tool_call", "permission_request"):
            short.append(f"{kind} {event.get('name') or event.get('tool_name')}")
        elif kind == "tool_result":
            short.append(f"tool_result {event.get('name')} ok={event.get('ok')}: {str(event.get('output'))[:400]}")
        elif kind == "error":
            short.append(f"error: {event.get('message') or event}")
        elif kind == "message_end":
            short.append(f"answer: {str((event.get('message') or {}).get('content'))[:200]}")
        elif kind not in ("token", "activity", "context_usage", "thinking"):
            short.append(str(kind))
    return " | ".join(short)[-3000:]
