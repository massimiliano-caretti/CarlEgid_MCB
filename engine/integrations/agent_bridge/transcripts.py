"""
Reading the agents' JSONL transcripts cheaply: from the end backwards (the newest entries, the latest title) and from
the start forwards, both bounded in bytes, a line above MAX_LINE_BYTES (an image, a huge tool output) skipped unparsed.
Every text that leaves this package goes through the secret masking (engine/domains/computing/sysadmin/redact.py).
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

BLOCK = 256 * 1024
MAX_LINE_BYTES = 4 * 1024 * 1024
# The mark at the start of every message the bridge sends: the receiving agent knows where it comes from, and the
# bridge counts its own messages in a row (the relay streak guard, send.py)
BRIDGE_MARK = "[CarlEgid bridge"


@dataclass
class Chat:
    """One chat of an agent, as the listing shows it."""
    agent: str                          # "claude" | "codex"
    id: str                             # Claude's session uuid / Codex's thread id
    title: str
    path: Path
    cwd: str = ""                       # the folder the chat works in ("" = unknown)
    updated: float = 0.0                # epoch seconds of the last entry (the file's modification time otherwise)
    size: int = 0
    open: bool = False                  # open in a window (VS Code, a terminal): never written into
    state: str = ""                     # "idle" / "busy" when the agent says it, else ""
    extra: dict[str, Any] = field(default_factory=dict)

    def row(self) -> dict[str, Any]:
        return {"agent": self.agent, "id": self.id, "title": self.title, "cwd": self.cwd, "updated": iso(self.updated),
                "size_mb": round(self.size / 2 ** 20, 1), "open": self.open, "state": self.state}


@dataclass
class Message:
    role: str                           # "user" | "assistant"
    text: str
    at: float = 0.0

    @property
    def from_bridge(self) -> bool:
        return self.role == "user" and self.text.lstrip().startswith(BRIDGE_MARK)


def iso(stamp: float) -> str:
    if not stamp:
        return ""
    return datetime.fromtimestamp(stamp, timezone.utc).astimezone().isoformat(timespec="minutes")


def epoch(value: Any) -> float:
    """An ISO-8601 instant or epoch (milli)seconds as epoch seconds; 0 when unreadable."""
    try:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value) / 1000 if value > 1e11 else float(value)
        moment = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        return (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).timestamp()
    except (TypeError, ValueError, OverflowError):
        return 0.0


def masked(text: str) -> str:
    from engine.domains.computing.sysadmin.redact import redact_text

    return redact_text(text)


def cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit].rstrip() + "\n[... cut]"


def one_line(text: str, limit: int = 80) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


# --------------------------------------------------------------------------- #
# Lines
# --------------------------------------------------------------------------- #

def lines_backward(path: Path, budget: int, start: int = 0) -> Iterator[bytes]:
    """
    The non-empty lines of the file from the last one backwards, reading at most `budget` bytes and never before the
    offset `start`; a line longer than MAX_LINE_BYTES is skipped (its bytes still count). The first line yielded may
    be one being written (no final newline): json.loads refuses it and the callers skip it.
    """
    with path.open("rb") as handle:
        position = handle.seek(0, os.SEEK_END)
        carry, dropping, spent = b"", False, 0
        while position > start and spent < budget:
            size = min(BLOCK, position - start)
            position -= size
            handle.seek(position)
            parts = (handle.read(size) + carry).split(b"\n")
            spent += size
            if dropping:                        # the end of this block belongs to the oversized line
                if len(parts) == 1:
                    continue
                parts, dropping = parts[:-1], False
            carry = parts[0]
            for line in reversed(parts[1:]):
                if line.strip():
                    yield line
            if len(carry) > MAX_LINE_BYTES:
                carry, dropping = b"", True
        if position <= start and carry.strip() and not dropping:
            yield carry


def lines_forward(path: Path, budget: int, start: int = 0) -> Iterator[tuple[int, bytes]]:
    """(the offset after the line, the line) of the complete lines from `start`, at most `budget` bytes read."""
    with path.open("rb") as handle:
        handle.seek(start)
        offset, end = start, start + budget
        while offset < end:
            line = handle.readline(MAX_LINE_BYTES + 1)
            if not line or not line.endswith(b"\n"):
                if len(line) <= MAX_LINE_BYTES:
                    return                      # the end of the file, or a line still being written
                while line and not line.endswith(b"\n"):      # oversized: skipped to its end
                    offset += len(line)
                    line = handle.readline(BLOCK)
                offset += len(line)
                continue
            offset += len(line)
            yield offset, line


def entry(line: bytes) -> dict | None:
    try:
        value = json.loads(line)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


# --------------------------------------------------------------------------- #
# A small per-file memory: the listing reads a changed file only
# --------------------------------------------------------------------------- #

class FileMemory:
    """{path: (size, mtime_ns, value)}: value is recomputed only when the file changed; bounded."""

    def __init__(self, limit: int = 5000):
        self._items: dict[str, tuple[int, int, Any]] = {}
        self._limit = limit

    def get(self, path: Path, stat: os.stat_result) -> tuple[Any, int] | None:
        """(the value, its size) when known; the caller compares the size to read only what was appended."""
        known = self._items.get(str(path))
        if known is None:
            return None
        if known[0] == stat.st_size and known[1] == stat.st_mtime_ns:
            return known[2], -1                 # unchanged
        return known[2], known[0]

    def put(self, path: Path, stat: os.stat_result, value: Any) -> None:
        if len(self._items) >= self._limit:
            self._items.pop(next(iter(self._items)))
        self._items[str(path)] = (stat.st_size, stat.st_mtime_ns, value)
