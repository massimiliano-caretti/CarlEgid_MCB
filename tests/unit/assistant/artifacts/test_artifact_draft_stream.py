"""
The artifact's live preview, engine side (engine/assistant/artifacts/draft_stream.py, engine/agents/loop/
artifact_draft.py, the backends' tool_call_delta): the content of artifact_publish read out of its arguments while
they stream, coalesced into "artifact_draft" events with their offsets; no GPU, no model.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from engine.agents.loop import artifact_draft
from engine.assistant.artifacts.draft_stream import MAX_DRAFT_CHARS, ArgumentScanner, DraftRelay
from engine.core import stream_event_types
from engine.llm.backends.llamacpp.openai_bridge import StreamMapper
from engine.llm.backends.openai_compatible import anthropic_wire


def pieces(text: str, size: int) -> list[str]:
    return [text[index:index + size] for index in range(0, len(text), size)]


def scan(arguments: dict, size: int) -> tuple[str, ArgumentScanner]:
    scanner = ArgumentScanner()
    out = "".join(scanner.feed(piece) for piece in pieces(json.dumps(arguments), size))
    return out, scanner


def test_the_content_is_decoded_whatever_the_fragment_size():
    content = '<!doctype html>\n<h1 class="t">Ciao "mondo"</h1>\t\\ é 😀   </script>'
    arguments = {"title": "Saluto", "kind": "page", "content": content, "description": "content: no"}
    for size in (1, 2, 3, 5, 7, 64, 10_000):
        text, scanner = scan(arguments, size)
        assert text == content, size
        assert scanner.content_done and scanner.values["kind"] == "page" and scanner.values["title"] == "Saluto"
    ascii_only = json.dumps(arguments, ensure_ascii=True)          # \uXXXX escapes and a surrogate pair, cut anywhere
    for size in (1, 2, 3, 4, 5):
        scanner = ArgumentScanner()
        assert "".join(scanner.feed(piece) for piece in pieces(ascii_only, size)) == content


def test_only_the_first_content_is_followed_and_other_values_are_skipped():
    arguments = {"files": [{"path": "index.html", "content": "<p>one</p>"}, {"path": "b.css", "content": "p{}"}],
                 "label": "the \"content\": trap", "edits": [{"old": "content", "new": "x"}], "kind": "page"}
    text, scanner = scan(arguments, 3)
    assert text == "<p>one</p>"
    assert scanner.values["path"] == "index.html" and scanner.values["kind"] == "page"
    no_content, other = scan({"edits": [{"old": "a", "new": "b"}], "artifact_id": "x"}, 4)
    assert no_content == "" and not other.content_seen


def test_the_draft_is_capped():
    text, scanner = scan({"content": "x" * (MAX_DRAFT_CHARS + 50)}, 4096)
    assert len(text) == MAX_DRAFT_CHARS and scanner.content_done


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_native_deltas_are_coalesced_with_their_offsets():
    clock = Clock()
    relay = DraftRelay(clock=clock, min_interval=0.1, min_chars=1000)
    content = "<html><body>" + "<p>row</p>" * 30 + "</body></html>"
    raw = json.dumps({"kind": "page", "title": "T", "content": content})
    events = []
    for number, piece in enumerate(pieces(raw, 9)):
        clock.now = number * 0.02
        events += relay.native([{"index": 0, "name": "artifact_publish", "arguments": piece}])
    events += relay.flush()
    assert all(event.type == "artifact_draft" for event in events)
    assert 3 <= len(events) < len(pieces(raw, 9)) / 2                   # coalesced, but live
    assert "".join(event.data["text"] for event in events) == content
    offset = 0
    for event in events:
        assert event.data["at"] == offset
        offset += len(event.data["text"])
    assert events[0].data["kind"] == "page" and events[-1].data.get("complete") is True
    assert sum(1 for event in events if event.data.get("complete")) == 1


def test_another_tool_or_a_second_call_is_never_relayed():
    relay = DraftRelay(min_interval=0, min_chars=1)
    other = json.dumps({"path": "a.py", "content": "print(1)"})
    assert relay.native([{"index": 0, "name": "write_file", "arguments": other}]) == []
    first = relay.native([{"index": 1, "name": "artifact_publish", "arguments": '{"content": "<p>a'}])
    second = relay.native([{"index": 2, "name": "artifact_publish", "arguments": '{"content": "<p>b'}])
    assert [event.data["text"] for event in first] == ["<p>a"] and second == []
    assert relay.native("not a list") == [] and relay.native([None, {"index": 1}]) == []


def test_a_call_written_as_text_is_relayed_once_its_name_is_known():
    relay = DraftRelay(min_interval=0, min_chars=1)
    held = '<tool_call>\n{"name": "artifact_publish", "arguments": {"kind": "svg", "content": "<svg><circle r=\\"4\\"/></svg>"}}'
    events = [event for piece in pieces(held, 6) for event in relay.text(piece)] + relay.flush()
    assert "".join(event.data["text"] for event in events) == '<svg><circle r="4"/></svg>'
    assert events[-1].data["kind"] == "svg"
    quiet = DraftRelay(min_interval=0, min_chars=1)
    other = '<tool_call>{"name": "write_file", "arguments": {"content": "secret"}}'
    assert [event for piece in pieces(other, 5) for event in quiet.text(piece)] + quiet.flush() == []


def test_the_backends_pass_the_fragments_on_and_keep_the_whole_call():
    mapper = StreamMapper("m")
    chunks = []
    deltas = [{"index": 0, "id": "c", "function": {"name": "artifact_publish", "arguments": ""}},
              {"index": 0, "function": {"arguments": '{"content": "<p>'}}, {"index": 0, "function": {"arguments": 'hi</p>"}'}}]
    for delta in deltas:
        chunks += mapper.feed({"choices": [{"delta": {"tool_calls": [delta]}}]})
    assert [chunk["message"]["tool_call_delta"][0]["arguments"] for chunk in chunks] == ['{"content": "<p>', 'hi</p>"}']
    assert all(chunk["message"]["content"] == "" and chunk["message"]["tool_call_delta"][0]["name"] == "artifact_publish"
               for chunk in chunks)
    final = mapper.final()
    assert final["message"]["tool_calls"][0]["function"]["arguments"] == {"content": "<p>hi</p>"}
    plain = StreamMapper("m").feed({"choices": [{"delta": {"content": "Hello"}}]})
    assert plain == [{"model": "m", "message": {"role": "assistant", "content": "Hello"}, "done": False}]
    claude = anthropic_wire.StreamMapper("m", {"artifact_publish": "artifact_publish"})
    claude.feed({"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "name": "artifact_publish"}})
    out = claude.feed({"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '{"content": "x'}})
    assert out[0]["message"]["tool_call_delta"] == [{"index": 1, "arguments": '{"content": "x', "name": "artifact_publish"}]


class FakeLoop:
    def __init__(self, tools=("artifact_publish",), stream=True, live=True):
        self._config = SimpleNamespace(stream_to_user=stream)
        self._tools = {name: object() for name in tools}
        self._services = SimpleNamespace(settings=SimpleNamespace(interface=SimpleNamespace(artifact_live_preview=live)))
        self.sent = []
        self._ctx = SimpleNamespace(emit=self._emit)

    async def _emit(self, event):
        self.sent.append(event)


def test_the_loop_relays_only_the_chat_main_call_with_artifact_publish_and_the_setting_on():
    assert artifact_draft.relay_for(FakeLoop(tools=("read_file",))) is None
    assert artifact_draft.relay_for(FakeLoop(stream=False)) is None
    assert artifact_draft.relay_for(FakeLoop(live=False)) is None
    loop = FakeLoop()
    relay = artifact_draft.relay_for(loop)
    assert relay is not None

    async def run():
        await artifact_draft.relay_chunk(loop, relay, {"content": "", "tool_call_delta": [
            {"index": 0, "name": "artifact_publish", "arguments": '{"kind": "document", "content": "# Ti'}]}, False)
        await artifact_draft.relay_chunk(loop, relay, {"content": "prose"}, False)        # not held: never scanned
        await artifact_draft.relay_end(loop, relay)
        await artifact_draft.relay_end(loop, None)
    asyncio.run(run())
    assert "".join(event.data["text"] for event in loop.sent) == "# Ti"
    assert loop.sent[0].data["kind"] == "document"


def test_the_event_is_registered():
    spec = stream_event_types.EVENTS["artifact_draft"]
    assert spec.streams == ("chat",) and spec.replay == stream_event_types.KEPT
