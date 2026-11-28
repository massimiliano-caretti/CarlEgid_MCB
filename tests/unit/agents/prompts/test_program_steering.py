"""
What a program turn's prompt steers toward (engine/agents/prompts/program_steering.py; fix 3 of the quality-gap study
of 2026-11-25): agent.program_request_soft_image_guide, agent.program_request_no_concise and
agent.program_request_small_toolset, all OFF until the owner's A/B.

Through the real ChatRunner with the 17 tools the traced program turn of 25 November was offered: each switch changes a
program turn only (its turn note, its pack, its tool set), never the stable system prompt; an ordinary turn of the same
chat is byte-for-byte the request it is with the switches off; off, a program turn is as before. Then the pure
transforms the ablation harness builds its arms with.
"""

from __future__ import annotations

import asyncio
import re

import pytest

from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.agents.prompts import program_steering as steering
from tests.support.reliability_chat import MODEL, drain, final_chunk, offline

PROGRAM = "voglio un immagine di una montagna innevata falla in python"
TRACED_TOOLS = ("find_tools", "load_instructions", "web_search", "fetch_webpage", "run_python", "python_session",
                "read_file", "list_directory", "write_file", "generate_image", "analyze_image", "show_to_user",
                "delegate_task", "update_working_memory", "recall", "search_documents", "recall_context")
SWITCHES = (steering.SOFT_IMAGE, steering.NO_CONCISE, steering.SMALL_TOOLSET)


def _chat(services, on=()):
    for name in SWITCHES:
        setattr(services.settings.agent, name, name in on)
    services.settings.agent.default_output_style_conversation = "conversational"   # "Be concise" in the stable prompt
    tools = [services.tools.get(name) for name in TRACED_TOOLS if services.tools.get(name) is not None]
    scripted = offline(services, [], tools)
    seen: list[dict] = []
    stream = services.ollama.chat_stream

    def capture(model, messages, tools=None, think=None, options=None):
        seen.append({"messages": messages, "tools": [t["function"]["name"] for t in tools or []]})
        return stream(model, messages, tools, think, options)
    services.ollama.chat_stream = capture
    runner = ChatRunner(services)
    row = services.conversations.create_conversation(model=MODEL)

    def turn(message, answer="Fatto."):
        scripted.scripts = [[final_chunk(answer)]]
        start = len(seen)
        events = asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
            conversation_id=row["id"], message=message, model=MODEL, language="it", verification="light"))))
        assert events[-1]["type"] == "done"
        return {**seen[start], "asked": message}
    return turn


def _system(request) -> str:
    """The stable system prompt, the chat's own id aside (two chats are compared)."""
    return re.sub(r"[0-9a-f]{32}", "<chat>", request["messages"][0]["content"])


def _note_of(request) -> str:
    """The turn's own part of a request: its message (with the turn note) and what follows it."""
    messages = request["messages"]
    last = max(i for i, m in enumerate(messages) if request["asked"] in str(m.get("content")))
    return "\n".join(str(m.get("content") or "") for m in messages[last:])


def test_off_a_program_turn_is_as_before(services):
    first = _chat(services)(PROGRAM)
    note = _note_of(first)
    assert steering.SOFT_IMAGE_NOTE not in note and steering.NO_CONCISE_NOTE not in note
    assert len(first["tools"]) >= 15 and "generate_image" in first["tools"]
    assert "Be concise" in first["messages"][0]["content"]


@pytest.mark.parametrize("switch", SWITCHES)
def test_each_switch_changes_only_its_part_of_a_program_turn(services, switch):
    off = _chat(services)(PROGRAM)
    on = _chat(services, on=(switch,))(PROGRAM)
    assert _system(on) == _system(off)                                              # the stable prompt: unchanged
    note = _note_of(on)
    assert (steering.SOFT_IMAGE_NOTE in note) == (switch == steering.SOFT_IMAGE)
    assert (steering.NO_CONCISE_NOTE in note) == (switch == steering.NO_CONCISE)
    if switch == steering.SMALL_TOOLSET:
        assert on["tools"][:len(steering.SMALL_TOOLS)] == [n for n in steering.SMALL_TOOLS if n in on["tools"]]
        assert "generate_image" not in on["tools"] and "web_search" not in on["tools"] and "find_tools" in on["tools"]
    else:
        assert on["tools"] == off["tools"]
    if switch == steering.SOFT_IMAGE:
        assert "instructions for this job: images" not in note
        assert "instructions for this job: images" in _note_of(off)                 # the words load it when off


def test_an_ordinary_turn_is_unchanged_with_every_switch_on(services):
    plain = _chat(services)
    plain("ciao, come va?")
    off = plain("che tempo fa a Roma domani?")
    steered = _chat(services, on=SWITCHES)
    steered("ciao, come va?")
    on = steered("che tempo fa a Roma domani?")
    assert on["tools"] == off["tools"] and _system(on) == _system(off)
    assert steering.SOFT_IMAGE_NOTE not in _note_of(on) and steering.NO_CONCISE_NOTE not in _note_of(on)


def test_a_program_turn_then_an_ordinary_one_in_the_same_chat(services):
    turn = _chat(services, on=SWITCHES)
    program = turn(PROGRAM)
    assert steering.NO_CONCISE_NOTE in _note_of(program) and "generate_image" not in program["tools"]
    follow = turn("eseguilo e fammi vedere")                                        # a follow-up of the task
    assert steering.SOFT_IMAGE_NOTE in _note_of(follow) and "generate_image" not in follow["tools"]
    ordinary = turn("grazie, adesso dimmi che tempo fa a Roma")
    assert steering.SOFT_IMAGE_NOTE not in _note_of(ordinary) and len(ordinary["tools"]) > len(program["tools"])
    assert ordinary["messages"][0]["content"] == program["messages"][0]["content"]  # one stable prompt for the chat


def test_the_transforms_of_the_ablation_arms():
    context = ("[Context provided by the system]\n\n## Time orientation\n- Now: 15:20\n\n"
               "## Specialised instructions for this job: images\nProcedure:\n1. generate_image: prompt in ENGLISH\n\n"
               "## Memories relevant to this request\n- none")
    steered = steering.steered_context(context, soft_image=True, no_concise=True)
    assert "generate_image: prompt" not in steered and "## Memories relevant" in steered
    assert steered.endswith(steering.NO_CONCISE_NOTE) and steering.SOFT_IMAGE_NOTE in steered
    assert steering.steered_context(context) == context
    schemas = [{"type": "function", "function": {"name": name}} for name in TRACED_TOOLS]
    assert [s["function"]["name"] for s in steering.small_schemas(schemas)] == list(steering.SMALL_TOOLS)
