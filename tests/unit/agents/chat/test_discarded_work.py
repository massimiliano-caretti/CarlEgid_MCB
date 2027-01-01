"""
I218 P1-5 work whose result a turn throws away is not done (through the real ChatRunner, scripted model):

  - fixed tools (an API key, a channel) replace the selection: the tool selector (an embedding request, the chat's
    sticky tool list) never runs, and the turn's tools are labelled as the turn's own (no stale provenance);
  - use_memory off empties the memories: the memory search (which counts what it finds as used) never runs;
  - a normal turn still selects and searches, once each.
"""

from __future__ import annotations

import asyncio

from tests.unit.agents.chat.test_agents_turns import new_chat, setup
from tests.unit.agents.chat.test_workflow_examples import MODEL


def _count(monkeypatch, owner, name, calls):
    original = getattr(owner, name)

    async def counted(*args, **kwargs):
        calls.append(name)
        return await original(*args, **kwargs)

    monkeypatch.setattr(owner, name, counted)


def _turn(runner, fake, conversation, **options):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    fake.scripts = [{"message": {"content": "Done."}, "done": True}]
    return asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
        conversation_id=conversation["id"], message="what is in the notes?", model=MODEL, language="en",
        verification="light", **options))))


def test_fixed_tools_and_memory_off_skip_the_selector_and_the_memory_search(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    calls: list[str] = []
    _count(monkeypatch, services.tool_selector, "select", calls)
    _count(monkeypatch, services.long_term_memory, "search", calls)
    conversation = new_chat(services, project)

    _turn(runner, fake, conversation)                                  # a normal turn
    assert calls.count("select") == 1 and calls.count("search") == 1
    sticky = list(services.tool_selector._sticky.get(conversation["id"], []))

    calls.clear()
    events = _turn(runner, fake, conversation, fixed_tools=[], use_memory=False)
    assert calls == []                                                 # nothing computed to be thrown away
    assert seen[-1]["tools"] == ["recall_context"]                     # the same tools as before the change
    assert services.tool_selector._sticky.get(conversation["id"], []) == sticky   # the chat's list untouched
    assert any(e.get("type") == "done" for e in events)
