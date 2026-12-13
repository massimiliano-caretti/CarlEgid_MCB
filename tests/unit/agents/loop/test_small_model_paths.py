"""
The coding loop's small-model paths (plan 2026-12-13, models of size class small, <= 14B):

  G1.3  agent.coding_direct_start: no model call before the first step (requirements listed deterministically)
  G1.9  agent.coding_thinking_budget: a step thinking past the budget is asked again with thinking off, once
  G1.11 agent.coding_lean_tools_small: the lean coding tool base for a small model

Fakes only (no Ollama, no GPU).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.agents.loop import thinking_budget
from engine.agents.tool_choice.tool_selector.coding_base import lean_wanted
from engine.llm.catalogue.model_profile import on_for_size
from engine.llm.catalogue.model_registry import ModelInfo

SMALL = ModelInfo(name="qwen3.5:9b", capabilities=["tools"], context_length=8192)
LARGE = ModelInfo(name="qwen3-coder:30b", capabilities=["tools"], context_length=8192)
UNKNOWN = ModelInfo(name="m", capabilities=["tools"], context_length=8192)


@pytest.mark.parametrize("mode, model, expected", [
    ("auto", SMALL, True), ("auto", LARGE, False), ("auto", UNKNOWN, False), ("on", LARGE, True),
    ("off", SMALL, False), (None, SMALL, True)])
def test_on_for_size(mode, model, expected):
    agent = SimpleNamespace() if mode is None else SimpleNamespace(coding_direct_start=mode)
    assert on_for_size(agent, "coding_direct_start", model) is expected


def test_lean_tools_for_small_models():
    assert lean_wanted(SimpleNamespace(coding_lean_tools=False, coding_lean_tools_small=True), SMALL)
    assert not lean_wanted(SimpleNamespace(coding_lean_tools=False, coding_lean_tools_small=True), LARGE)
    assert not lean_wanted(SimpleNamespace(coding_lean_tools=False, coding_lean_tools_small=False), SMALL)
    assert lean_wanted(SimpleNamespace(coding_lean_tools=True, coding_lean_tools_small=False), LARGE)
    assert not lean_wanted(SimpleNamespace(), SMALL)                   # no setting at all: as before


# --------------------------------------------------------------------------- #
# G1.9 thinking budget
# --------------------------------------------------------------------------- #

def _loop(model=SMALL, mode="auto", tokens=800, coding=True):
    agent = SimpleNamespace(coding_thinking_budget=mode, coding_thinking_budget_tokens=tokens)
    return SimpleNamespace(_config=SimpleNamespace(coding=coding, model=model),
                           _services=SimpleNamespace(settings=SimpleNamespace(agent=agent)))


def test_budget_counts_chunks_and_characters():
    budget = thinking_budget.ThinkingBudget(10)
    assert not any(budget.feed("a") for _ in range(10))
    assert budget.feed("a")
    long = thinking_budget.ThinkingBudget(10)
    assert long.feed("x" * 60)                       # one long chunk: 15 tokens by characters


def test_guard_only_for_small_coding_steps_that_think():
    assert thinking_budget.guard(_loop(), True) is not None
    assert thinking_budget.guard(_loop(), False) is None
    assert thinking_budget.guard(_loop(model=LARGE), True) is None
    assert thinking_budget.guard(_loop(coding=False), True) is None
    assert thinking_budget.guard(_loop(mode="off"), True) is None
    assert thinking_budget.guard(_loop(tokens=0), True) is None
    off = _loop()
    off._think_budget_off = True
    assert thinking_budget.guard(off, True) is None


def test_a_call_over_budget_is_asked_again_without_thinking_once():
    loop = _loop()
    seen = []

    async def restart(message_id):
        return message_id + "-2"

    async def call(messages, message_id, options):
        seen.append((message_id, loop._think_budget_off))
        return SimpleNamespace(done_reason="stop", content="acted"), message_id

    loop._restart_segment, loop._call_model_parsed = restart, call
    over = SimpleNamespace(done_reason=thinking_budget.OVER_BUDGET)
    turn, message_id = asyncio.run(thinking_budget.after_call(loop, over, [], "m1", {}))
    assert turn.content == "acted" and message_id == "m1-2" and seen == [("m1-2", True)]
    assert loop._think_budget_off is False
    normal = SimpleNamespace(done_reason="stop")
    assert asyncio.run(thinking_budget.after_call(loop, normal, [], "m3", {})) == (normal, "m3")
    assert len(seen) == 1


def test_step_think_is_off_on_the_asked_again_call():
    from engine.agents.loop.thinking import ThinkingMixin

    probe = SimpleNamespace(_think_budget_off=True, _think_decision=SimpleNamespace(think=True))
    assert ThinkingMixin._step_think(probe) is False
    probe._think_budget_off = False
    assert ThinkingMixin._step_think(probe) is True


# --------------------------------------------------------------------------- #
# G1.3 direct start
# --------------------------------------------------------------------------- #

def _long_request_turn(services, monkeypatch, model):
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.agents.runs.transcripts import EphemeralTranscript
    from engine.agents.prompts.prompts import PromptParts
    from engine.tools.framework.base import ToolContext
    from tests.unit.agents.strategy.test_requirements_attempts import FakeTool

    request = ("Refactor the storage layer in store.py so that every query goes through one helper with retries, "
               "log every retry with the attempt number, keep the public API unchanged because other teams import it, "
               "and do not touch the migrations folder at all. The helper must be covered by unit tests that "
               "simulate a locked database, and the docstrings must be written in English like the rest of the code.")
    asked = []

    async def chat(model_name, messages, tools=None, think=None, options=None, **kwargs):
        asked.append(messages)
        return {"content": "1. One query helper with retries in store.py\n2. Keep the public API unchanged"}

    def chat_stream(model_name, messages, tools=None, think=None, options=None):
        async def stream():
            yield {"message": {"content": "Done."}, "done": True}
        return stream()

    async def options_for(*args, **kwargs):
        return {"num_ctx": 8192}
    services.ollama.chat = chat
    services.ollama.chat_stream = chat_stream
    services.memory_planner.options_for = options_for
    monkeypatch.setattr("engine.coding.verification.loop_hooks.create_session", lambda loop: None)

    async def emit(event):
        pass

    async def prompt():
        return PromptParts("You are a coding agent.", "")

    context = ToolContext(conversation_id="chat-direct", model_name=model.name, services=services, emit=emit)
    loop = AgentLoop(services, AgentConfig(model=model, tools=[FakeTool("read_file", "x")], coding=True,
                                           initial_analysis=False),
                     EphemeralTranscript(request, 32768), context, prompt)
    asyncio.run(loop.prepare_requirements(request))
    return loop, asked


def test_small_model_lists_the_requirements_without_a_model_call(services, monkeypatch):
    loop, asked = _long_request_turn(services, monkeypatch, SMALL)
    assert asked == []
    assert loop.requirements is not None and loop.requirements.items


def test_large_model_still_asks_for_a_long_request(services, monkeypatch):
    loop, asked = _long_request_turn(services, monkeypatch, LARGE)
    assert asked                                     # as before: one side question for a long request


# --------------------------------------------------------------------------- #
# The planned context of a small model's coding turn (asked by the G1.2 planner work)
# --------------------------------------------------------------------------- #

def test_reply_reserve_counts_the_thinking_budget_not_the_default():
    """Its thinking is capped by the budget, so the reserve counts the budget (800), not THINKING_REPLY_TOKENS."""
    from engine.agents.loop.common import required_context
    from engine.llm.context.context_builder.reserve import THINKING_REPLY_TOKENS, expected_reply_tokens

    agent = SimpleNamespace(coding_thinking_budget="auto", coding_thinking_budget_tokens=800)
    assert thinking_budget.reserve_tokens(agent, SMALL, True) == 800
    assert thinking_budget.reserve_tokens(agent, LARGE, True) is None
    assert thinking_budget.reserve_tokens(agent, SMALL, False) is None
    tools = ("write_file",)
    before = expected_reply_tokens(coding=True, thinking=True, tool_names=tools)
    after = expected_reply_tokens(coding=True, thinking=True, tool_names=tools, thinking_tokens=800)
    assert before - after == THINKING_REPLY_TOKENS - 800
    assert expected_reply_tokens(coding=True, thinking=False, tool_names=tools, thinking_tokens=800) == 4096
    # prompt 7k + note 3k: the full coding tools (~6.7k) and the default reserve need 28k; the lean base (~4k) and
    # the budget's reserve 24k, i.e. 32k with the planner's 1.25 headroom
    assert required_context(7000 + 6693 + 3000, reply_tokens=before) == 28672
    assert required_context(7000 + 3975 + 3000, reply_tokens=after) == 24576


def test_the_loop_reply_reserve_uses_the_budget(services):
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.agents.runs.transcripts import EphemeralTranscript
    from engine.agents.prompts.prompts import PromptParts
    from engine.tools.framework.base import ToolContext
    from tests.unit.agents.strategy.test_requirements_attempts import FakeTool

    async def emit(event):
        pass

    async def prompt():
        return PromptParts("You are a coding agent.", "")

    def reserve(model):
        context = ToolContext(conversation_id="chat-reserve", model_name=model.name, services=services, emit=emit)
        loop = AgentLoop(services, AgentConfig(model=model, tools=[FakeTool("read_file", "x")], coding=True,
                                               initial_analysis=False),
                         EphemeralTranscript("fix it", 32768), context, prompt)
        loop._think_mode = lambda: "always"
        return loop._reply_tokens()

    assert reserve(SMALL) == 3072 + 800
    assert reserve(LARGE) == 3072 + 2048
