"""
Review r9: the /v1 "carlegid" agent text (compat_common.agent_text_events) follows the assistant messages of the
turn: a segment closed with an empty message_end (restart after a failed call) is dropped, separate messages are
separated, the saved content of each message is what the client gets.
"""

import asyncio
import json

from engine.api.compat.common import agent_text_events
from engine.core import stream_events as se


class _Runner:
    def __init__(self, events):
        self.events = events

    async def stream_turn(self, turn, detach_on_disconnect=True):
        for event in self.events:
            yield event.to_sse()


class _Permissions:
    def resolve(self, request_id, decision):
        return True


class _Services:
    permissions = _Permissions()


def _text(events) -> str:
    async def collect():
        return "".join([piece async for piece in agent_text_events(_Services(), _Runner(events), None)])
    return asyncio.run(collect())


def test_restarted_segment_is_dropped():
    events = [se.message_start("m1", "x"), se.token('{"name": "web_se'),
              se.message_end({"id": "m1", "role": "assistant", "content": ""}),            # restart: nothing saved
              se.message_start("m2", "x"), se.token("The answer"),
              se.message_end({"id": "m2", "role": "assistant", "content": "The answer"}), se.done()]
    assert _text(events) == "The answer"


def test_separate_messages_are_not_glued_together():
    events = [se.message_start("m1", "x"), se.token("Let me check."),
              se.message_end({"id": "m1", "role": "assistant", "content": "Let me check."}),
              se.tool_call("c1", "web_search", {}),
              se.message_start("m2", "x"), se.token("Found it."),
              se.message_end({"id": "m2", "role": "assistant", "content": "Found it."}), se.done()]
    assert _text(events) == "Let me check.\n> 🔧 web_search\nFound it."
    back_to_back = [se.message_start("m1", "x"), se.token("Hello"), se.message_end({"id": "m1", "content": "Hello"}),
                    se.message_start("m2", "x"), se.token("Hallo"), se.message_end({"id": "m2", "content": "Hallo"})]
    assert _text(back_to_back) == "Hello\n\nHallo"


def test_tokens_without_message_events_still_stream():
    events = [se.token("Hello "), se.token("world"), se.done()]
    assert _text(events) == "Hello world"


def test_a_message_cut_without_message_end_is_still_delivered():
    events = [se.message_start("m1", "x"), se.token("partial"), se.error("stopped")]
    text = _text(events)
    assert text.startswith("partial") and "[Error: stopped]" in text


def test_a_network_users_key_sees_the_file_name_never_the_path_on_this_computer():
    from types import SimpleNamespace

    events = [se.attachment({"id": "f1", "name": "chart.png", "path": "/home/owner/carlegid/data/files/c1/chart.png"})]

    async def collect(turn):
        return "".join([piece async for piece in agent_text_events(_Services(), _Runner(events), turn)])

    restricted = asyncio.run(collect(SimpleNamespace(restricted=True)))
    assert "/home/owner" not in restricted and "chart.png" in restricted
    assert "/home/owner/carlegid/data/files/c1/chart.png" in asyncio.run(collect(SimpleNamespace(restricted=False)))


def test_events_are_json_lines():           # the fake runner speaks the real SSE format
    assert json.loads(se.token("a").to_sse()[len("data: "):])["type"] == "token"
