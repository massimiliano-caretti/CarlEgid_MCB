"""
D86: side calls never wipe the prompt cache of an active chat (engine/llm/residency/residency.py, "Chat cache").

  - between two turns of an active chat no side request (title, memory extraction...) reaches the chat's model;
  - the deferred work runs once the chat is quiet;
  - (a) on a full-attention model a side call continues the chat's own prompt at once (prefix untouched);
  - (b) with a second Ollama slot nothing waits;
  - the quiet time adapts to the user's reply gaps.
"""

from __future__ import annotations

import asyncio
import time

import pytest

from engine.llm.context.kv_cache import cache_can_be_cut_back
from engine.llm.residency.residency import (CHAT_QUIET_DEFAULT_S, AuxChoice, PrefixNotUsable, ResidencyPolicy, side_chat)


@pytest.fixture(autouse=True)
def _no_chat_left_bound():
    yield
    from engine.llm.residency import warm_state

    warm_state.bind_conversation(None)            # a chat bound by a test never leaks into the next one


CHAT_MODEL = "chat-model"
FULL_ATTENTION = {"general.architecture": "llama", "llama.block_count": 32, "llama.attention.head_count": 32,
                  "llama.attention.head_count_kv": 8}
HYBRID = {"general.architecture": "qwen35", "qwen35.block_count": 32, "qwen35.full_attention_interval": 4}


class FakeOllama:
    def __init__(self, model_info=None):
        self.model_info = model_info or FULL_ATTENTION
        self.requests: list[dict] = []

    async def loaded_models(self, max_age=0):
        return [{"name": CHAT_MODEL, "size": 4_000_000_000, "size_vram": 4_000_000_000, "context_length": 32768}]

    async def show_model(self, name):
        return {"model_info": self.model_info}

    async def chat(self, model, messages, tools=None, think=None, options=None):
        self.requests.append({"model": model, "messages": messages, "tools": tools, "options": options})
        return {"content": "A title"}


def policy(client, **kwargs):
    defaults = dict(enabled=True, idle_seconds=0, defer_side_calls=True, chat_quiet_seconds=0.15,
                    extend_chat_prefix="off", slots_probe=lambda: 1)
    return ResidencyPolicy(client, **{**defaults, **kwargs})


def title_job(client):
    async def job(choice):
        return (await side_chat(client, choice, "Title of this chat?", {"num_predict": 30}))["content"]
    return job


def test_side_call_waits_while_the_chat_turn_runs_and_runs_when_quiet():
    client = FakeOllama()
    residency = policy(client)

    async def scenario():
        residency.turn_started()
        residency.chat_turn_on(CHAT_MODEL)
        task = asyncio.create_task(residency.run_aux(CHAT_MODEL, title_job(client), main_model=CHAT_MODEL))
        await asyncio.sleep(0.3)
        assert not client.requests and not task.done()          # turn running: nothing on the chat's model
        residency.turn_finished(CHAT_MODEL)
        await asyncio.sleep(0.05)
        assert not client.requests                               # ended, but not quiet yet
        started = time.monotonic()
        result = await asyncio.wait_for(task, 5)
        return result, time.monotonic() - started

    result, waited = asyncio.run(scenario())
    assert result == "A title" and len(client.requests) == 1 and waited >= 0.05
    assert client.requests[0]["messages"] == [{"role": "user", "content": "Title of this chat?"}]


def test_nothing_changes_without_the_switch_or_with_a_second_slot():
    for residency in (policy(FakeOllama(), defer_side_calls=False), policy(FakeOllama(), slots_probe=lambda: 2),
                      policy(FakeOllama(), enabled=False)):
        residency.turn_started()
        residency.chat_turn_on(CHAT_MODEL)
        assert not residency.holds_chat_cache(CHAT_MODEL)
    # second_slot "off": the second slot is not relied on
    residency = policy(FakeOllama(), slots_probe=lambda: 2, second_slot="off")
    residency.chat_turn_on(CHAT_MODEL)
    assert residency.holds_chat_cache(CHAT_MODEL)


def test_an_unloaded_model_has_no_cache_to_keep():
    class Unloaded(FakeOllama):
        async def loaded_models(self, max_age=0):
            return []

    client = Unloaded()
    residency = policy(client)
    residency.chat_turn_on(CHAT_MODEL)
    assert asyncio.run(residency.run_aux(CHAT_MODEL, title_job(client))) == "A title"


def chat_prefix():
    return {"messages": [{"role": "system", "content": "You are CarlEgid"}, {"role": "user", "content": "hi"},
                         {"role": "assistant", "content": "hello"}],
            "tools": [{"type": "function", "function": {"name": "read_file"}}], "options": {"num_ctx": 32768}}


def test_full_attention_model_continues_the_chat_prompt_at_once():
    from engine.llm.residency import warm_state

    warm_state.bind_conversation("c1")               # the side call of the same chat (never another chat's prompt)
    client = FakeOllama(FULL_ATTENTION)
    residency = policy(client, extend_chat_prefix="auto", chat_quiet_seconds=60)
    residency.turn_started()
    residency.chat_turn_on(CHAT_MODEL)

    async def provider():
        return chat_prefix()

    residency.register_chat_prefix(CHAT_MODEL, provider)
    result = asyncio.run(asyncio.wait_for(residency.run_aux(CHAT_MODEL, title_job(client), extendable=True), 5))
    assert result == "A title"
    sent = client.requests[0]
    prefix = chat_prefix()
    assert sent["messages"][:3] == prefix["messages"]                       # the chat's prompt, untouched ...
    assert sent["messages"][3] == {"role": "user", "content": "Title of this chat?"}   # ... plus the request
    assert sent["tools"] == prefix["tools"] and sent["options"]["num_ctx"] == 32768


def test_hybrid_model_or_unusable_continuation_is_deferred():
    async def provider():
        return chat_prefix()

    from engine.llm.residency import warm_state

    warm_state.bind_conversation("c1")
    hybrid = FakeOllama(HYBRID)
    residency = policy(hybrid, extend_chat_prefix="auto", chat_quiet_seconds=0.1)
    residency.chat_turn_on(CHAT_MODEL)
    residency.register_chat_prefix(CHAT_MODEL, provider)
    residency.turn_finished(CHAT_MODEL)
    asyncio.run(residency.run_aux(CHAT_MODEL, title_job(hybrid), extendable=True))
    assert hybrid.requests[0]["messages"] == [{"role": "user", "content": "Title of this chat?"}]   # standalone, later

    class ToolCaller(FakeOllama):
        async def chat(self, model, messages, tools=None, think=None, options=None):
            await super().chat(model, messages, tools, think, options)
            return {"content": "", "tool_calls": [{"function": {"name": "read_file"}}]} if tools else {"content": "T"}

    caller = ToolCaller(FULL_ATTENTION)
    residency = policy(caller, extend_chat_prefix="auto", chat_quiet_seconds=0.1)
    residency.chat_turn_on(CHAT_MODEL)
    residency.register_chat_prefix(CHAT_MODEL, provider)
    residency.turn_finished(CHAT_MODEL)
    assert asyncio.run(residency.run_aux(CHAT_MODEL, title_job(caller), extendable=True)) == "T"
    assert len(caller.requests) == 2 and caller.requests[1]["tools"] is None      # continuation refused -> deferred


def test_side_chat_raises_on_an_unusable_continuation():
    class Silent(FakeOllama):
        async def chat(self, *args, **kwargs):
            return {"content": "  "}

    with pytest.raises(PrefixNotUsable):
        asyncio.run(side_chat(Silent(), AuxChoice(CHAT_MODEL, {}, "chat prefix", chat_prefix()), "x"))


def test_cache_can_be_cut_back_only_on_full_attention():
    assert cache_can_be_cut_back(FULL_ATTENTION)
    assert not cache_can_be_cut_back(HYBRID)
    assert not cache_can_be_cut_back({**FULL_ATTENTION, "llama.attention.sliding_window": 4096})
    assert not cache_can_be_cut_back({"general.architecture": "mamba", "mamba.block_count": 24, "mamba.ssm.conv_kernel": 4})
    assert not cache_can_be_cut_back({})


def test_quiet_time_adapts_to_the_reply_gaps():
    residency = policy(FakeOllama(), chat_quiet_seconds=0, idle_seconds=45)
    assert residency.quiet_seconds() == CHAT_QUIET_DEFAULT_S
    residency._reply_gaps = [20.0, 30.0, 40.0, 50.0, 200.0]
    assert residency.quiet_seconds() == pytest.approx(60.0)            # p75 (50 s) x 1.2
    residency._reply_gaps = [5.0] * 10
    assert residency.quiet_seconds() == 45                              # never below idle_seconds
    residency._reply_gaps = [3000.0] * 10
    assert residency.quiet_seconds() == 600                             # capped


# --------------------------------------------------------------------------- #
# Through the real ChatRunner: two turns back to back, then idle
# --------------------------------------------------------------------------- #

def test_no_side_call_between_two_turns_and_deferred_work_runs_when_idle(services):
    from engine.agents.chat.runner import ChatRunner
    from engine.llm.catalogue.model_registry import ModelInfo
    from tests.unit.llm.context.test_turn_prefix_extension import MODEL, RecordingModel, drain, offline, text_chunk
    from engine.agents.chat.runner import ChatTurnRequest

    recorder = RecordingModel([text_chunk("Owls can turn their heads 270 degrees."),
                               text_chunk("Penguins cannot fly.")])
    offline(services, ModelInfo(name=MODEL, capabilities=["tools"], context_length=65536), recorder, num_ctx=32768)
    services.settings.memory.auto_extract = True
    services.memory_extractor._model = MODEL                               # title and memory on the chat's model
    services.title_generator._model = MODEL
    del services.title_generator.generate                                  # the real title generator

    async def loaded(*args, **kwargs):
        return [{"name": MODEL, "size": 4_000_000_000, "size_vram": 4_000_000_000, "context_length": 32768}]

    services.ollama.loaded_models = loaded
    residency = services.residency
    residency.idle_seconds, residency.chat_quiet_seconds, residency.extend_chat_prefix = 0, 3600, "off"
    cid = services.conversations.create_conversation()["id"]
    runner = ChatRunner(services)

    def request(text):
        return ChatTurnRequest(conversation_id=cid, message=text, model=MODEL, language="en", verification="off")

    async def scenario():
        await drain(runner.stream_turn(request("Tell me something surprising about owls, in two lines.")))
        end_of_first = len(recorder.requests)
        await asyncio.sleep(0.2)
        await drain(runner.stream_turn(request("And about penguins? Two lines as well.")))
        between = recorder.requests[end_of_first:]
        pending = [task for task in runner._background if not task.done()]
        assert pending                                                     # title + memory extraction, waiting
        residency.chat_quiet_seconds = 0.05                                # the chat goes quiet
        await asyncio.wait_for(asyncio.gather(*pending, return_exceptions=True), 10)
        return end_of_first, between

    end_of_first, between = asyncio.run(scenario())
    # Between the last request of turn 1 and the first of turn 2: nothing (turn 2 starts with its own step)
    assert between and between[0]["kind"] == "step"
    side = [r for r in recorder.requests if r["kind"] == "side"]
    prompts = [r["messages"][-1]["content"] for r in side]
    assert any("title" in p.lower() for p in prompts)                      # the deferred work ran once idle
    assert len(side) >= 3                                                  # title + 2 memory extractions
    assert all(recorder.requests.index(r) > end_of_first for r in side)
    last_step = max(i for i, r in enumerate(recorder.requests) if r["kind"] == "step")
    assert all(recorder.requests.index(r) > last_step for r in side)       # after BOTH turns, never in between
