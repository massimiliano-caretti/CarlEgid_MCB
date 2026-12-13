"""
The artifact as the model writes it (docs/ARTIFACTS.md §7 "Live preview"): the text of artifact_publish's `content`
read out of the call's arguments WHILE they stream, so the panel beside the chat can build the preview up live.

Where the arguments come from, as fragments of raw JSON:
  - a backend that streams tool calls (llama-server, vLLM, an OpenAI-compatible or Anthropic endpoint): the chunks
    carry message["tool_call_delta"] = [{"index", "name", "arguments"}] (engine/llm/backends/llamacpp/openai_bridge.py,
    openai_compatible/anthropic_wire.py); Ollama streams nothing of a call, so the panel keeps its timer there;
  - a call the model writes as text (<tool_call>{"name": "artifact_publish", "arguments": {...}}), held back from the
    chat by the text-call mask (engine/agents/loop/text_call_mask.py): the held text is scanned the same way.

    scanner = ArgumentScanner(); delta = scanner.feed(fragment)      # the decoded text of "content" added by it
    relay = DraftRelay(); events = relay.native(deltas) | relay.text(piece); events += relay.flush()

The scanner reads each character once (no re-parse of the growing arguments: linear in the call's length), decodes
the JSON escapes of the value (also a \\uXXXX or a surrogate pair cut between two fragments) and keeps the short values
of "kind", "path" and "name" it meets. Only the FIRST "content" string is followed (artifact_publish's own, or the
first file's). The relay coalesces the deltas into "artifact_draft" events (at most one per MIN_INTERVAL_S unless
MIN_CHARS are waiting) carrying {"text", "at"}: "at" is where the text goes in the draft, so a client that missed a
part (a reconnection) sees the gap and waits for the published artifact instead of drawing a broken page.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from engine.core.stream_events import StreamEvent

TOOL = "artifact_publish"
MAX_DRAFT_CHARS = 400_000            # past this the draft stops growing (the panel shows the published artifact)
MIN_INTERVAL_S = 0.08                # between two events, unless MIN_CHARS are waiting
MIN_CHARS = 2048
MAX_KEY_CHARS = 64
MAX_SHORT_VALUE = 200
SHORT_KEYS = frozenset({"kind", "path", "name", "title"})
ESCAPES = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}


class ArgumentScanner:
    """Incremental reader of one call's JSON arguments: feed(fragment) -> the decoded "content" text it added."""

    def __init__(self) -> None:
        self.in_string = False
        self.role = ""              # inside a string: "key" | "content" | a SHORT_KEYS name | "skip"
        self.buffer: list[str] = []
        self.escape = ""            # an escape being read: "\\", "\\u12"...
        self.high = 0               # a high surrogate waiting for its low half
        self.last_key: str | None = None
        self.after_colon = False    # the next string is the value of last_key
        self.content_done = False
        self.content_seen = False
        self.values: dict[str, str] = {}
        self.size = 0

    def feed(self, fragment: str) -> str:
        out: list[str] = []
        for char in fragment:
            if self.in_string:
                self._string_char(char, out)
            elif char == '"':
                self._open_string()
            elif char == ":":
                self.after_colon = self.last_key is not None
            elif not char.isspace():
                self.after_colon = False
                if char in ",{[}]":
                    self.last_key = None
        return "".join(out)

    def _open_string(self) -> None:
        self.in_string, self.buffer, self.escape = True, [], ""
        if self.after_colon and self.last_key == "content" and not self.content_seen:
            self.role, self.content_seen = "content", True
        elif self.after_colon and self.last_key in SHORT_KEYS and self.last_key not in self.values:
            self.role = self.last_key
        elif self.after_colon:
            self.role = "skip"       # another key's value: read past it
        else:
            self.role = "key"
        self.after_colon = False

    def _string_char(self, char: str, out: list[str]) -> None:
        if self.escape:
            self.escape += char
            if self.escape[1] == "u":
                if len(self.escape) < 6:
                    return
                try:
                    code = int(self.escape[2:], 16)
                except ValueError:
                    code = 0xFFFD
                self.escape = ""
                self._emit_code(code, out)
                return
            decoded = ESCAPES.get(char, char)
            self.escape = ""
            self._emit(decoded, out)
            return
        if char == "\\":
            self.escape = "\\"
            return
        if char == '"':
            self._close_string()
            return
        self._emit(char, out)

    def _emit_code(self, code: int, out: list[str]) -> None:
        if 0xD800 <= code <= 0xDBFF:            # the first half of a pair: wait for the second
            if self.high:
                self._emit("�", out)
            self.high = code
            return
        if 0xDC00 <= code <= 0xDFFF and self.high:
            code, self.high = 0x10000 + ((self.high - 0xD800) << 10) + (code - 0xDC00), 0
            self._emit(chr(code), out)
            return
        if self.high:
            self.high = 0
            self._emit("�", out)
        self._emit(chr(code) if not 0xDC00 <= code <= 0xDFFF else "�", out)

    def _emit(self, text: str, out: list[str]) -> None:
        if self.high and self.role == "content":
            self.high = 0
            text = "�" + text
        if self.role == "content":
            if self.size < MAX_DRAFT_CHARS:
                piece = text[:MAX_DRAFT_CHARS - self.size]
                self.size += len(piece)
                out.append(piece)
        elif self.role == "key":
            if len(self.buffer) < MAX_KEY_CHARS:
                self.buffer.append(text)
        elif self.role in SHORT_KEYS and len(self.buffer) < MAX_SHORT_VALUE:
            self.buffer.append(text)

    def _close_string(self) -> None:
        role = self.role
        self.in_string, self.role = False, ""
        if role == "key":
            self.last_key = "".join(self.buffer) if len(self.buffer) < MAX_KEY_CHARS else None
            return
        self.last_key = None
        if role == "content":
            self.content_done = True
        elif role in SHORT_KEYS:
            self.values[role] = "".join(self.buffer).strip()
        self.buffer = []


class DraftRelay:
    """The "artifact_draft" events of one model call (see the module doc)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, min_interval: float = MIN_INTERVAL_S,
                 min_chars: int = MIN_CHARS):
        self._clock, self._min_interval, self._min_chars = clock, min_interval, min_chars
        self._native: dict[int, ArgumentScanner] = {}
        self._names: dict[int, str] = {}
        self._chosen: int | None = None        # the native call whose content is followed
        self._text = ArgumentScanner()          # the held text of a call written as text
        self._text_held: list[str] = []         # its deltas while its name is not known yet
        self._from_text = False
        self._pending: list[str] = []
        self._sent = 0                          # characters sent so far ("at" of the next event)
        self._last = float("-inf")
        self._scanner: ArgumentScanner | None = None
        self._completed = False                 # the event saying the content is whole was sent

    @property
    def active(self) -> bool:
        return self._scanner is not None

    def native(self, deltas: Any) -> list[StreamEvent]:
        """The fragments of streamed tool calls: [{"index", "name", "arguments"}]."""
        if self._from_text or not isinstance(deltas, list):
            return []
        for delta in deltas:
            if not isinstance(delta, dict):
                continue
            index = delta.get("index") if isinstance(delta.get("index"), int) else 0
            if isinstance(delta.get("name"), str) and delta["name"]:
                self._names[index] = delta["name"]
            fragment = delta.get("arguments")
            if not isinstance(fragment, str) or not fragment:
                continue
            if self._chosen is not None and index != self._chosen:
                continue
            scanner = self._native.setdefault(index, ArgumentScanner())
            text = scanner.feed(fragment)
            if self._names.get(index) != TOOL:
                continue
            if self._chosen is None and scanner.content_seen:
                self._chosen, self._scanner = index, scanner
            if text and self._chosen == index:
                self._pending.append(text)
        return self._ready()

    def text(self, piece: Any) -> list[StreamEvent]:
        """A piece of the answer held back as a call written in the text."""
        if self._chosen is not None or not isinstance(piece, str) or not piece:
            return []
        added = self._text.feed(piece)
        name = self._text.values.get("name")
        if name is not None and name != TOOL:
            self._text_held.clear()
            return []
        if added:
            self._text_held.append(added)
        if name == TOOL and self._text.content_seen:
            self._from_text, self._scanner = True, self._text
            self._pending.extend(self._text_held)
            self._text_held.clear()
        return self._ready()

    def flush(self) -> list[StreamEvent]:
        """The text still waiting (the end of the model call)."""
        done = self._scanner is not None and self._scanner.content_done and not self._completed
        return self._event() if self._pending or done else []

    def _ready(self) -> list[StreamEvent]:
        if self._scanner is not None and self._scanner.content_done and not self._completed:
            return self._event()                # the content is whole: said at once
        if not self._pending:
            return []
        waiting = sum(len(part) for part in self._pending)
        if waiting < self._min_chars and self._clock() - self._last < self._min_interval:
            return []
        return self._event()

    def _event(self) -> list[StreamEvent]:
        text = "".join(self._pending)
        self._pending.clear()
        scanner = self._scanner
        values = scanner.values if scanner is not None else {}
        data: dict[str, Any] = {"text": text, "at": self._sent}
        for key in ("kind", "path", "title"):
            if values.get(key):
                data[key] = values[key][:MAX_SHORT_VALUE]
        if scanner is not None and scanner.content_done:
            data["complete"] = self._completed = True
        self._sent += len(text)
        self._last = self._clock()
        return [StreamEvent("artifact_draft", data)]


__all__ = ["ArgumentScanner", "DraftRelay", "MAX_DRAFT_CHARS", "TOOL"]
