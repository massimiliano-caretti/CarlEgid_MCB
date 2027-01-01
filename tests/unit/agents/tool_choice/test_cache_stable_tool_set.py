"""
A stable tool list within a chat (engine/agents/tool_choice/tool_stability.py, agent.stable_tool_set; engine/agents/tool_choice/tool_fit.py).

  - stable_order: the order of the chat's last request, new tools after, the set never changed; off = the same list;
  - tool_fit with the setting on: the reduced list is reused for the same model and maximum even when the offered
    list grew, and the list after find_tools is the one the next turn reuses;
  - MULTI-TURN through the real ChatRunner on an 8k model: after find_tools enabled tools in a fitted turn, the next
    turn starts with exactly the list the previous turn ended with (no rebuild, the definitions stay the cached
    prefix); the setting off keeps the requests of a first turn byte-identical.
"""

from __future__ import annotations

import asyncio
import re
from types import SimpleNamespace

import pytest

from engine.agents.tool_choice import tool_fit as F
from engine.agents.tool_choice import tool_stability as S
from engine.agents.chat.runner import ChatRunner
from tests.unit.llm.context.test_context_overflow import MODEL, FakeOllamaServer, clean_calibration, install  # noqa: F401
from tests.unit.agents.tool_choice.test_fit_tool_fit import (FakeTool, ToolCallingServer, agent_steps, drain, offered, small_model,
                                          turn)


@pytest.fixture(autouse=True)
def clean_lists():
    S.forget()
    F.forget()
    yield
    S.forget()
    F.forget()


def settings(on: bool):
    return SimpleNamespace(agent=SimpleNamespace(stable_tool_set=on, fit_tools_to_context=True))


def names(tools) -> list[str]:
    return [tool.name for tool in tools]


def test_stable_order_keeps_the_previous_order_and_never_changes_the_set():
    tools = [FakeTool(name) for name in ("find_tools", "read_file", "web_search")]
    S.remember(settings(True), "c", ["web_search", "read_file", "find_tools"])
    assert S.stable_order(settings(False), "c", tools) is tools                      # off: the list as it is
    assert names(S.stable_order(settings(True), "other", tools)) == names(tools)      # nothing known for the chat
    grown = [FakeTool("show_data"), *tools, FakeTool("recall")]
    ordered = S.stable_order(settings(True), "c", grown)
    assert names(ordered) == ["web_search", "read_file", "find_tools", "show_data", "recall"]
    assert {id(t) for t in ordered} == {id(t) for t in grown}                         # same objects, same set
    shrunk = S.stable_order(settings(True), "c", tools[:2])
    assert names(shrunk) == ["read_file", "find_tools"]                               # a removed tool stays removed
    S.remember(settings(False), "d", ["x"])
    assert S.last("d") is None                                                        # off: nothing remembered


class FitServices:
    def __init__(self, on: bool, maximum: int = 3000):
        self.settings = settings(on)
        self.ollama = SimpleNamespace(max_context=lambda model: maximum)
        self.tool_selector = None


def fit(services, tools, text="hello"):
    model = SimpleNamespace(name="m", has_tools=True)
    parts = SimpleNamespace(stable="You are CarlEgid.", dynamic="")
    return asyncio.run(F.fit_turn(services, model, parts, text, tools, conversation_id="c", coding=False,
                                  essential=set()))


def test_the_list_after_find_tools_is_the_one_the_next_fitted_turn_reuses():
    base = [FakeTool(name, 900) for name in ("find_tools", "read_file", "web_search", "run_python", "show_data",
                                             "recall", "schedule_task")]
    for on in (True, False):
        F.forget()
        services = FitServices(on)
        first = fit(services, base)
        assert first.dropped and set(first.budget.keep) >= {"find_tools", "read_file"}
        # find_tools enabled send_email in place of an unused optional tool: the turn ended with this list
        enabled = [*first.tools, FakeTool("send_email", 900)]
        enabled = [tool for tool in enabled if tool.name != names(first.tools)[-1]]
        F.remember_turn_tools(services, "c", names(enabled))
        offered_next = [*base, enabled[-1]]                                            # the selector now offers it too
        second = fit(services, offered_next)
        if on:
            assert names(second.tools) == [n for n in names(offered_next) if n in names(enabled)]
            assert "send_email" in names(second.tools)                                 # kept, not enabled again
        else:
            assert "send_email" not in names(second.tools)                             # as before: fitted again


@pytest.mark.asyncio
async def test_after_find_tools_the_next_turn_starts_with_the_same_list(services, monkeypatch):
    server = ToolCallingServer()
    install(services, server, monkeypatch)
    runner = ChatRunner(services)
    services.settings.agent.domain_agents = False
    services.settings.agent.stable_tool_set = True
    small_model(services, 8192, server)
    chat = services.conversations.create_conversation(model=MODEL)
    services.permissions.set_full_access(chat["id"], True)
    question = "Can you look up the latest results of the Italian football league and summarize them in a table?"
    await asyncio.wait_for(drain(runner.stream_turn(turn(chat["id"], question))), 60)
    await asyncio.wait_for(asyncio.gather(*runner._background), 30)

    server.call = ("find_tools", {"query": "email calendar contacts video music"})
    before = len(server.main_requests())
    events = await asyncio.wait_for(drain(runner.stream_turn(turn(chat["id"], "Now the third division"))), 60)
    await asyncio.wait_for(asyncio.gather(*runner._background), 30)
    assert not [e for e in events if e["type"] == "error"]
    steps = agent_steps(server, before)
    ended_with = offered(steps[-1])
    assert set(ended_with) != set(offered(steps[0]))                                   # find_tools changed the list

    server.call = ("recall", {"query": "football"})
    before = len(server.main_requests())
    await asyncio.wait_for(drain(runner.stream_turn(turn(chat["id"], "And the second division too?"))), 60)
    await asyncio.wait_for(asyncio.gather(*runner._background), 30)
    following = agent_steps(server, before)
    assert following and all(offered(step) == ended_with for step in following)       # no rebuild: the cached prefix


@pytest.mark.asyncio
async def test_off_and_on_send_the_same_first_turn(services, monkeypatch):
    server = FakeOllamaServer()
    install(services, server, monkeypatch)
    small_model(services, 32768)
    runner = ChatRunner(services)
    sent = {}
    for setting in (True, False):
        S.forget()
        services.settings.agent.stable_tool_set = setting
        conversation = services.conversations.create_conversation(model=MODEL)
        before = len(server.main_requests())
        await asyncio.wait_for(drain(runner.stream_turn(turn(conversation["id"], "Hello, how are you?"))), 60)
        await asyncio.wait_for(asyncio.gather(*runner._background), 30)
        request = server.main_requests()[before]
        sent[setting] = {"tools": request.get("tools"), "options": request.get("options"),
                         "messages": [re.sub(r"[0-9a-f]{32}|\d", "0", str(m.get("content")))
                                      for m in request["messages"]]}
    assert sent[True] == sent[False] and sent[True]["tools"]
