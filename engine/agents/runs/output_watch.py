"""
A streaming watch of a background output (shell_session action='watch', like Claude Code's Monitor tool): every new
line of a background process's log, or of a file of the project, that matches the watch's pattern becomes an event
the model is told about without waiting for it.

  OutputWatch(label, path, on=, until=, timeout_s=, from_start=, returncode=, source_stopped=)
      run()          the watch itself (awaited by the background registry's watcher: one asyncio task per watch);
                     returns 0 when it ended as hoped (`until` matched, or the process ended with no `until` given),
                     1 otherwise (timeout, the process ended first, too many matches), None when stopped
      has_events()   matched lines (or the watch's end) the model has not been told yet
      note()         those as one step note:
                       [Watch] 'watch:server' (until /ready/): 1 new matching line: ready on :8000. Watch ended: the
                       until pattern matched. Full output: <path>
      take_note()    note() and marks them told
      stop()         ends it on purpose (nothing more is told)

Delivery (engine/agents/runs/background_registry.py events): during a turn of the chat the step note at the next step
boundary (engine/agents/loop/turn_notices.py), while the chat is idle a background wake with the same caps and debounce
as a finished task (engine/agents/chat/background_wake.py).

Cheap by construction: the file is read from the last offset (never again from the start; a truncated file restarts
at 0), at most READ_CHUNK bytes at a time, polled with backoff (FIRST_DELAY_S growing to MAX_DELAY_S, back to the
first delay when output arrives); a pending note keeps at most NOTE_LINES distinct lines of LINE_CHARS (identical lines
counted, lines already told counted as repeats, the rest counted), and MAX_EVENTS matches end the watch.
"""

from __future__ import annotations

import asyncio
import os
import re
import time
from collections import deque
from pathlib import Path
from typing import Callable

FIRST_DELAY_S, MAX_DELAY_S, BACKOFF = 0.2, 2.0, 1.5
READ_CHUNK = 64 * 1024              # bytes read per poll (a flood of output is read on at once, chunk by chunk)
MAX_PARTIAL = 8 * 1024              # an unfinished line kept for the next read (its tail)
MATCH_CHARS = 2000                  # the part of a line the patterns see
LINE_CHARS = 200                    # the part of a line a note shows
NOTE_LINES = 8                      # distinct lines one note shows
RECENT_LINES = 64                   # lines already told: the same line again is only counted
MAX_EVENTS = 200                    # matched lines that end the watch (a pattern too broad)
DEFAULT_TIMEOUT_S = 600
MAX_TIMEOUT_S = 3600
MAX_PATTERN_CHARS = 300
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

END_UNTIL = "the until pattern matched"
END_FLOOD = f"{MAX_EVENTS} matching lines: narrow the pattern"


def compile_pattern(text: str | None) -> re.Pattern | None:
    """The pattern of a watch (None when not given); ValueError with the reason when it is not a valid regex."""
    text = str(text or "")
    if not text:
        return None
    if len(text) > MAX_PATTERN_CHARS:
        raise ValueError(f"pattern longer than {MAX_PATTERN_CHARS} characters")
    try:
        return re.compile(text)
    except re.error as exc:
        raise ValueError(f"invalid regex {text!r}: {exc}") from None


def _size(path: Path) -> int:
    try:
        return os.stat(path).st_size
    except OSError:
        return 0


# --------------------------------------------------------------------------- #
# The watch
# --------------------------------------------------------------------------- #

class OutputWatch:
    def __init__(self, label: str, path: Path, *, on: re.Pattern | None = None, until: re.Pattern | None = None,
                 timeout_s: float = DEFAULT_TIMEOUT_S, from_start: bool = False,
                 returncode: Callable[[], int | None] | None = None,
                 source_stopped: Callable[[], bool] | None = None):
        self.label, self.path, self.on, self.until = label, Path(path), on, until
        self.timeout_s = max(1.0, min(float(timeout_s), MAX_TIMEOUT_S))
        self.offset = 0 if from_start else _size(self.path)     # a file: only what is written from now on
        self._returncode, self._source_stopped = returncode, source_stopped
        self._partial = b""
        self._pending: dict[str, int] = {}          # line shown -> times it matched since the last note
        self._more = 0                              # matched lines beyond NOTE_LINES since the last note
        self._repeats = 0                           # matched lines told in an earlier note
        self._recent: deque[str] = deque(maxlen=RECENT_LINES)
        self._fresh = False                         # new events since the last report
        self.matched = 0
        self.ended = ""                             # why it ended by itself ("" while it runs)
        self._end_pending = False
        self.stopped = False
        self._stop = asyncio.Event()
        self.on_events: Callable[[], None] | None = None     # the registry's report (set by the one who registers it)

    def describe(self) -> str:
        parts = [f"on /{self.on.pattern}/" if self.on is not None else "",
                 f"until /{self.until.pattern}/" if self.until is not None else ""]
        return ", ".join(part for part in parts if part)

    # ------------------------------------------------------------------ the loop
    async def run(self) -> int | None:
        started = time.monotonic()
        delay = FIRST_DELAY_S
        while not self._stop.is_set():
            read = self._read_new()
            self._report()
            if self.ended:
                break
            if read >= READ_CHUNK:
                await asyncio.sleep(0)              # more is waiting: read on, yielding to the loop
                continue
            code = self._returncode() if self._returncode is not None else None
            if code is not None and not read:       # the process ended and its last output was read
                if self._source_stopped is not None and self._source_stopped():
                    self.stop()                     # stopped on purpose: nothing to tell
                    break
                self._flush_partial()               # its last line may lack the newline (and match `until`)
                self._end(f"the process exited (code {code})")
                break
            if time.monotonic() - started >= self.timeout_s:
                self._end(f"timed out after {round(self.timeout_s)} s")
                break
            delay = FIRST_DELAY_S if read else min(delay * BACKOFF, MAX_DELAY_S)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass
        if self.stopped:
            return None
        return 0 if self.ended == END_UNTIL or (self.until is None and self.ended.startswith("the process")) else 1

    def stop(self) -> None:
        """Ends the watch on purpose: what was not told yet is dropped."""
        self.stopped = True
        self._pending.clear()
        self._more = self._repeats = 0
        self._end_pending = False
        self._stop.set()

    # ------------------------------------------------------------------ reading by offset
    def _read_new(self) -> int:
        size = _size(self.path)
        if size < self.offset:                      # truncated or replaced: read it from its start
            self.offset, self._partial = 0, b""
        if size == self.offset:
            return 0
        try:
            with open(self.path, "rb") as handle:
                handle.seek(self.offset)
                data = handle.read(READ_CHUNK)
        except OSError:
            return 0
        self.offset += len(data)
        *lines, rest = (self._partial + data).split(b"\n")
        self._partial = rest[-MAX_PARTIAL:]
        for raw in lines:
            self._line(raw.decode(errors="replace"))
            if self.ended:
                break
        return len(data)

    def _flush_partial(self) -> None:
        if self._partial and not self.ended:
            self._line(self._partial.decode(errors="replace"))
        self._partial = b""

    # ------------------------------------------------------------------ events
    def _line(self, text: str) -> None:
        text = text.rstrip("\r")
        if "\r" in text:                            # a progress line redrawn in place: its last state
            text = text.rsplit("\r", 1)[-1]
        text = ANSI.sub("", text).strip()
        if not text:
            return
        probe = text[:MATCH_CHARS]
        final = self.until is not None and self.until.search(probe) is not None
        if not final and (self.on is None or self.on.search(probe) is None):
            return
        self.matched += 1
        shown = text[:LINE_CHARS]
        if shown in self._pending:
            self._pending[shown] += 1
        elif shown in self._recent and not final:
            self._repeats += 1
            return                                  # already told: no new event
        elif len(self._pending) < NOTE_LINES or final:
            self._pending[shown] = 1
        else:
            self._more += 1
        self._fresh = True
        if final:
            self._end(END_UNTIL)
        elif self.matched >= MAX_EVENTS:
            self._end(END_FLOOD)

    def _end(self, reason: str) -> None:
        if self.ended:                              # only the first end counts
            return
        self.ended, self._end_pending, self._fresh = reason, True, True
        self._report()

    def _report(self) -> None:
        if self._fresh and self.on_events is not None and not self.stopped:
            self._fresh = False
            self.on_events()

    def has_events(self) -> bool:
        return not self.stopped and bool(self._pending or self._more or self._end_pending)

    def note(self) -> str:
        """The events not told yet, as one step note ("" when there are none)."""
        if not self.has_events():
            return ""
        parts = []
        lines = [f"{line} (x{count})" if count > 1 else line for line, count in self._pending.items()]
        total = sum(self._pending.values()) + self._more
        if lines:
            parts.append(f"{total} new matching line{'s' if total != 1 else ''}: {' | '.join(lines)}"
                         + (f" (+{self._more} more not shown)" if self._more else ""))
        if self._repeats:
            parts.append(f"{self._repeats} repeated line{'s' if self._repeats != 1 else ''} not shown again")
        parts.append(f"Watch ended: {self.ended}" if self._end_pending else "still watching")
        described = self.describe()
        return (f"[Watch] '{self.label}'" + (f" ({described})" if described else "") + ": " + "; ".join(parts)
                + f". Full output: {self.path}")

    def take_note(self) -> str:
        note = self.note()
        self._recent.extend(self._pending)
        self._pending.clear()
        self._more = self._repeats = 0
        self._end_pending = False
        return note
