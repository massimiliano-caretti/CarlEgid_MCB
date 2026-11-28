"""
One context size per turn and a warm-up at the size the turns need (engine/llm/context/turn_context_pin.py).

  1. inside a running turn a model evicted and planned again keeps the turn's context (never smaller), grows when
     the prompt needs it, and the pins end with the last turn; off = every call planned on its own (as before);
  2. a model reloaded smaller during the turn is sent back to the pinned size once (no ping-pong);
  3. the largest need of every turn is learned and persisted; the warm-up plans with its 90th percentile;
  4. the real ChatRunner opens and closes the planner's turn around every turn.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.llm.residency import memory_planner as mp
from engine.llm.residency.memory_planner import ContextPolicy, GpuMemory, MemoryPlanner
from engine.llm.catalogue.model_registry import ModelInfo
from engine.llm.context.turn_context_pin import NEEDS_FILE, ContextNeeds, percentile

MB = 1024 * 1024
QWEN3_MOE = {"general.architecture": "qwen3moe", "qwen3moe.block_count": 48, "qwen3moe.attention.head_count": 32,
             "qwen3moe.attention.head_count_kv": 4, "qwen3moe.attention.key_length": 128,
             "qwen3moe.attention.value_length": 128, "qwen3moe.embedding_length": 2048,
             "qwen3moe.context_length": 262144, "qwen3moe.expert_count": 128, "qwen3moe.expert_used_count": 8}
CODER = ModelInfo(name="qwen3-coder:30b", capabilities=["tools"], context_length=262144, size_bytes=17697 * MB,
                  parameter_size="30.5B", family="qwen3moe")


def run(coroutine):
    return asyncio.run(coroutine)


@pytest.fixture(autouse=True)
def f16_cache(monkeypatch):
    monkeypatch.setattr(mp.policy, "ollama_kv_cache_type", lambda: "f16")
    monkeypatch.setattr(mp.policy, "ollama_num_parallel", lambda: 1)


class FakeClient:
    def __init__(self):
        self.running: list[dict] = []

    async def list_running(self):
        return list(self.running)

    async def show_model(self, name):
        return {"model_info": QWEN3_MOE, "tensors": []}

    async def list_models(self):
        return []


def planner_for(client, policy=None, tmp_path=None):
    planner = MemoryPlanner(client, 16384, policy=policy or ContextPolicy(),
                            overrides_file=(tmp_path / "ctx.json") if tmp_path else None)
    planner._gpu_cache = (1e18, GpuMemory(8192, 1048, 7144, True))
    planner.ram = lambda: {"total_mb": 64000, "available_mb": 50000}
    return planner


def evicted(planner, client):
    """The model left the GPU between two steps (another model, a side job): /api/ps no longer lists it."""
    client.running = []
    planner._running_cache = None


# --------------------------------------------------------------------------- #
# 1. The pin
# --------------------------------------------------------------------------- #

def test_inside_a_turn_the_context_never_shrinks_and_ends_with_the_turn():
    """The turn pin alone (performance.one_context_per_model off: between turns a fresh plan, as before)."""
    client = FakeClient()
    planner = planner_for(client, policy=ContextPolicy(one_context=False))
    # Outside a turn (as before): a call with a small prompt gets the VRAM-sized context
    assert run(planner.options_for(CODER, 16384))["num_ctx"] == 12288
    planner._decisions.clear()
    planner.turn_opened()
    first = run(planner.options_for(CODER, 16384, min_ctx=20480))["num_ctx"]
    assert first == 28672                                        # what the first step's prompt needs, with headroom
    evicted(planner, client)
    # Planned again after the eviction: the fresh plan would be 12288 (the traced turns went 44k -> 32k -> 40k)
    assert run(planner.options_for(CODER, 16384))["num_ctx"] == first
    assert planner.context_decisions()[CODER.name]["limit"] == "turn"
    evicted(planner, client)
    grown = run(planner.options_for(CODER, 16384, min_ctx=40000))["num_ctx"]
    assert grown > first                                         # the prompt needs more: it grows, as before
    evicted(planner, client)
    assert run(planner.options_for(CODER, 16384, min_ctx=20480))["num_ctx"] == grown
    planner.turn_closed()
    evicted(planner, client)
    assert run(planner.options_for(CODER, 16384))["num_ctx"] == 12288      # the next turn is planned afresh


def test_concurrent_turns_keep_the_pin_until_the_last_one_ends():
    client = FakeClient()
    planner = planner_for(client, policy=ContextPolicy(one_context=False))
    planner.turn_opened()
    planner.turn_opened()
    pinned = run(planner.options_for(CODER, 16384, min_ctx=20480))["num_ctx"]
    planner.turn_closed()
    evicted(planner, client)
    assert run(planner.options_for(CODER, 16384))["num_ctx"] == pinned
    planner.turn_closed()
    evicted(planner, client)
    assert run(planner.options_for(CODER, 16384))["num_ctx"] < pinned


def test_off_plans_every_call_on_its_own():
    client = FakeClient()
    planner = planner_for(client, policy=ContextPolicy(pin_turn=False))
    planner.turn_opened()
    assert run(planner.options_for(CODER, 16384, min_ctx=20480))["num_ctx"] == 28672
    evicted(planner, client)
    assert run(planner.options_for(CODER, 16384))["num_ctx"] == 12288        # unchanged behaviour
    planner.turn_closed()


def test_policy_reads_the_performance_settings():
    settings = SimpleNamespace(performance=SimpleNamespace(pin_context_per_turn=False, warm_up_learned_context=False))
    policy = ContextPolicy.from_settings(settings)
    assert policy.pin_turn is False and policy.learned_warm_up is False
    policy = ContextPolicy.from_settings(SimpleNamespace())
    assert policy.pin_turn is True and policy.learned_warm_up is True


# --------------------------------------------------------------------------- #
# 2. A smaller reload during the turn
# --------------------------------------------------------------------------- #

def test_a_model_reloaded_smaller_goes_back_to_the_pinned_size_once():
    client = FakeClient()
    planner = planner_for(client)
    planner.turn_opened()
    pinned = run(planner.options_for(CODER, 16384, min_ctx=20480))["num_ctx"]
    # Another client (an API call, a side job) reloaded it at 12288
    client.running = [{"name": CODER.name, "context_length": 12288, "size": 20000 * MB, "size_vram": 6000 * MB}]
    planner._running_cache = None
    assert run(planner.options_for(CODER, 16384))["num_ctx"] == pinned
    assert planner._reload_to[CODER.name] == pinned
    # The next call still sees the old /api/ps entry: the pinned size, not 12288 again
    planner._running_cache = None
    assert run(planner.options_for(CODER, 16384))["num_ctx"] == pinned
    planner.turn_closed()


# --------------------------------------------------------------------------- #
# 3. Learned needs and the warm-up
# --------------------------------------------------------------------------- #

def test_percentile_and_the_needs_store(tmp_path):
    assert percentile([], 0.9) is None
    assert percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 0.9) == 9
    store = ContextNeeds(tmp_path / NEEDS_FILE)
    store.add({"m": 20000})
    store.add({"m": 45056})
    assert store.typical("m") is None                            # fewer than NEEDS_MIN_SAMPLES turns
    store.add({"m": 30000})
    assert store.typical("m") == 45056
    assert ContextNeeds(tmp_path / NEEDS_FILE).typical("m") == 45056          # persisted across restarts
    (tmp_path / "broken.json").write_text("{not json")
    assert ContextNeeds(tmp_path / "broken.json").typical("m") is None


def test_the_largest_need_of_each_turn_is_learned(tmp_path):
    client = FakeClient()
    planner = planner_for(client, tmp_path=tmp_path)
    for need in (30000, 41000, 20000):
        planner.turn_opened()
        run(planner.options_for(CODER, 16384, min_ctx=12000))
        run(planner.options_for(CODER, 16384, min_ctx=need))
        planner.turn_closed()
    assert planner.typical_need(CODER.name) == 41000
    run(planner.options_for(CODER, 16384, min_ctx=90000))         # outside a turn (an API call): not a turn need
    assert planner.typical_need(CODER.name) == 41000
    assert (tmp_path / NEEDS_FILE).is_file()
    off = planner_for(client, policy=ContextPolicy(learned_warm_up=False), tmp_path=tmp_path)
    assert off.typical_need(CODER.name) is None


def _warm_up_services(typical):
    from engine.llm.catalogue.model_registry import ModelInfo as Info

    model = Info(name="qwen3.5:4b", capabilities=["tools"], context_length=262144, size_bytes=3232 * MB, source="ollama")
    asked = []

    async def get(name):
        return model

    async def options_for(model_info, requested, min_ctx=0):
        asked.append(min_ctx)
        return {"num_ctx": max(min_ctx, 16384)}

    async def chat(name, messages, options=None):
        return {}

    async def fits(name):
        return True

    planner = SimpleNamespace(options_for=options_for, typical_need=lambda name: typical)
    services = SimpleNamespace(
        models=SimpleNamespace(get=get), residency=SimpleNamespace(fits_alongside=fits, invalidate=lambda: None),
        tools=SimpleNamespace(select=lambda names, computer_access=True: []), memory_planner=planner,
        context_builder=SimpleNamespace(context_window=lambda m: 16384), ollama=SimpleNamespace(chat=chat))
    return services, asked


def test_the_warm_up_plans_with_what_the_turns_needed():
    from engine.app import warm_up

    services, asked = _warm_up_services(45056)
    assert run(warm_up.load_model(services, "qwen3.5:4b"))
    assert asked == [45056]                                      # not the typical first prompt (~28k planned)
    services, asked = _warm_up_services(None)                    # not learned yet, or the setting off
    assert run(warm_up.load_model(services, "qwen3.5:4b"))
    assert asked and asked[0] < 45056
    typical_first_prompt = asked[0]
    services, asked = _warm_up_services(1000)                    # smaller than a first prompt: never below it
    assert run(warm_up.load_model(services, "qwen3.5:4b"))
    assert asked == [typical_first_prompt]


# --------------------------------------------------------------------------- #
# 4. ChatRunner glue
# --------------------------------------------------------------------------- #

def test_chat_runner_opens_and_closes_the_planner_turn(services, monkeypatch):
    import json

    import httpx

    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
    from engine.llm.backends import ollama_client as module

    def handler(request: httpx.Request) -> httpx.Response:
        lines = [{"message": {"content": "Hello."}}, {"done": True, "eval_count": 4, "prompt_eval_count": 50}]
        return httpx.Response(200, content="\n".join(json.dumps(x) for x in lines).encode())

    real = httpx.AsyncClient
    monkeypatch.setattr(module.httpx, "AsyncClient", lambda *a, **k: real(*a, transport=httpx.MockTransport(handler), **k))
    model = ModelInfo(name="m-test", capabilities=["tools"], context_length=8192)
    planner = services.memory_planner
    seen_inside: list[int] = []

    async def get_model(name):
        return model if name == "m-test" else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        seen_inside.append(planner._turns_active)       # every plan of the turn happens inside the planner's turn
        return {"num_ctx": 8192}

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    services.models.get = get_model
    services.models.list_models = nothing
    services.long_term_memory.search = nothing
    planner.options_for = options_for
    services.tool_selector.select = nothing
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.recall = None
    services.skills = None
    services.ollama.embed = nothing
    cid = services.conversations.create_conversation()["id"]
    runner = ChatRunner(services)

    async def turn(text):
        events = [json.loads(sse[6:]) async for sse in runner.stream_turn(ChatTurnRequest(
            conversation_id=cid, message=text, model="m-test", effort="fast", language="en"))]
        assert not [e for e in events if e["type"] == "error"], events
        return planner._turns_active

    async def scenario():
        return [await turn("Hi"), await turn("And again")]

    assert asyncio.run(scenario()) == [0, 0]                    # closed after every turn
    assert seen_inside[0] == 1 and seen_inside.count(1) >= 2      # the steps of both turns (side jobs after it: 0)
    assert services.llamacpp._turns_active == 0                   # the llama-server backend followed the turns


# --------------------------------------------------------------------------- #
# 5. Learned growth and the llama-server backend
# --------------------------------------------------------------------------- #

def test_the_growth_of_each_turn_is_learned(tmp_path):
    from engine.llm.context.turn_context_pin import GROWTH_FILE

    client = FakeClient()
    planner = planner_for(client, tmp_path=tmp_path)
    for first, last in ((12000, 30000), (12000, 12000), (15000, 41000)):     # one turn of a single step: growth 0
        planner.turn_opened()
        run(planner.options_for(CODER, 16384, min_ctx=first))
        run(planner.options_for(CODER, 16384, min_ctx=last))
        planner.turn_closed()
    assert planner.typical_growth(CODER.name) == 26000
    assert planner.typical_need(CODER.name) == 41000                          # the needs are learned as before
    run(planner.options_for(CODER, 16384, min_ctx=90000))                     # outside a turn: not a turn's growth
    assert planner.typical_growth(CODER.name) == 26000
    assert ContextNeeds(tmp_path / GROWTH_FILE, minimum=0).typical(CODER.name) == 26000   # zeros kept, persisted
    assert ContextNeeds(tmp_path / GROWTH_FILE).typical(CODER.name) is None  # read as needs: only 2 positive samples
    assert planner_for(client).typical_growth(CODER.name) is None            # not learned yet


def test_the_planner_tells_the_backend_about_the_turns():
    planner = planner_for(FakeClient())
    seen: list[str] = []
    planner.yarn_backend = SimpleNamespace(turn_opened=lambda: seen.append("open"),
                                           turn_closed=lambda: seen.append("close"))
    planner.turn_opened()
    planner.turn_closed()
    assert seen == ["open", "close"]
    planner.yarn_backend = None                                               # no backend attached: nothing happens
    planner.turn_opened()
    planner.turn_closed()
    assert planner._turns_active == 0
