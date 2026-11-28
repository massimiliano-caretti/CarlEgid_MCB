"""
Fast mode on the SAME model (engine/agents/strategy/fast_mode.py, the chat's "/fast" switch):

  - off (the default): the request is left exactly as it was, the thinking decision is the one of before;
  - on: no thinking (think off, think mode NEVER, no thinking room in the reply reserve), the lean harness for coding
    (unless the request names a profile), verification at most light; the model and the effort never change, and
    the "fast" effort keeps its own behaviour;
  - a conversation turn of a fast chat may use the beside lane's parallel slot;
  - the switch is stored with the chat (PATCH, migration 6) and, through the real ChatRunner, a fast coding turn uses
    the chat's model without thinking and the lean tools, and the next turn still works.
"""

from __future__ import annotations

import asyncio
import copy
from types import SimpleNamespace

from engine.agents.chat.request import ChatTurnRequest
from engine.agents.loop import adaptive_thinking
from engine.agents.strategy import fast_mode, harness_profile
from engine.llm.context.context_builder.reserve import THINKING_REPLY_TOKENS, expected_reply_tokens


def test_off_leaves_the_request_byte_identical():
    request = ChatTurnRequest(conversation_id="c1", message="hi", model="qwen3:8b", think=True, harness=None,
                              verification=None, effort="deep")
    before = copy.deepcopy(request)
    assert fast_mode.apply(request, {"id": "c1", "fast_mode": False}) is False
    assert fast_mode.apply(request, None) is False
    assert request == before
    # the thinking decision without fast mode is the one of before (the new argument defaults to off)
    for effort in ("fast", "normal", "deep", "heavy"):
        for coding in (True, False):
            assert adaptive_thinking.think_mode(has_thinking=True, coding=coding, effort=effort, explicit_think=False) \
                == adaptive_thinking.think_mode(has_thinking=True, coding=coding, effort=effort, explicit_think=False,
                                                fast_mode=False)


def test_on_same_model_no_thinking_lean_light():
    request = ChatTurnRequest(conversation_id="c1", message="fix it", model="qwen3-coder:30b", think=True,
                              effort="deep")
    assert fast_mode.apply(request, {"id": "c1", "fast_mode": True}) is True
    assert request.fast_mode and request.think is False
    assert request.model == "qwen3-coder:30b" and request.effort == "deep"         # never another model or effort
    assert request.harness == harness_profile.LEAN and request.verification == "light"
    assert adaptive_thinking.think_mode(has_thinking=True, coding=True, effort="deep", explicit_think=True,
                                        fast_mode=True) == adaptive_thinking.NEVER
    # the reply reserve keeps no room for thinking
    assert expected_reply_tokens(coding=True, thinking=False) == expected_reply_tokens(coding=True, thinking=True) \
        - THINKING_REPLY_TOKENS
    # what the request names explicitly is kept, verification only lowered
    named = ChatTurnRequest(conversation_id="c1", harness="full", verification="thorough", fast_mode=True)
    fast_mode.apply(named, None)
    assert named.harness == "full" and named.verification == "light"
    off = ChatTurnRequest(conversation_id="c1", verification="off")
    fast_mode.apply(off, {"fast_mode": True})
    assert off.verification == "off"


def test_the_fast_effort_is_unchanged():
    assert adaptive_thinking.think_mode(has_thinking=True, coding=True, effort="fast", explicit_think=True) \
        == adaptive_thinking.NEVER
    request = ChatTurnRequest(conversation_id="c1", effort="fast")
    before = copy.deepcopy(request)
    fast_mode.apply(request, {})
    assert request == before


def test_a_fast_conversation_may_take_the_parallel_slot():
    from engine.llm.residency import beside_lane

    turn = SimpleNamespace(complex_task=False, agent_def=None)
    fast = SimpleNamespace(fast_mode=True, plan_mode=False)
    assert beside_lane._fast_conversation(fast, turn, coding=False, project=False)
    assert not beside_lane._fast_conversation(fast, turn, coding=True, project=False)
    assert not beside_lane._fast_conversation(SimpleNamespace(fast_mode=False), turn, coding=False, project=False)


def test_the_switch_is_stored_with_the_chat(services):
    conversation = services.conversations.create_conversation(model="m")
    assert conversation["fast_mode"] is False
    assert services.conversations.update_conversation(conversation["id"], fast_mode=True)["fast_mode"] is True
    assert services.conversations.get_conversation(conversation["id"])["fast_mode"] is True
    assert services.conversations.update_conversation(conversation["id"], fast_mode=False)["fast_mode"] is False


def test_a_fast_coding_turn_through_the_runner(services, tmp_path):
    from engine.llm.catalogue.model_registry import ModelInfo
    from tests.unit.agents.chat.test_workflow_examples import FIRST, MODEL, fix_script, make_project, runner_with_small_model
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    thinking_model = ModelInfo(name=MODEL, capabilities=["tools", "thinking"], context_length=8192, parameter_size="4.0B")

    async def get_model(name):
        return thinking_model if name == MODEL else None

    services.models.get = get_model
    seen: list[tuple[object, list[str]]] = []
    original = fake.chat_stream

    def recording_stream(model, messages, tools=None, think=None, options=None, **kwargs):
        seen.append((model, think, sorted(t["function"]["name"] for t in tools or [] if "function" in t)))
        return original(model, messages, tools=tools, think=think, options=options, **kwargs)

    services.ollama.chat_stream = recording_stream
    from engine.agents.chat.turn_phases import prepare
    profiles = []
    begin = prepare.strategy_overrides.begin_turn

    async def recorded_begin(*args, **kwargs):
        strategies = await begin(*args, **kwargs)
        profiles.append((args[4], strategies.profile))
        return strategies

    prepare.strategy_overrides.begin_turn = recorded_begin

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project), fast_mode=True)
        services.permissions.set_full_access(conversation["id"], True)
        fake.scripts = fix_script()
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=FIRST,
                                                               model=MODEL, language="en")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        calls = len(seen)
        fake.scripts = [{"message": {"content": "You are welcome."}, "done": True}]
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message="Thanks!",
                                                                model=MODEL, language="en")))
        return first, second, calls

    try:
        first, second, calls = asyncio.run(scenario())
    finally:
        prepare.strategy_overrides.begin_turn = begin
    for events in (first, second):
        assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    assert seen and all(model == MODEL for model, _, _ in seen)                  # the chat's model, every request
    assert all(not think for _, think, _ in seen), seen                          # never thinking
    assert profiles[0] == (harness_profile.LEAN, harness_profile.LEAN)          # the coding turn: the lean harness
    coding_tools = {name for _, _, names in seen[:calls] for name in names}
    assert coding_tools and coding_tools <= harness_profile.LEAN_TOOLS | {"recall_context"}, coding_tools
