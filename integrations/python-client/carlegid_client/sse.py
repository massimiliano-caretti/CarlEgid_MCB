"""
Server-Sent Events (text/event-stream) parser of the Python side: the engine (its own turn streams read back by the
channels, the scheduler and the recipes), the command-line client and the Python client. Standard library only.

  SseParser               feed(text) -> the complete events of a stream read in chunks (cut anywhere); finish() ->
                          the last event when the stream ended without its blank line. LF, CRLF and CR line ends;
                          a CR at the very end of a chunk may be half of a CRLF and waits for the next chunk.
  parse_block(block)      the SseEvent of one block: the "data:" lines joined with "\\n" (None when there is none),
                          the last "event:" and "id:" values. Comment lines (": ...") are skipped; one space after
                          the colon is dropped, as the format says.
  events_from_lines(lines)  the events (with data) of a stream read line by line (an HTTP response: bytes or str)
  json_event(event)       the JSON object of an event's data, or None (no data, not JSON, not an object)

The copies (engine/core/sse.py, the canonical one, integrations/cli/carlegid_cli/sse.py and
integrations/python-client/carlegid_client/sse.py: the clients are installed on their own, without the engine)
must stay byte-identical: a test checks it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Iterable, Iterator


@dataclass(frozen=True)
class SseEvent:
    data: str | None
    event: str = ""
    id: str = ""


def _field(line: str) -> tuple[str, str]:
    name, colon, value = line.partition(":")
    if colon and value.startswith(" "):
        value = value[1:]
    return name, value


def parse_block(block: str) -> SseEvent:
    data: list[str] = []
    event = ident = ""
    for line in block.split("\n"):
        if not line or line.startswith(":"):
            continue
        name, value = _field(line)
        if name == "data":
            data.append(value)
        elif name == "event":
            event = value
        elif name == "id":
            ident = value
    return SseEvent("\n".join(data) if data else None, event, ident)


class SseParser:
    def __init__(self) -> None:
        self._buffer = ""

    def feed(self, text: str) -> list[SseEvent]:
        """Adds a chunk of text; returns the complete events that carry data (possibly none)."""
        buffer = self._buffer + (text or "")
        pending_cr = buffer.endswith("\r")
        buffer = (buffer[:-1] if pending_cr else buffer).replace("\r\n", "\n").replace("\r", "\n")
        *blocks, rest = buffer.split("\n\n")
        self._buffer = rest + ("\r" if pending_cr else "")
        return [event for event in map(parse_block, blocks) if event.data is not None]

    def finish(self) -> list[SseEvent]:
        """End of the stream: an event not followed by the blank line is still delivered."""
        rest, self._buffer = self._buffer.replace("\r\n", "\n").replace("\r", "\n"), ""
        event = parse_block(rest) if rest.strip() else None
        return [event] if event is not None and event.data is not None else []


def events_from_lines(lines: Iterable[bytes | str]) -> Iterator[SseEvent]:
    """The events with data of a stream read line by line (each line with or without its line end)."""
    data: list[str] = []
    event = ident = ""
    for raw in lines:
        line = (raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw).rstrip("\r\n")
        if not line:
            if data:
                yield SseEvent("\n".join(data), event, ident)
            data, event = [], ""
            continue
        if line.startswith(":"):
            continue
        name, value = _field(line)
        if name == "data":
            data.append(value)
        elif name == "event":
            event = value
        elif name == "id":
            ident = value
    if data:
        yield SseEvent("\n".join(data), event, ident)


def json_event(event: SseEvent) -> dict | None:
    if event.data is None:
        return None
    try:
        value = json.loads(event.data)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None
