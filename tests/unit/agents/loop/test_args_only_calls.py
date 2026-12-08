"""
A tool call written as its bare arguments (engine/agents/loop/args_only_calls.py, agent.recover_args_only_calls, off
by default). The real case of 2026-10-16 (qwen3.5:4b, chat 00000000, messages 9197-9198): asked "dimmi hai visto le
notizie di oggi di qua ?", the final answer was "... Ho attivato una ricerca per te:" and a fenced block with ONLY
{"query": ..., "kind": "news", "max_results": 20}: no tool name, nothing ran, the person saw raw JSON.

  - through the real chat runner with a fake model: the block runs as ONE web_search call with those arguments (the
    normal path: the tool result in the next request), the visible and saved answers hold no JSON, the streamed copy
    is replaced; the model answers with the result;
  - unchanged: arguments that fit 0 or 2+ offered tools, a person who asked for JSON, a coding / plan / delegated
    turn, another code block in the answer, two objects, a real call, the setting off;
  - off (the default) = the requests and the saved answer byte-identical.
"""

from __future__ import annotations

import asyncio
import json
import types

import pytest

from engine.agents.loop import args_only_calls as ao
from engine.core.settings import AgentSettings
from engine.tools.framework.base import Tool, ToolResult
from engine.tools.web.web import WebSearchTool

REQUEST = "dimmi hai visto le notizie di oggi di qua ?"
ARGS = {"query": "UK news today Friday 16 October 2026", "kind": "news", "max_results": 20}
REAL = ("È chiaro che ti piacciono le notizie di oggi del Regno Unito, alex. Ho attivato una ricerca per te:"
        "\n\n```\n{\n  \"query\": \"UK news today Friday 16 October 2026\",\n  \"kind\": \"news\",\n"
        "  \"max_results\": 20\n}\n```")
VISIBLE = "È chiaro che ti piacciono le notizie di oggi del Regno Unito, alex. Ho attivato una ricerca per te."
RESULT = "[1] BBC News - Today's headlines\n   https://www.bbc.co.uk/news\n   The latest news of 16 October 2026."
FINAL = "Ecco le notizie di oggi dal Regno Unito: la BBC apre con i titoli del 16 ottobre [1]."


class QueryTool(Tool):
    """A second tool with a "query" argument (search_documents-like): {"query": ...} alone fits both."""
    name, group, read_only = "search_notes", "files", True
    description = "Searches the notes."
    input_schema = {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}},
                    "required": ["query"]}

    async def run(self, arguments, context):
        return ToolResult("no notes")


def _tools(*tools):
    return {tool.name: tool for tool in tools}


# --------------------------------------------------------------------------- #
# The pieces
# --------------------------------------------------------------------------- #

def test_the_real_block_is_one_object_and_fits_only_web_search():
    objects, other = ao.json_objects(REAL)
    assert other is False and [value for _, _, value in objects] == [ARGS]
    assert ao.matching_tools(ARGS, _tools(WebSearchTool(), QueryTool())) == ["web_search"]
    start, end, _ = objects[0]
    assert ao._cleaned(REAL, start, end) == VISIBLE


@pytest.mark.parametrize("arguments, expected", [
    ({"query": "news"}, ["web_search", "search_notes"]),          # 2 tools: ambiguous
    ({"query": "news", "limit": 3}, ["search_notes"]),
    ({"query": "news", "colour": "red"}, []),                      # a key no tool declares
    ({"kind": "news"}, []),                                        # the required query missing
    ({"query": 12, "kind": "news", "max_results": "many"}, []),    # values that fail the strict check
    ({}, []),
])
def test_matching_tools(arguments, expected):
    assert ao.matching_tools(arguments, _tools(WebSearchTool(), QueryTool())) == expected


def test_bare_objects_and_other_code():
    bare = 'Cerco subito: {"query": "UK news", "kind": "news"} e ti dico.'
    assert [value for _, _, value in ao.json_objects(bare)[0]] == [{"query": "UK news", "kind": "news"}]
    assert ao.json_objects("```python\nprint({'a': 1})\n```")[1] is True
    assert ao.json_objects('```json\n{"query": "x"}\n```')[1] is False
    assert ao.json_objects("Nessun oggetto qui {non json}.") == ([], False)


@pytest.mark.parametrize("text, asked", [
    (REQUEST, False),
    ("che tempo fa domani a Londra?", False),
    ("scrivimi un json per una ricerca di notizie", True),
    ("show me the arguments of web_search", True),
    ("dammi un esempio di chiamata", True),
    ('cosa significa {"a": 1}?', True),
    ("montre-moi un exemple de code", True),
    ("コードを書いて", True),
])
def test_content_request(text, asked):
    assert ao.content_request(text) is asked


# --------------------------------------------------------------------------- #
# The loop hook (fake loop)
# --------------------------------------------------------------------------- #

def _loop(on=True, coding=False, plan=False, depth=0, request=REQUEST, tools=None, stream=True):
    emitted = []

    async def emit(event):
        emitted.append(event)

    settings = types.SimpleNamespace(agent=types.SimpleNamespace(recover_args_only_calls=on))
    services = types.SimpleNamespace(settings=settings, tool_telemetry=None)
    loop = types.SimpleNamespace(
        _services=services, _tools=tools if tools is not None else _tools(WebSearchTool(), QueryTool()),
        echo_request=request, _request_text="", _trace=None, task_recorder=None,
        _config=types.SimpleNamespace(stream_to_user=stream, coding=coding,
                                      model=types.SimpleNamespace(name="m", has_tools=True)),
        _ctx=types.SimpleNamespace(emit=emit, plan_mode=plan, delegation_depth=depth))
    return loop, emitted


def _turn(text, calls=None):
    return types.SimpleNamespace(content=text, tool_calls=list(calls or []), call_failed=False, done_reason="stop")


def _recover(loop, turn):
    return asyncio.run(ao.recover(loop, turn, "m1"))


def test_hook_turns_the_real_block_into_a_call():
    loop, emitted = _loop()
    turn = _turn(REAL)
    message_id = _recover(loop, turn)
    assert [(call["name"], call["arguments"]) for call in turn.tool_calls] == [("web_search", ARGS)]
    assert turn.content == VISIBLE and message_id != "m1"
    assert [event.type for event in emitted] == ["message_withdrawn", "message_end", "message_start", "token"]


@pytest.mark.parametrize("options, text", [
    ({"on": False}, REAL),
    ({"coding": True}, REAL),
    ({"plan": True}, REAL),
    ({"depth": 1}, REAL),
    ({"stream": False}, REAL),                                     # not the main loop streamed to the person
    ({"request": "scrivimi il json di una ricerca di notizie"}, REAL),
    ({}, 'Ecco: ```json\n{"query": "news"}\n```'),                 # fits web_search AND search_notes
    ({}, REAL + '\n\n```python\nprint("x")\n```'),                  # another code block
    ({}, REAL + '\n{"query": "BBC", "kind": "news"}'),              # two objects
    ({"tools": {}}, REAL),
    ({}, "Le notizie di oggi: nessuna novità."),
])
def test_hook_leaves_everything_else_unchanged(options, text):
    loop, emitted = _loop(**options)
    turn = _turn(text)
    assert _recover(loop, turn) == "m1"
    assert turn.tool_calls == [] and turn.content == text and emitted == []


def test_hook_never_touches_a_real_call_and_caps_the_turn():
    loop, emitted = _loop()
    call = {"id": "c1", "name": "web_search", "arguments": {"query": "x"}}
    turn = _turn(REAL, [call])
    assert _recover(loop, turn) == "m1" and turn.tool_calls == [call]
    for _ in range(ao.MAX_PER_TURN):
        _recover(loop, _turn(REAL))
    last = _turn(REAL)
    assert _recover(loop, last) == "m1" and last.tool_calls == []


def test_setting_default_off():
    import yaml
    from pathlib import Path

    assert AgentSettings().recover_args_only_calls is False
    config = yaml.safe_load((Path(__file__).resolve().parents[4] / "config" / "settings.yaml").read_text("utf-8"))
    assert config["agent"]["recover_args_only_calls"] is False


# --------------------------------------------------------------------------- #
# Through the chat (ChatRunner, scripted model)
# --------------------------------------------------------------------------- #

def _chat_turn(services, tmp_path, monkeypatch, scripts, on=True, message=REQUEST):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.chat.test_agents_turns import setup
    from tests.unit.agents.chat.test_workflow_examples import MODEL
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    _, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents = False
    services.settings.agent.recover_args_only_calls = on
    ran: list[dict] = []

    async def search(self, arguments, context):
        ran.append(dict(arguments))
        return ToolResult(RESULT)

    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("web_search", "fetch_webpage", "read_file")]

    monkeypatch.setattr(WebSearchTool, "run", search)
    services.tool_selector.select = select
    chat = services.conversations.create_conversation(model=MODEL)
    start = len(seen)
    fake.scripts = [{"message": {"content": text}, "done": True} for text in scripts]
    events = asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
        conversation_id=chat["id"], message=message, model=MODEL, language="it", verification="light"))))
    messages = services.conversations.list_messages(chat["id"])
    requests = [item for item in seen[start:]
                if not str(item["messages"][-1].get("content") or "").startswith("[Before using the tools]")]
    return events, messages, requests, ran


def _answers(messages):
    return [m["content"] for m in messages if m["role"] == "assistant" and (m.get("content") or "").strip()]


def test_runner_real_case_runs_the_search_once(services, tmp_path, monkeypatch):
    events, messages, requests, ran = _chat_turn(services, tmp_path, monkeypatch, [REAL, FINAL])
    assert ran == [ARGS]                                                   # web_search ran once, with those arguments
    assert len(requests) == 2 and "web_search" in requests[0]["tools"]
    second = json.dumps(requests[1]["messages"], ensure_ascii=False)
    assert RESULT.splitlines()[0] in second                                # the model answers with the result
    assert _answers(messages) == [VISIBLE, FINAL]
    assert all('"query"' not in text and "```" not in text for text in _answers(messages))
    calls = [m for m in messages if m["role"] == "assistant" and m.get("tool_calls")]
    assert len(calls) == 1 and "web_search" in json.dumps(calls[0]["tool_calls"])
    assert [e for e in events if e["type"] == "message_withdrawn"]
    shown = "".join(e.get("text") or "" for e in events if e["type"] == "token")
    assert FINAL in shown


def test_runner_user_asking_for_json_is_not_recovered(services, tmp_path, monkeypatch):
    message = "scrivimi il json di una ricerca delle notizie di oggi"
    _, messages, requests, ran = _chat_turn(services, tmp_path, monkeypatch, [REAL], message=message)
    assert ran == [] and len(requests) == 1 and _answers(messages) == [REAL]


def test_runner_off_is_byte_identical(services, tmp_path, monkeypatch, frozen_clock):
    events_off, messages_off, off, ran_off = _chat_turn(services, tmp_path, monkeypatch, [REAL], on=False)
    assert ran_off == [] and len(off) == 1 and _answers(messages_off) == [REAL]
    assert not [e for e in events_off if e["type"] == "message_withdrawn"]
    plain = FINAL.replace(" [1]", "")             # no source in this turn: a [1] would be an invented citation
    _, messages_on, on, _ = _chat_turn(services, tmp_path / "on", monkeypatch, [plain], on=True)
    assert len(on) == 1 and _answers(messages_on) == [plain]
    strip = lambda item: json.dumps([m for m in item["messages"] if m.get("role") != "system"],   # noqa: E731
                                    ensure_ascii=False)
    assert strip(on[0]) == strip(off[0]) and on[0]["schemas"] == off[0]["schemas"]
