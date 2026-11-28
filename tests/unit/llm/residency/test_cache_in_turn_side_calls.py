"""
In-turn side calls and the chat's prompt cache (engine/llm/residency/residency.py, "In-turn side calls"; engine/coding/strategies/agentless.py).

  - residency.rewarm_chat_cache auto: after a turn whose side call (reviewer, agentless) overwrote the single slot, the
    chat's prompt is read again once in the background; never when the chat's own step still holds the slot, with a
    second slot, on a model whose cache cannot be cut back, or when a new turn starts first; off = no extra request;
  - turn_entry_prefix: the prompt the previous turn left in the cache, for the same chat only;
  - agent.agentless_extend_chat auto: the safe-mode requests continue that prompt (falling back to the standalone
    prompt when the model answers with tool calls); off = the standalone prompt, byte-identical to before.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.coding.strategies import agentless
from engine.llm.residency import warm_state
from engine.llm.residency.residency import ResidencyPolicy
from engine.llm.residency.warm_state import WarmTracker

MODEL = "chat-model"
FULL_ATTENTION = {"general.architecture": "llama", "llama.block_count": 32, "llama.attention.head_count": 32,
                  "llama.attention.head_count_kv": 8}
HYBRID = {"general.architecture": "qwen35", "qwen35.block_count": 32, "qwen35.full_attention_interval": 4}
PREFIX = {"messages": [{"role": "system", "content": "You are CarlEgid"}, {"role": "user", "content": "fix the bug"},
                       {"role": "assistant", "content": "done"}],
          "tools": [{"type": "function", "function": {"name": "read_file"}}], "options": {"num_ctx": 32768}}


class FakeOllama:
    """Records every request and, like OllamaClient, tells the warm tracker who owns the model's cache."""

    def __init__(self, model_info=None, reply=None):
        self.model_info = model_info or FULL_ATTENTION
        self.reply = reply or {"content": "ok"}
        self.warm = WarmTracker()
        self.requests: list[dict] = []

    async def loaded_models(self, max_age=0):
        return [{"name": MODEL, "size": 4_000_000_000, "size_vram": 4_000_000_000, "context_length": 32768}]

    async def show_model(self, name):
        return {"model_info": self.model_info}

    async def chat(self, model, messages, tools=None, think=None, options=None):
        self.warm.started(model)
        self.requests.append({"model": model, "messages": messages, "tools": tools, "options": options,
                              "main": warm_state.is_main_call()})
        return dict(self.reply)


def policy(client, **kwargs):
    defaults = dict(enabled=True, idle_seconds=0, defer_side_calls=True, chat_quiet_seconds=60,
                    extend_chat_prefix="auto", slots_probe=lambda: 1, rewarm_chat_cache="auto")
    return ResidencyPolicy(client, **{**defaults, **kwargs})


async def provider():
    return {key: (list(value) if isinstance(value, list) else dict(value)) for key, value in PREFIX.items()}


async def a_turn(residency, client, side_call: bool, conversation: str = "chat-1"):
    """One chat turn: its own step, optionally a side call of the turn (no main step), then the end of the turn."""
    warm_state.bind_conversation(conversation)
    residency.turn_started()
    residency.chat_turn_on(MODEL)
    with warm_state.main_call():
        await client.chat(MODEL, [{"role": "user", "content": "step"}])
    if side_call:
        await client.chat(MODEL, [{"role": "user", "content": "reviewer prompt"}])
    residency.register_chat_prefix(MODEL, provider)
    residency.turn_finished(MODEL)
    task = residency._rewarm_tasks.get(MODEL)
    if task is not None:
        await asyncio.wait_for(task, 5)


def rewarms(client) -> list[dict]:
    return [r for r in client.requests if (r["options"] or {}).get("num_predict") == 1]


def test_the_chat_prompt_is_read_again_after_a_side_call_of_the_turn():
    client = FakeOllama()
    residency = policy(client)
    asyncio.run(a_turn(residency, client, side_call=True))
    sent = rewarms(client)
    assert len(sent) == 1
    assert sent[0]["messages"] == PREFIX["messages"] and sent[0]["tools"] == PREFIX["tools"]
    assert sent[0]["options"] == {"num_ctx": 32768, "num_predict": 1}        # the chat's context: no reload
    assert sent[0]["main"] and client.warm.is_warm("chat-1", MODEL)            # the chat is warm again


def test_no_re_read_when_nothing_overwrote_the_slot_or_the_switch_is_off():
    client = FakeOllama()
    asyncio.run(a_turn(policy(client), client, side_call=False))
    assert not rewarms(client)
    client = FakeOllama()
    asyncio.run(a_turn(policy(client, rewarm_chat_cache="off"), client, side_call=True))
    assert not rewarms(client) and len(client.requests) == 2                  # off: exactly the turn's requests


def test_no_re_read_with_a_second_slot_or_a_cache_that_cannot_be_cut_back():
    client = FakeOllama()
    asyncio.run(a_turn(policy(client, slots_probe=lambda: 2), client, side_call=True))
    assert not rewarms(client)
    client = FakeOllama(HYBRID)
    asyncio.run(a_turn(policy(client), client, side_call=True))
    assert not rewarms(client)


def test_a_new_turn_cancels_a_re_read_still_waiting():
    client = FakeOllama()
    residency = policy(client)

    async def scenario():
        warm_state.bind_conversation("chat-1")
        residency.turn_started()
        residency.chat_turn_on(MODEL)
        await client.chat(MODEL, [{"role": "user", "content": "reviewer prompt"}])
        residency.register_chat_prefix(MODEL, provider)
        task = residency._rewarm_tasks[MODEL]
        residency.chat_turn_on(MODEL)                      # the user wrote again before the turn ended
        await asyncio.sleep(0.05)
        return task

    task = asyncio.run(scenario())
    assert task.cancelled() and not rewarms(client)


def test_turn_entry_prefix_is_the_same_chats_cached_prompt_only():
    client = FakeOllama()
    residency = policy(client)

    async def scenario(next_conversation: str):
        await a_turn(residency, client, side_call=False)
        warm_state.bind_conversation(next_conversation)
        residency.turn_started()
        residency.chat_turn_on(MODEL)
        try:
            return await residency.turn_entry_prefix(MODEL)
        finally:
            residency.turn_finished(MODEL)

    assert asyncio.run(scenario("chat-1")) == PREFIX
    assert asyncio.run(scenario("chat-2")) is None                            # never another chat's history
    residency.extend_chat_prefix = "off"
    assert asyncio.run(scenario("chat-1")) is None


class FakeLoop:
    def __init__(self, client, residency, extend: str):
        agent = SimpleNamespace(agentless_extend_chat=extend)
        self._services = SimpleNamespace(settings=SimpleNamespace(agent=agent), residency=residency, ollama=client)
        self._config = SimpleNamespace(model=SimpleNamespace(name=MODEL, context_length=32768))


def agentless_request(extend: str, reply=None) -> list[dict]:
    client = FakeOllama(reply=reply)
    residency = policy(client, rewarm_chat_cache="off")

    async def scenario():
        await a_turn(residency, client, side_call=False)
        residency.turn_started()
        residency.chat_turn_on(MODEL)
        client.requests.clear()
        return await agentless._ask(FakeLoop(client, residency, extend), "Fix it as SEARCH/REPLACE", 0.4, 902, 1400)

    asyncio.run(scenario())
    return client.requests


def test_agentless_requests_continue_the_chat_prompt_when_on():
    requests = agentless_request("auto")
    assert len(requests) == 1
    sent = requests[0]
    assert sent["messages"][:3] == PREFIX["messages"] and sent["tools"] == PREFIX["tools"]
    assert sent["messages"][3] == {"role": "user", "content": "Fix it as SEARCH/REPLACE"}
    assert sent["options"]["num_ctx"] == 32768 and sent["options"]["temperature"] == 0.4
    assert sent["options"]["seed"] == 902 and sent["options"]["num_predict"] == 1400


def test_agentless_standalone_prompt_when_off_or_when_the_continuation_answers_with_tools():
    off = agentless_request("off")
    assert len(off) == 1 and off[0]["messages"] == [{"role": "user", "content": "Fix it as SEARCH/REPLACE"}]
    assert off[0]["tools"] is None and off[0]["options"]["num_ctx"] == 4096
    tools = agentless_request("auto", reply={"content": "", "tool_calls": [{"function": {"name": "read_file"}}]})
    assert len(tools) == 2 and tools[1]["messages"] == off[0]["messages"] and tools[1]["options"] == off[0]["options"]
