"""
agent.stable_prefix (engine/agents/loop/stable_prefix.py; docs/research/2026-12-22-prefix-reuse.md):

  - needs_note(): only a thinking request with an assistant message after its last user message;
  - wanted(): off by default; auto = coding turns; on = every turn; read once per loop; never raises;
  - before_call(): appends NOTE and keeps it as a step note; nothing with the setting off, without thinking, when the
    request already ends with a user message, or when the transcript cannot keep step notes;
  - through the ChatRunner (scripted thinking model, think forced per step): with the setting on the thinking step
    after a tool result ends with NOTE and the next request is a byte-exact extension of it (the note stays in place);
    with it off no request carries the note. The renderer rule of Ollama's qwen3.5 then draws the history the same.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.agents.loop import adaptive_thinking, stable_prefix as sp

USER = {"role": "user", "content": "fix the bug"}
CALL = {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "read_file", "arguments": {}}}]}
RESULT = {"role": "tool", "content": "x = 1"}


@pytest.mark.parametrize("messages, think, expected", [
    ([USER, CALL, RESULT], True, True),
    ([USER, CALL, RESULT], False, False),
    ([USER, CALL, RESULT], None, False),
    ([USER], True, False),                                     # the turn's first step: ends with the request
    ([USER, CALL, RESULT, {"role": "user", "content": "[Note]"}], True, False),
    ([], True, False),
])
def test_needs_note(messages, think, expected):
    assert sp.needs_note(messages, think) is expected


def _loop(mode="off", coding=True, keeps=True):
    notes: list[str] = []
    events: list[tuple] = []
    transcript = SimpleNamespace(add_step_note=notes.append) if keeps else SimpleNamespace()
    loop = SimpleNamespace(_services=SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(stable_prefix=mode))),
                           _config=SimpleNamespace(coding=coding), _transcript=transcript,
                           _trace=SimpleNamespace(event=lambda *a, **k: events.append(a)))
    loop._persist_note = lambda text: notes.append(text) if keeps else None
    return loop, notes, events


@pytest.mark.parametrize("mode, coding, expected", [
    ("off", True, False), ("auto", True, True), ("auto", False, False), ("on", False, True), (True, False, True),
    (False, True, False), ("bogus", True, False),
])
def test_wanted(mode, coding, expected):
    loop, _, _ = _loop(mode, coding)
    assert sp.wanted(loop) is expected
    loop._services.settings.agent.stable_prefix = "on" if not expected else "off"
    assert sp.wanted(loop) is expected                         # read once per loop


def test_wanted_never_raises():
    assert sp.wanted(SimpleNamespace()) is False


def test_before_call_appends_and_keeps_the_note():
    loop, notes, events = _loop("auto")
    messages = [USER, CALL, RESULT]
    assert sp.before_call(loop, messages, True) is True
    assert messages[-1] == {"role": "user", "content": sp.NOTE} and notes == [sp.NOTE] and events


@pytest.mark.parametrize("mode, think, keeps, messages", [
    ("off", True, True, [USER, CALL, RESULT]),
    ("auto", False, True, [USER, CALL, RESULT]),
    ("auto", True, True, [USER]),
    ("auto", True, False, [USER, CALL, RESULT]),                # a transcript that cannot keep the note
])
def test_before_call_leaves_the_request_alone(mode, think, keeps, messages):
    loop, notes, _ = _loop(mode, keeps=keeps)
    sent = list(messages)
    assert sp.before_call(loop, sent, think) is False
    assert sent == messages and not notes


# --------------------------------------------------------------------------- #
# Through the chat (ChatRunner, scripted model with the thinking capability)
# --------------------------------------------------------------------------- #

def _chat(services, tmp_path, monkeypatch, thinks):
    from engine.llm.catalogue.model_registry import ModelInfo
    from tests.unit.agents.chat.test_agents_turns import setup
    from tests.unit.agents.chat.test_workflow_examples import MODEL

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    thinker = ModelInfo(name=MODEL, capabilities=["tools", "thinking"], context_length=8192, parameter_size="4.0B")

    async def get_model(name):
        return thinker if name == MODEL else None

    services.models.get = get_model
    stream = services.ollama.chat_stream

    def chat_stream(model, messages, tools=None, think=None, **kwargs):
        result = stream(model, messages, tools, think=think, **kwargs)
        seen[-1]["think"] = think
        seen[-1]["messages"] = [dict(m) for m in messages]
        return result

    services.ollama.chat_stream = chat_stream
    flags = iter(thinks)
    monkeypatch.setattr(adaptive_thinking, "decide",
                        lambda mode, outcome: adaptive_thinking.ThinkDecision(next(flags, False), "test", mode))
    return project, runner, fake, seen


def _run(services, tmp_path, monkeypatch, mode):
    from engine.agents.chat.request import ChatTurnRequest
    from tests.unit.agents.chat.test_agents_turns import new_chat
    from tests.unit.agents.chat.test_workflow_examples import MODEL
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.coding.verification.test_agent_loop_fixes import calls_of
    from tests.unit.domains.framework.test_framework_on_demand import _requests

    project, runner, fake, seen = _chat(services, tmp_path, monkeypatch, [True, True, False, False])
    services.settings.agent.stable_prefix = mode
    conversation = new_chat(services, project)
    fake.scripts = [calls_of(("list_directory", {"path": "."})), calls_of(("list_directory", {"path": "."})),
                    {"message": {"content": "Done: the folder holds the project files."}, "done": True}]
    asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
        conversation_id=conversation["id"], message="list the project folder twice", model=MODEL, language="en",
        verification="light"))))
    return [item for item in _requests(seen, 0) if "think" in item]


def test_the_thinking_step_ends_with_the_note_and_the_next_request_extends_it(services, tmp_path, monkeypatch):
    requests = _run(services, tmp_path, monkeypatch, "on")
    assert [r["think"] for r in requests[:3]] == [True, True, False]
    first, second, third = (r["messages"] for r in requests[:3])
    assert first[-1]["role"] == "user" and first[-1]["content"] != sp.NOTE     # the request: no note needed
    assert second[-1] == {"role": "user", "content": sp.NOTE}
    assert third[:len(second)] == second                       # kept in place: a byte-exact extension
    assert sum(1 for m in third if m.get("content") == sp.NOTE) == 1


def test_off_no_request_carries_the_note(services, tmp_path, monkeypatch):
    requests = _run(services, tmp_path, monkeypatch, "off")
    assert [r["think"] for r in requests[:3]] == [True, True, False]
    assert not any(m.get("content") == sp.NOTE for r in requests for m in r["messages"])
