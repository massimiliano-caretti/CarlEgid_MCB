"""
The live progress of a delegated run: the harness's output arrives in chunks (run_sandboxed's on_output), each
complete line is read as one event of its JSON stream (or a plain line), and a short status line ("opencode: 12
events, tool bash") reaches the chat at most once per interval, so a half-hour run never looks frozen.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Awaitable, Callable

INTERVAL_S = 2.0                        # at most one status line per interval
LINE_LIMIT = 100                        # the characters of a plain line shown


def _tool_of(event: dict) -> str:
    """The tool an event names, in the harnesses' own shapes (OpenCode's part.tool, pi's toolName, Hermes' name)."""
    part = event.get("part") if isinstance(event.get("part"), dict) else {}
    for value in (part.get("tool"), event.get("toolName"), event.get("tool"), event.get("name")):
        if isinstance(value, str) and value.strip():
            return value.strip()[:40]
    return ""


def describe(line: str) -> str:
    """One output line as a few words: the event's type and its tool, or the plain line itself ("" = nothing)."""
    text = line.strip()
    if not text:
        return ""
    if text.startswith("{"):
        try:
            event = json.loads(text)
        except ValueError:
            event = None
        if isinstance(event, dict):
            kind, tool = str(event.get("type") or "event")[:40], _tool_of(event)
            return f"{kind}, tool {tool}" if tool else kind
    return text[:LINE_LIMIT]


class ProgressTicker:
    """Feeds on raw output chunks; sends a throttled status through `send` (an async callable taking the text)."""

    def __init__(self, label: str, send: Callable[[str], Awaitable[None]], interval_s: float = INTERVAL_S,
                 clock: Callable[[], float] = time.monotonic):
        self.label, self.send, self.interval_s, self.clock = label, send, interval_s, clock
        self.events, self.last = 0, ""
        self._buffer = b""
        self._sent_at = float("-inf")
        self._tasks: set[asyncio.Task] = set()

    def feed(self, chunk: bytes) -> None:
        """Called synchronously by the process reader inside the event loop."""
        *lines, self._buffer = (self._buffer + chunk).split(b"\n")
        for raw in lines:
            words = describe(raw.decode(errors="replace"))
            if words:
                self.events += 1
                self.last = words
        now = self.clock()
        if self.events and now - self._sent_at >= self.interval_s:
            self._sent_at = now
            task = asyncio.get_running_loop().create_task(self.send(self.text()))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    def text(self) -> str:
        return f"{self.label}: {self.events} event(s), last {self.last}"

    async def close(self) -> None:
        """Waits for the status lines already sent (a failed send never fails the run)."""
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
