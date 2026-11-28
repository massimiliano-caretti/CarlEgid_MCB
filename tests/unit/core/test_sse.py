"""The shared Server-Sent Events parser of the Python side (engine/core/sse.py) and its client copies."""

from __future__ import annotations

from pathlib import Path

import pytest

from engine.core import stream_events
from engine.core.sse import SseEvent, SseParser, events_from_lines, json_event, parse_block

ROOT = Path(__file__).resolve().parents[3]


def test_the_client_copies_are_byte_identical():
    canonical = (ROOT / "engine" / "core" / "sse.py").read_bytes()
    for copy in (ROOT / "integrations" / "cli" / "carlegid_cli" / "sse.py",
                 ROOT / "integrations" / "python-client" / "carlegid_client" / "sse.py"):
        assert copy.read_bytes() == canonical, f"{copy} differs from engine/core/sse.py: copy it again"


def test_parse_block_fields_comments_and_one_optional_space():
    assert parse_block('id: 7\nevent: done\ndata:{"a":1}\ndata:  two\n: comment') == \
        SseEvent('{"a":1}\n two', "done", "7")
    assert parse_block(": only a comment") == SseEvent(None)
    assert parse_block("data") == SseEvent("")


@pytest.mark.parametrize("end", ["\n", "\r\n", "\r"])
def test_parser_reassembles_events_cut_anywhere(end):
    text = f"data: a{end}{end}: keep-alive{end}{end}event: x{end}data: b{end}data: c{end}{end}data: d"
    for size in range(1, len(text) + 1):
        parser = SseParser()
        events = [event for i in range(0, len(text), size) for event in parser.feed(text[i:i + size])]
        events += parser.finish()
        assert [(e.data, e.event) for e in events] == [("a", ""), ("b\nc", "x"), ("d", "")], (end, size)
        assert parser.finish() == []


def test_events_from_lines_reads_a_response_line_by_line():
    lines = [b'data: {"type":"token",\r\n', b'data: "text":"a"}\r\n', b"\r\n", b": ping\n", b"\n",
             b"event: end\n", b'data: {"type":"done"}']
    events = list(events_from_lines(lines))
    assert events == [SseEvent('{"type":"token",\n"text":"a"}'), SseEvent('{"type":"done"}', "end")]
    assert [json_event(e) for e in events] == [{"type": "token", "text": "a"}, {"type": "done"}]


def test_json_event_only_objects():
    assert json_event(SseEvent("not json")) is None
    assert json_event(SseEvent("[1, 2]")) is None
    assert json_event(SseEvent(None)) is None


def test_from_sse_is_the_inverse_of_to_sse():
    event = stream_events.StreamEvent("token", {"text": "data: é\n\nx"})
    assert stream_events.from_sse(event.to_sse()) == {"type": "token", "text": "data: é\n\nx"}
    with pytest.raises(ValueError):
        stream_events.from_sse(": comment\n\n")
