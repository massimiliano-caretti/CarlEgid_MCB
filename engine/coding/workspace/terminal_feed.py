"""
The chat terminal as the person sees it (the shared terminal panel of the web interface, T44): what the persistent
shell printed, the background processes' logs read from an offset, the local addresses a development server printed,
and the commands the person typed themselves, handed to the agent once as a step note.

  TerminalTranscript   bounded ring of the bytes the chat's persistent shell printed (commands of the agent and of the
                       person, their output, their exit code). Offsets count every byte ever written, so a reader that
                       fell behind learns how much it missed and gets the newest TRANSCRIPT_BYTES only.
  LiveEcho             copies a command's output into the transcript while it runs, holding back the last bytes that
                       could be the start of the shell's end marker (never shown)
  read_log(path, offset, limit)   new bytes of a background process's log (never more than `limit`, the newest)
  local_urls(text)     http://localhost:PORT / 127.0.0.1 / [::1] / 0.0.0.0 addresses printed in a log (the "Preview"
                       button of the panel); never another host
  UserRun / user_run_note   a command the person ran from the panel, as the agent's next step note:
                       [Terminal] the user ran: npm test (exit 1, last lines: ...)

The bytes stay raw (ANSI colour codes included): the interface turns them into text spans, never into HTML.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from pathlib import Path

TRANSCRIPT_BYTES = 256 * 1024        # what the panel can scroll back through for the persistent shell
CHUNK_BYTES = 16 * 1024              # one output event of the stream (a reader catches up in several)
BACKLOG_BYTES = 32 * 1024            # what a reader that opens the panel gets first of a long log
MAX_USER_RUNS = 8                    # notes kept for the agent; older ones are dropped (the newest matter)
NOTE_LINES = 6
NOTE_LINE_CHARS = 200
NOTE_COMMAND_CHARS = 300
MAX_URLS = 4

# A local address: the host is this computer, the port optional, the path up to a space or a quote
LOCAL_URL = re.compile(r"\bhttps?://(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\])(?::\d{1,5})?(?![\w-]|\.\w)(?:/[^\s\"'<>`)\]]*)?",
                       re.IGNORECASE)
ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")


# --------------------------------------------------------------------------- #
# Transcript of the persistent shell
# --------------------------------------------------------------------------- #

class TerminalTranscript:
    """Bounded byte ring; `end` is the offset after the last byte ever written."""

    def __init__(self, limit: int = TRANSCRIPT_BYTES):
        self.limit = limit
        self.data = bytearray()
        self.end = 0

    @property
    def start(self) -> int:
        """Offset of the oldest byte still kept."""
        return self.end - len(self.data)

    def append(self, data: bytes) -> None:
        if not data:
            return
        self.data += data
        self.end += len(data)
        if len(self.data) > self.limit:
            del self.data[:len(self.data) - self.limit]

    def read(self, offset: int, limit: int = CHUNK_BYTES) -> tuple[bytes, int, int]:
        """(bytes from `offset`, the offset after them, bytes missed because they were dropped from the ring)."""
        offset = max(0, min(offset, self.end))
        missed = max(0, self.start - offset)
        offset = max(offset, self.start)
        index = offset - self.start
        chunk = bytes(self.data[index:index + limit])
        return chunk, offset + len(chunk), missed


class LiveEcho:
    """Copies a command's output into the transcript, holding back `hold` bytes (a possible end-marker prefix)."""

    def __init__(self, transcript: TerminalTranscript | None, hold: int):
        self.transcript, self.hold, self.held = transcript, hold, b""

    def feed(self, data: bytes) -> None:
        if self.transcript is None or not data:
            return
        data = self.held + data
        cut = max(0, len(data) - self.hold)
        self.transcript.append(data[:cut])
        self.held = data[cut:]

    def end(self, drop: int = 0) -> None:
        """The output ended; its last `drop` bytes were the start of the marker, not output."""
        if self.transcript is not None:
            self.transcript.append(self.held[:max(0, len(self.held) - drop)])
        self.held = b""


def command_header(command: str, by_user: bool) -> bytes:
    """The line the transcript shows before a command (who typed it, then the command)."""
    who = "you" if by_user else "agent"
    return f"\n\x1b[2m[{who}]\x1b[0m $ {command}\n".encode(errors="replace")


def exit_footer(code: int | None) -> bytes:
    text = "[timed out: terminal closed]" if code is None else f"[exit {code}]"
    return f"\n\x1b[2m{text}\x1b[0m\n".encode()


# --------------------------------------------------------------------------- #
# Background logs and local addresses
# --------------------------------------------------------------------------- #

def read_log(path: Path | str, offset: int, limit: int = CHUNK_BYTES, backlog: int = BACKLOG_BYTES) -> tuple[bytes, int, int]:
    """
    (new bytes of a log from `offset`, the offset after them, bytes skipped). A negative offset is a first read: only
    the last `backlog` bytes. A log shorter than `offset` was rewritten (the process was started again): from 0.
    """
    try:
        with open(path, "rb") as handle:
            size = handle.seek(0, 2)
            if offset < 0:
                offset = max(0, size - backlog)
                skipped = offset
            else:
                offset = 0 if offset > size else offset
                skipped = 0
            handle.seek(offset)
            data = handle.read(limit)
    except OSError:
        return b"", max(offset, 0), 0
    return data, offset + len(data), skipped


def local_urls(text: str) -> list[str]:
    """The local addresses printed in `text`, first seen first (0.0.0.0 shown as localhost), at most MAX_URLS."""
    found: list[str] = []
    for match in LOCAL_URL.finditer(ANSI.sub("", text or "")):
        url = match.group(0).rstrip(".,;:")
        url = re.sub(r"//0\.0\.0\.0", "//localhost", url, flags=re.IGNORECASE)
        if url not in found:
            found.append(url)
        if len(found) >= MAX_URLS:
            break
    return found


def log_urls(path: Path | str, window: int = BACKLOG_BYTES) -> list[str]:
    """Local addresses in the head and the tail of a log (a server prints its address once, near the start)."""
    try:
        with open(path, "rb") as handle:
            head = handle.read(window)
            size = handle.seek(0, 2)
            handle.seek(max(len(head), size - window))
            tail = handle.read()
    except OSError:
        return []
    return local_urls((head + tail).decode(errors="replace"))


# --------------------------------------------------------------------------- #
# Commands the person ran, for the agent
# --------------------------------------------------------------------------- #

@dataclass
class UserRun:
    command: str
    exit_code: int | None
    output: str
    cwd: str = ""
    at: float = field(default_factory=time.time)


def user_run_note(run: UserRun) -> str:
    """The agent's step note for one command the person ran in the shared terminal."""
    command = " ".join(run.command.split())
    command = command if len(command) <= NOTE_COMMAND_CHARS else command[:NOTE_COMMAND_CHARS - 3] + "..."
    lines = [line.strip()[:NOTE_LINE_CHARS] for line in ANSI.sub("", run.output or "").splitlines() if line.strip()]
    lines = lines[-NOTE_LINES:]
    code = "timed out" if run.exit_code is None else f"exit {run.exit_code}"
    tail = f", last lines: {' | '.join(lines)}" if lines else ", no output"
    folder = f" in {run.cwd}" if run.cwd else ""
    return f"[Terminal] the user ran: {command}{folder} ({code}{tail})"
