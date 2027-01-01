"""
Adaptive context window, adaptive reply reserve, trim thresholds and optional YaRN extension.

  1. KV cache bytes per token from the architecture (/api/show model_info and tensor shapes): Llama-, Qwen-,
     Gemma-like (sliding window), hybrid recurrent models; the cache type halves (q8_0) the size;
  2. the chosen context for synthetic machines: 8 GB GPU with a 30B MoE partly on the CPU, 24 GB GPU with a 7B,
     CPU only (RAM and prefill speed); caps, floors, the prompt that needs more, stability rules;
  3. the reply reserve follows the kind of turn and the truncation guard (prompt + reserve <= num_ctx) holds
     for random sizes;
  4. trim thresholds (0.90 / 0.70) with block trims;
  5. YaRN decision matrix (native < needed & supported -> llama-server flags; VRAM-bound -> no; unsupported -> no);
  6. a multi-turn chat through the real ChatRunner with a fake model and the real planner.
"""

from __future__ import annotations

import asyncio
import copy
import json
import random
import sys
from types import SimpleNamespace

import pytest

from engine.agents.loop import agent_loop as al
from engine.llm.context import context_builder as cb
from engine.llm.residency import memory_planner as mp
from engine.llm.context.context_builder import (
    CHAT_REPLY_TOKENS, CODING_REPLY_TOKENS, LONG_WRITE_REPLY_TOKENS, REPLY_RESERVE_FLOOR, SIDE_REQUEST_TOKENS,
    THINKING_REPLY_TOKENS,
    ContextBuilder, WindowState, estimate_text_tokens, estimate_tokens, expected_reply_tokens, plan_window,
    reply_reserve,
)
from engine.llm.residency.memory_planner import (
    ContextPolicy, GpuMemory, MemoryPlanner, attention_widths_from_tensors, decide_yarn, kv_bytes_per_token,
    kv_layout, parameter_billions, parse_quality_caps, plan_context, quality_cap, yarn_supported,
)
from engine.llm.catalogue.model_registry import ModelInfo

MB = 1024 * 1024
GB = 1024 * MB


def run(coroutine):
    return asyncio.run(coroutine)


# --------------------------------------------------------------------------- #
# Sample architectures (as /api/show reports them)
# --------------------------------------------------------------------------- #

LLAMA_8B = {"general.architecture": "llama", "llama.block_count": 32, "llama.attention.head_count": 32,
            "llama.attention.head_count_kv": 8, "llama.embedding_length": 4096, "llama.context_length": 131072}
QWEN3_MOE = {"general.architecture": "qwen3moe", "qwen3moe.block_count": 48, "qwen3moe.attention.head_count": 32,
             "qwen3moe.attention.head_count_kv": 4, "qwen3moe.attention.key_length": 128,
             "qwen3moe.attention.value_length": 128, "qwen3moe.embedding_length": 2048,
             "qwen3moe.context_length": 262144, "qwen3moe.expert_count": 128, "qwen3moe.expert_used_count": 8}
QWEN25_7B = {"general.architecture": "qwen2", "qwen2.block_count": 28, "qwen2.attention.head_count": 28,
             "qwen2.attention.head_count_kv": 4, "qwen2.embedding_length": 3584, "qwen2.context_length": 32768}
# Qwen3.5-like hybrid: 1 attention layer every 4 (the others recurrent); /api/show without verbose omits the
# per-layer head_count_kv array (null): the K/V tensor shapes say the truth
QWEN35_HYBRID = {"general.architecture": "qwen35", "qwen35.block_count": 32, "qwen35.attention.head_count": 16,
                 "qwen35.attention.head_count_kv": None, "qwen35.attention.key_length": 256,
                 "qwen35.attention.value_length": 256, "qwen35.embedding_length": 2560,
                 "qwen35.full_attention_interval": 4, "qwen35.ssm.state_size": 128, "qwen35.context_length": 262144,
                 "qwen35.vision.attention.head_count": 16, "qwen35.vision.block_count": 24}
QWEN35_TENSORS = [{"name": f"blk.{i}.attn_{kind}.weight", "shape": [2560, 1024]}
                  for i in range(3, 32, 4) for kind in ("k", "v")] + [{"name": "blk.0.ssm_a", "shape": [32]}]
GEMMA3 = {"general.architecture": "gemma3", "gemma3.block_count": 12, "gemma3.attention.head_count": 8,
          "gemma3.attention.head_count_kv": 4, "gemma3.attention.key_length": 256,
          "gemma3.attention.value_length": 256, "gemma3.embedding_length": 2560,
          "gemma3.attention.sliding_window": 1024, "gemma3.context_length": 131072}


# --------------------------------------------------------------------------- #
# 1. KV cache bytes per token
# --------------------------------------------------------------------------- #

def test_kv_bytes_per_token_llama_and_qwen():
    assert kv_bytes_per_token(LLAMA_8B, "f16") == 32 * 8 * (128 + 128) * 2            # 128 KB per token
    assert kv_bytes_per_token(QWEN3_MOE, "f16") == 48 * 4 * (128 + 128) * 2           # 96 KB
    assert kv_bytes_per_token(QWEN25_7B, "f16") == 28 * 4 * (128 + 128) * 2           # 56 KB (head = 3584 / 28)


def test_kv_cache_type_halves_the_size():
    f16 = kv_bytes_per_token(QWEN3_MOE, "f16")
    assert kv_bytes_per_token(QWEN3_MOE, "q8_0") == pytest.approx(f16 * 1.0625 / 2)
    assert kv_bytes_per_token(QWEN3_MOE, "q4_0") == pytest.approx(f16 * 0.5625 / 2)


def test_kv_hybrid_model_counts_only_the_attention_layers():
    widths = attention_widths_from_tensors(QWEN35_TENSORS)
    assert sorted(widths) == list(range(3, 32, 4)) and set(widths.values()) == {2048}
    exact = kv_layout(QWEN35_HYBRID, "f16", widths)
    assert exact.per_token == 8 * 2048 * 2                                              # 32 KB per token
    # Without the tensor list: the interval says which layers attend (KV heads unknown: the safe upper bound)
    estimated = kv_layout(QWEN35_HYBRID, "f16")
    assert estimated.per_token >= exact.per_token and estimated.known
    # The per-layer array (verbose /api/show) gives the exact size too
    info = {**QWEN35_HYBRID, "qwen35.attention.head_count_kv": [0, 0, 0, 4] * 8}
    assert kv_layout(info, "f16").per_token == exact.per_token
    # The vision tower keys never count as text layers
    assert mp.architecture_of({k: v for k, v in QWEN35_HYBRID.items() if k != "general.architecture"}) == "qwen35"


def test_kv_sliding_window_layers_stop_growing():
    layout = kv_layout(GEMMA3, "f16")
    per_layer = 4 * 512 * 2
    # gemma3: one global layer every 6 (layers 5 and 11), the other 10 keep only the 1024-token window
    assert layout.global_bytes_per_token == 2 * per_layer and layout.window_bytes_per_token == 10 * per_layer
    assert layout.window == 1024
    assert layout.bytes_for(32768) == 2 * per_layer * 32768 + 10 * per_layer * 1024
    assert layout.bytes_for(512) == 12 * per_layer * 512
    # Explicit per-layer pattern in the GGUF
    pattern = {**GEMMA3, "gemma3.attention.sliding_window_pattern": [True, False] * 6}
    assert kv_layout(pattern, "f16").global_bytes_per_token == 6 * per_layer
    # Unknown architecture with a window: every layer counted as global (safe side)
    unknown = {**{k.replace("gemma3", "newarch"): v for k, v in GEMMA3.items()}, "general.architecture": "newarch"}
    assert kv_layout(unknown, "f16").global_bytes_per_token == 12 * per_layer


def test_kv_unknown_architecture_uses_the_fallback():
    layout = kv_layout({}, "f16")
    assert not layout.known and layout.per_token == mp.FALLBACK_KV_BYTES_PER_TOKEN
    assert kv_layout({}, "q8_0").per_token < layout.per_token


def test_parameters_and_quality_caps():
    assert parameter_billions(ModelInfo(name="a", parameter_size="30.5B")) == pytest.approx(30.5)
    assert parameter_billions(ModelInfo(name="b", parameter_size="566.70M")) == pytest.approx(0.5667)
    assert parameter_billions(ModelInfo(name="c", size_bytes=6 * 10 ** 9)) == pytest.approx(10)
    assert quality_cap(4.0) == 32768 and quality_cap(4.7) == 65536 and quality_cap(30.5) == 131072
    caps = parse_quality_caps({"8": 16384, "any": 65536})
    assert quality_cap(7, caps) == 16384 and quality_cap(70, caps) == 65536
    assert parse_quality_caps(None) == mp.DEFAULT_QUALITY_CAPS


# --------------------------------------------------------------------------- #
# 2. The chosen context
# --------------------------------------------------------------------------- #

def layout(info, cache="f16", tensors=None):
    return kv_layout(info, cache, attention_widths_from_tensors(tensors) if tensors else None)


def test_8gb_gpu_with_a_30b_moe_partly_on_the_cpu():
    kv = layout(QWEN3_MOE)
    common = dict(weights_mb=17697, kv=kv, native=262144, cap=131072, floor=8192, gpu_budget_mb=7144 - 922,
                  ram_budget_mb=40000, billions=30.5)
    plan = plan_context(**common)
    base = mp.gpu_layers_for(8192, weights_mb=17697, layers=48, kv=kv, budget_mb=7144 - 922)
    assert 0 < base < 49 and plan.gpu_layers == base             # no layer pushed to the CPU by the cache
    assert plan.limit == "vram" and plan.num_ctx % 4096 == 0 and 8192 <= plan.num_ctx < 32768
    bigger = mp.gpu_layers_for(plan.num_ctx + 4096, weights_mb=17697, layers=48, kv=kv, budget_mb=7144 - 922)
    assert bigger < base                                         # one more step would push a layer out
    # A compressed cache (q8_0) holds about twice the tokens in the same room
    compressed = plan_context(**{**common, "kv": layout(QWEN3_MOE, "q8_0"), "floor": 16384})
    assert compressed.num_ctx > plan.num_ctx
    # The prompt needs more: never below it (layers may then go to the CPU)
    needy = plan_context(**common, min_ctx=20480)
    assert needy.num_ctx == 28672 and needy.limit == "prompt"


def test_24gb_gpu_with_a_7b_is_limited_by_the_model_maximum_and_quality():
    kv = layout(QWEN25_7B)
    plan = plan_context(weights_mb=4466, kv=kv, native=32768, cap=quality_cap(7.6), floor=8192,
                        gpu_budget_mb=23000 - 1740, ram_budget_mb=40000, billions=7.6)
    assert plan.num_ctx == 32768 and plan.limit == "native" and plan.gpu_layers == 29
    assert plan.memory_ctx == 65536                              # memory allows the quality cap
    llama = layout(LLAMA_8B)
    plan = plan_context(weights_mb=4700, kv=llama, native=131072, cap=quality_cap(8.0), floor=8192,
                        gpu_budget_mb=23000 - 1740, billions=8.0)
    assert plan.num_ctx == 65536 and plan.limit == "quality"
    assert plan.params == {"size": "8.0B"}


def test_cpu_only_ram_and_speed_caps():
    kv = layout(LLAMA_8B)
    # Plenty of RAM, prefill 400 tokens/s, full re-read under 90 s -> 36000 tokens -> 32768
    plan = plan_context(weights_mb=4700, kv=kv, native=131072, cap=65536, floor=8192, gpu_budget_mb=None,
                        ram_budget_mb=60000, prefill_tps=400, max_reread_s=90, billions=8)
    assert plan.num_ctx == 32768 and plan.limit == "speed" and plan.gpu_layers is None
    # Little RAM: weights 4700 + 128 KB/token of cache + buffers in 8 GB -> RAM-bound
    plan = plan_context(weights_mb=4700, kv=kv, native=131072, cap=65536, floor=8192, gpu_budget_mb=None,
                        ram_budget_mb=8000, prefill_tps=None, billions=8)
    assert plan.limit == "ram" and plan.num_ctx == 20480
    # Slow CPU: never below the floor
    plan = plan_context(weights_mb=4700, kv=kv, native=131072, cap=65536, floor=8192, gpu_budget_mb=None,
                        ram_budget_mb=60000, prefill_tps=20, max_reread_s=90, billions=8)
    assert plan.num_ctx == 8192


def test_caps_and_floors():
    kv = layout(QWEN25_7B)
    # A GPU too small for anything and little RAM: the floor (and the prompt need), never 0
    plan = plan_context(weights_mb=4466, kv=kv, native=32768, cap=65536, floor=8192, gpu_budget_mb=200,
                        ram_budget_mb=4000, billions=7.6)
    assert plan.num_ctx == 8192 and plan.gpu_layers == 0
    # A model whose maximum is below the floor
    plan = plan_context(weights_mb=500, kv=kv, native=4096, cap=32768, floor=8192, gpu_budget_mb=20000, billions=0.5)
    assert plan.num_ctx == 4096
    # The prompt never goes beyond the model maximum
    plan = plan_context(weights_mb=4466, kv=kv, native=32768, cap=65536, floor=8192, gpu_budget_mb=20000,
                        min_ctx=32768, billions=7.6)
    assert plan.num_ctx == 32768


class FakeClient:
    def __init__(self, info=None, tensors=None, models=None):
        self.running: list[dict] = []
        self.info, self.tensors, self.models = info or {}, tensors or [], models or []
        self.shows = 0

    async def list_running(self):
        return list(self.running)

    async def show_model(self, name):
        self.shows += 1
        return {"model_info": self.info, "tensors": self.tensors}

    async def list_models(self):
        return list(self.models)


def planner_for(client, gpu=GpuMemory(8192, 1048, 7144, True), policy=None, ram=None, tmp_path=None):
    planner = MemoryPlanner(client, 16384, policy=policy or ContextPolicy(),
                            overrides_file=(tmp_path / "ctx.json") if tmp_path else None)
    planner._gpu_cache = (1e18, gpu)
    planner.ram = lambda: ram if ram is not None else {"total_mb": 64000, "available_mb": 50000}
    return planner


@pytest.fixture(autouse=True)
def f16_cache(monkeypatch):
    monkeypatch.setattr(mp.policy, "ollama_kv_cache_type", lambda: "f16")
    monkeypatch.setattr(mp.policy, "ollama_num_parallel", lambda: 1)


QWEN35_MODEL = ModelInfo(name="qwen3.5:4b", capabilities=["tools", "vision", "thinking"], context_length=262144,
                         size_bytes=3232 * MB, parameter_size="4.7B", family="qwen35")
CODER_MODEL = ModelInfo(name="qwen3-coder:30b", capabilities=["tools"], context_length=262144,
                        size_bytes=17697 * MB, parameter_size="30.5B", family="qwen3moe")


def test_planner_decides_from_the_model_details_and_says_why():
    client = FakeClient(QWEN35_HYBRID, QWEN35_TENSORS)
    planner = planner_for(client)
    options = run(planner.options_for(QWEN35_MODEL, 16384, min_ctx=20480))
    # Hybrid model not calibrated yet: its analytic KV cost counts 1/0.6 (context_calibration), so on 8 GB the VRAM
    # binds before the quality cap (the plain estimate would say 64k fits whole; on the real GPU it did not)
    assert options["num_ctx"] == 45056
    decision = planner.context_decisions()["qwen3.5:4b"]
    assert decision["limit"] == "vram" and decision["gpu_layers"] == 33 and decision["cost_source"] == "estimated"
    # A big GPU where everything fits: the quality cap, as before
    planner = planner_for(client, gpu=GpuMemory(24576, 1048, 23528, True))
    options = run(planner.options_for(QWEN35_MODEL, 16384, min_ctx=20480))
    assert options["num_ctx"] == 65536                           # quality cap of a 4.7B model
    decision = planner.context_decisions()["qwen3.5:4b"]
    assert decision["limit"] == "quality" and decision["reason"] == "Quality cap for a model of 4.7B"
    assert decision["reason_key"] == "Quality cap for a model of {size}" and decision["gpu_layers"] == 33
    # Decided once per load: loaded with that context, it is adopted (no new /api/show either)
    client.running = [{"name": "qwen3.5:4b", "context_length": 65536, "size": 6 * GB, "size_vram": 6 * GB}]
    planner._running_cache = None
    planner._gpu_cache = (1e18, GpuMemory(8192, 7000, 1192, True))      # its own VRAM is now used
    assert run(planner.options_for(QWEN35_MODEL, 16384, min_ctx=20480))["num_ctx"] == 65536
    assert client.shows == 2                                      # one per planner (the two machines above)


def test_planner_30b_on_8gb_keeps_the_gpu_layers(tmp_path):
    client = FakeClient(QWEN3_MOE)
    planner = planner_for(client, tmp_path=tmp_path)
    options = run(planner.options_for(CODER_MODEL, 16384))
    decision = planner.context_decisions()[CODER_MODEL.name]
    assert decision["limit"] == "vram" and options["num_ctx"] == 12288
    assert decision["reason"].startswith("Largest context that keeps") and decision["gpu_layers"] < 49
    # With the prompt of an agent turn: what it needs, with headroom
    planner = planner_for(client)
    assert run(planner.options_for(CODER_MODEL, 16384, min_ctx=20480))["num_ctx"] == 28672
    # The manual choice of the model menu wins (decided again, then stable)
    planner = planner_for(client, tmp_path=tmp_path)
    planner.set_context_override(CODER_MODEL.name, 65536)
    assert run(planner.options_for(CODER_MODEL, 16384))["num_ctx"] == 65536
    assert planner.context_decisions()[CODER_MODEL.name]["limit"] == "manual"


def test_planner_counts_models_ollama_will_evict_and_keeps_room_for_companions():
    client = FakeClient(QWEN35_HYBRID, QWEN35_TENSORS, models=[{"name": "bge-m3:latest", "size": 1100 * MB}])
    # Another big model holds most of the VRAM: the 4B does not fit beside it, Ollama evicts it -> its VRAM counts
    client.running = [{"name": "qwen3-coder:30b", "size": 20 * GB, "size_vram": 6000 * MB, "context_length": 28672}]
    planner = planner_for(client, gpu=GpuMemory(8192, 7100, 1092, True))
    alone = run(planner.options_for(QWEN35_MODEL, 16384))["num_ctx"]
    assert alone == 40960                                         # 1092 + 6000 MB: as if the 8 GB were free
    # The embedding model expected beside it is not loaded: its VRAM is kept free
    client.running = []
    planner = planner_for(client, gpu=GpuMemory(8192, 1048, 7144, True),
                          policy=ContextPolicy(companions=("bge-m3",)))
    with_companion = run(planner.options_for(QWEN35_MODEL, 16384))["num_ctx"]
    assert with_companion < 45056                                 # 45056 without the companion (first test)


def test_planner_without_size_or_disabled_keeps_the_configured_context():
    client = FakeClient(QWEN3_MOE)
    planner = planner_for(client, gpu=GpuMemory())
    unknown = ModelInfo(name="m", capabilities=["tools"], context_length=131072)
    assert run(planner.options_for(unknown, 16384))["num_ctx"] == 16384
    assert planner.context_decisions()["m"]["limit"] == "configured"
    planner = planner_for(client, policy=ContextPolicy(adaptive=False))
    assert run(planner.options_for(CODER_MODEL, 16384))["num_ctx"] == 8192        # old rule: little VRAM -> minimum


def test_planner_cpu_only_uses_the_measured_prefill_speed():
    client = FakeClient(LLAMA_8B)
    model = ModelInfo(name="llama:8b", capabilities=["tools"], context_length=131072, size_bytes=4700 * MB,
                      parameter_size="8.0B")
    planner = planner_for(client, gpu=GpuMemory())
    estimated = run(planner.options_for(model, 16384))["num_ctx"]               # 400/8 = 50 tokens/s x 90 s
    assert estimated == 8192 and planner.context_decisions()["llama:8b"]["limit"] in ("speed", "floor")
    planner = planner_for(client, gpu=GpuMemory())
    planner.record_prefill("llama:8b", 4000, 10.0)                              # measured: 400 tokens/s
    planner.record_prefill("llama:8b", 10, 10.0)                                # too small a sample: ignored
    assert run(planner.options_for(model, 16384))["num_ctx"] == 32768
    assert planner.context_decisions()["llama:8b"]["reason"].startswith("Limited by the CPU speed")


# --------------------------------------------------------------------------- #
# 3. Reply reserve and truncation guard
# --------------------------------------------------------------------------- #

def test_reply_reserve_follows_the_kind_of_turn():
    # A chat answer (~2k) and the task-state summary a mid-turn compaction appends (2048 + its request): 2560
    assert CHAT_REPLY_TOKENS == 2048 and expected_reply_tokens() == SIDE_REQUEST_TOKENS == 2560
    assert expected_reply_tokens(coding=True) == CODING_REPLY_TOKENS == 3072
    assert expected_reply_tokens(coding=True, tool_names=("read_file", "write_file")) == LONG_WRITE_REPLY_TOKENS
    assert expected_reply_tokens(thinking=True) == CHAT_REPLY_TOKENS + THINKING_REPLY_TOKENS
    assert expected_reply_tokens(coding=True, thinking=True, num_predict=6000) == 6000
    assert expected_reply_tokens(num_predict=700) == SIDE_REQUEST_TOKENS
    assert reply_reserve(65536) == 2560 and reply_reserve(65536, 3072) == 3072
    assert reply_reserve(65536, 10) == REPLY_RESERVE_FLOOR
    assert reply_reserve(8192, 4096) == 2048                                   # never above the old 25%
    assert reply_reserve(2048, 4096) == REPLY_RESERVE_FLOOR                  # tiny context: the floor
    builder = ContextBuilder(16384)
    model = ModelInfo(name="m", context_length=65536)
    assert builder.history_budget(model, "", 65536) == 65536 - 2560            # 25% (16384) before
    assert builder.history_budget(model, "", 65536, reply_tokens=3072) == 65536 - 3072


@pytest.mark.parametrize("seed", range(6))
def test_truncation_guard_never_violated(seed):
    rng = random.Random(seed)
    builder = ContextBuilder(16384)
    for _ in range(40):
        num_ctx = rng.choice([4096, 8192, 12288, 16384, 32768, 65536])
        system = "s" * rng.randint(100, 12000)
        tools_tokens = rng.randint(0, 9000)
        reply_tokens = expected_reply_tokens(coding=rng.random() < 0.5, thinking=rng.random() < 0.3,
                                             tool_names=rng.choice([(), ("write_file",)]))
        fixed = estimate_text_tokens(system) + tools_tokens
        # The planner never sends less than required_context (prompt + tools + room + reserve)
        num_ctx = max(num_ctx, al.required_context(fixed, reply_tokens=reply_tokens))
        model = ModelInfo(name="m", context_length=rng.choice([None, num_ctx, 131072]))
        extra = max(0, reply_reserve(num_ctx, reply_tokens) - reply_reserve(num_ctx))
        budget = builder.history_budget(model, system, num_ctx) - tools_tokens - extra
        assert budget >= al.WORKING_ROOM_TOKENS
        state, history = WindowState(), []
        for seq in range(1, rng.randint(2, 120)):
            role = rng.choice(["user", "assistant", "tool", "tool"])
            content = "z" * rng.randint(10, 6000)
            history.append(({"seq": seq, "role": role, "content": content, "tool_name": "t"},
                            {"role": role, "content": content}))
            window = plan_window(list(history), budget, state, turn_start=rng.random() < 0.2)
            used = estimate_text_tokens(system) + tools_tokens + sum(estimate_tokens(m) for _, m in window)
            if len(window) > 1 or estimate_tokens(window[0][1]) <= budget:
                assert used + reply_reserve(num_ctx, reply_tokens) <= num_ctx


def test_required_context_counts_the_turn_reserve():
    assert al.required_context(11500) == 20480
    assert al.required_context(13000, reply_tokens=4096) == 24576
    for fixed in (0, 5000, 30000):
        for reply in (None, 3072, 6144):
            window = al.required_context(fixed, reply_tokens=reply)
            assert window - reply_reserve(window, reply) - fixed >= al.WORKING_ROOM_TOKENS


# --------------------------------------------------------------------------- #
# 4. Trim thresholds
# --------------------------------------------------------------------------- #

def pairs_of(sizes: list[int]) -> list[tuple[dict, dict]]:
    pairs = []
    for index, size in enumerate(sizes):
        role = "user" if index % 2 == 0 else "assistant"
        content = "w" * int((size - 4) * cb.CHARS_PER_TOKEN)
        pairs.append(({"seq": index + 1, "role": role, "content": content}, {"role": role, "content": content}))
    return pairs


def test_trim_thresholds():
    assert cb.TRIM_HIGH_WATER == 0.90 and cb.TRIM_TARGET == 0.70
    budget = 10000
    state = WindowState()
    pairs = pairs_of([1000] * 8)                                 # 8000 = 0.80 of the budget: below the high-water
    plan_window(pairs, budget, state)
    window = plan_window(pairs, budget, state, turn_start=True)
    assert len(window) == 8 and state.cut_seq == 0               # 0.75 used to trim here
    pairs = pairs_of([1000] * 10)                                # 0.95 at a turn start: one block trim
    window = plan_window(pairs, budget, state, turn_start=True)
    assert sum(estimate_tokens(m) for _, m in window) <= cb.TRIM_TARGET * budget and state.trims == 1
    # Then each step only appends until the window no longer fits (block policy: no trim per step)
    cut = state.cut_seq
    for extra in range(1, 4):
        window = plan_window(pairs_of([1000] * (10 + extra)), budget, state)
        assert state.cut_seq == cut


# --------------------------------------------------------------------------- #
# 5. YaRN
# --------------------------------------------------------------------------- #

def test_yarn_decision_matrix():
    common = dict(mode="auto", native=32768, supported=True, vision=False, backend_available=True)
    extended = decide_yarn(needed=50000, memory_ctx=65536, **common)
    assert extended.factor == 2 and extended.num_ctx == 53248 and extended.note == "extended"
    assert decide_yarn(needed=200000, memory_ctx=262144, **common).factor == 4          # capped at 4
    assert decide_yarn(needed=200000, memory_ctx=262144, **common).num_ctx == 131072
    assert decide_yarn(needed=50000, memory_ctx=28672, **common).factor == 0             # VRAM-bound: no
    assert decide_yarn(needed=50000, memory_ctx=28672, **common).note == "memory"
    assert decide_yarn(needed=20000, memory_ctx=65536, **common).factor == 0             # fits natively: no
    assert decide_yarn(needed=50000, memory_ctx=65536, **{**common, "supported": False}).note == "unsupported"
    assert decide_yarn(needed=50000, memory_ctx=65536, **{**common, "vision": True}).factor == 0
    assert decide_yarn(needed=50000, memory_ctx=65536, **{**common, "mode": "off"}).factor == 0
    missing = decide_yarn(needed=50000, memory_ctx=65536, **{**common, "backend_available": False})
    assert missing.factor == 0 and missing.note == "no_backend"
    assert yarn_supported(QWEN25_7B) and yarn_supported(QWEN3_MOE) and not yarn_supported(LLAMA_8B)
    assert not yarn_supported({**QWEN25_7B, "qwen2.rope.scaling.type": "yarn"})          # already extended
    assert not yarn_supported(QWEN35_HYBRID)


def test_yarn_server_flags():
    from engine.llm.backends.llamacpp import ModelProfile, ServerFeatures, build_server_args

    profile = ModelProfile(name="qwen2.5:7b", gguf_path="/m.gguf", block_count=28, context_length=32768)
    features = ServerFeatures({"--rope-scaling", "--jinja"})
    args = build_server_args("llama-server", profile, host="127.0.0.1", port=1, context=65536, cpu_moe_layers=0,
                             features=features, yarn={"factor": 2, "native": 32768})
    flags = " ".join(args)
    assert "--rope-scaling yarn --rope-scale 2 --yarn-orig-ctx 32768" in flags and "-c 65536" in flags
    plain = " ".join(build_server_args("llama-server", profile, host="127.0.0.1", port=1, context=8192,
                                       cpu_moe_layers=0, features=features))
    assert "--rope-scaling" not in plain


class FakeYarnBackend:
    def __init__(self, available=True):
        self.available = available
        self.plans: dict[str, dict] = {}

    def yarn_available(self, model):
        return self.available

    def set_yarn(self, model, factor, native, context):
        self.plans[model] = {"factor": factor, "native": native, "context": context}

    def clear_yarn(self, model):
        self.plans.pop(model, None)

    def yarn_plan(self, model):
        return self.plans.get(model)


QWEN25_MODEL = ModelInfo(name="qwen2.5:7b", capabilities=["tools"], context_length=32768, size_bytes=4466 * MB,
                         parameter_size="7.6B", family="qwen2")


def test_planner_extends_with_yarn_only_when_useful_and_possible():
    big_gpu = GpuMemory(24576, 1000, 23500, True)
    backend = FakeYarnBackend()
    planner = planner_for(FakeClient(QWEN25_7B), gpu=big_gpu, policy=ContextPolicy(yarn="auto"))
    planner.yarn_backend = backend
    # Needs less than the native context: no YaRN
    assert run(planner.options_for(QWEN25_MODEL, 16384, min_ctx=20480))["num_ctx"] == 32768
    assert not backend.plans
    # Needs more: x2 through llama-server, the history budget follows the extended context
    planner = planner_for(FakeClient(QWEN25_7B), gpu=big_gpu, policy=ContextPolicy(yarn="auto"))
    planner.yarn_backend = backend
    options = run(planner.options_for(QWEN25_MODEL, 16384, min_ctx=45000))
    assert options["num_ctx"] == 45056 and backend.plans["qwen2.5:7b"]["factor"] == 2
    decision = planner.context_decisions()["qwen2.5:7b"]
    assert decision["limit"] == "yarn" and "YaRN x2" in decision["reason"] and decision["yarn"]["native"] == 32768
    assert ContextBuilder(16384).history_budget(QWEN25_MODEL, "", options["num_ctx"]) == 45056 - 2560
    # Stable while llama-server serves it (no Ollama /api/ps entry)
    assert run(planner.options_for(QWEN25_MODEL, 16384, min_ctx=45000))["num_ctx"] == 45056
    # The server failed: the extension is dropped and the next decision stays native
    backend.plans.clear()
    backend.available = False
    options = run(planner.options_for(QWEN25_MODEL, 16384, min_ctx=45000))
    assert options["num_ctx"] == 32768 and "llama-server is not available" in planner.context_decisions()[
        "qwen2.5:7b"]["note"]
    assert ContextBuilder(16384).history_budget(QWEN25_MODEL, "", 45056) == 32768 - 2560
    # VRAM-bound (8 GB): never extended
    planner = planner_for(FakeClient(QWEN25_7B), policy=ContextPolicy(yarn="auto"))
    planner.yarn_backend = FakeYarnBackend()
    assert run(planner.options_for(QWEN25_MODEL, 16384, min_ctx=45000))["num_ctx"] == 32768
    assert not planner.yarn_backend.plans
    # Unsupported family (llama) and setting off: never
    llama = ModelInfo(name="llama:8b", capabilities=["tools"], context_length=32768, size_bytes=4700 * MB,
                      parameter_size="8.0B", family="llama")
    planner = planner_for(FakeClient({**LLAMA_8B, "llama.context_length": 32768}), gpu=big_gpu,
                          policy=ContextPolicy(yarn="auto"))
    planner.yarn_backend = FakeYarnBackend()
    assert run(planner.options_for(llama, 16384, min_ctx=45000))["num_ctx"] == 32768 and not planner.yarn_backend.plans
    planner = planner_for(FakeClient(QWEN25_7B), gpu=big_gpu, policy=ContextPolicy(yarn="off"))
    planner.yarn_backend = FakeYarnBackend()
    assert run(planner.options_for(QWEN25_MODEL, 16384, min_ctx=45000))["num_ctx"] == 32768


def test_llamacpp_backend_routes_yarn_models(tmp_path, monkeypatch):
    from engine.llm.backends.llamacpp import LlamaCppBackend, ModelProfile

    monkeypatch.setattr("engine.llm.backends.llamacpp.process.CONVENTIONAL_BINARIES", ())   # never this computer's
    monkeypatch.setattr("engine.llm.backends.llamacpp.builds.PACKAGE_PLACES", {})             # llama-server builds
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))

    ollama = SimpleNamespace(dispatch=None)
    backend = LlamaCppBackend(SimpleNamespace(models=[], binary=""), ollama, tmp_path, which=lambda name: None)
    assert not backend.yarn_available("qwen2.5:7b")                       # no llama-server: no extension
    backend.set_yarn("qwen2.5:7b", 2, 32768, 65536)
    assert ollama.dispatch is backend and backend.handles("qwen2.5:7b") and not backend.handles("other")
    profile = ModelProfile(name="qwen2.5:7b", context_length=32768)
    assert backend._context_for(profile, 0) == 65536 and backend._context_for(profile, 200000) == 65536
    backend._fallback("qwen2.5:7b", "server crashed")                    # a failure drops the extension
    assert backend.yarn_plan("qwen2.5:7b") is None and ollama.dispatch is None
    assert not backend.yarn_available("qwen2.5:7b")


# --------------------------------------------------------------------------- #
# 6. Multi-turn chat through the ChatRunner with the real planner
# --------------------------------------------------------------------------- #

class ChatModel:
    """Fake backend: answers with one tool call on the first step of turn 2, text otherwise; records requests."""

    def __init__(self, client: FakeClient):
        self.client = client
        self.requests: list[dict] = []
        self.turn = 0
        self.step = 0

    def chat_stream(self, model, messages, tools=None, think=None, options=None):
        self.requests.append({"turn": self.turn, "messages": copy.deepcopy(messages), "tools": copy.deepcopy(tools),
                              "options": dict(options or {})})
        self.client.running = [{"name": model, "model": model, "context_length": (options or {}).get("num_ctx"),
                                "size": 6 * GB, "size_vram": 6 * GB}]
        self.step += 1
        if self.turn == 2 and self.step == 1:
            message = {"content": "", "tool_calls": [{"function": {"name": "read_file",
                                                                   "arguments": {"path": "notes.txt"}}}]}
        else:
            message = {"content": f"Answer {self.turn}.{self.step}: " + "fine " * 40}

        async def stream():
            yield {"message": message, "done": True, "done_reason": "stop", "prompt_eval_count": 3000,
                   "prompt_eval_duration": int(2e9), "eval_count": 50}
        return stream()

    async def chat(self, model, messages, tools=None, think=None, options=None):
        return {"content": '{"ok": true, "problems": []}'}


def test_multi_turn_chat_with_the_adaptive_window(services, tmp_path):
    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest

    client = FakeClient(QWEN35_HYBRID, QWEN35_TENSORS)
    planner = planner_for(client)
    services.memory_planner = planner
    model = ModelInfo(name="qwen3.5:4b", capabilities=["tools"], context_length=262144, size_bytes=3232 * MB,
                      parameter_size="4.7B", family="qwen35")
    fake = ChatModel(client)

    async def get_model(name):
        return model if name == model.name else None

    async def nothing(*args, **kwargs):
        return []

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    async def allow(*args, **kwargs):
        return True

    tools = [services.tools.get("read_file")]

    async def select(*args, **kwargs):
        return list(tools)

    services.models.get = get_model
    services.models.list_models = nothing
    services.long_term_memory.search = nothing
    services.tool_selector.select = select
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.settings.agent.python_executable = sys.executable
    services.recall = None
    services.skills = None
    services.ollama.chat_stream = fake.chat_stream
    services.ollama.chat = fake.chat
    services.ollama.embed = nothing
    services.permissions.request = allow
    # The fake model bypasses OllamaClient's prompt-cache tracker: the whole prompt over the reading time is measured,
    # as before performance.cold_prefill_stats (tests/unit/llm/residency/test_perf_cold_prefill.py covers the uncached measurement)
    services.settings.performance.cold_prefill_stats = False
    (services.settings.paths.workspace_dir / "notes.txt").parent.mkdir(parents=True, exist_ok=True)
    cid = services.conversations.create_conversation()["id"]

    async def drain(stream):
        return [json.loads(sse[6:]) async for sse in stream]

    for turn, text in enumerate(("Hello, how are you?", "Read notes.txt and summarise it.", "Thanks, and now?"), 1):
        fake.turn, fake.step = turn, 0
        request = ChatTurnRequest(conversation_id=cid, message=text, model=model.name, language="en")
        events = asyncio.run(drain(ChatRunner(services).stream_turn(request)))
        assert events[-1]["type"] == "done", events[-3:]
        assert not [e for e in events if e["type"] == "error"]
    steps = [r for r in fake.requests if str(r["messages"][0].get("content") or "").startswith("You are CarlEgid")]
    assert len({r["turn"] for r in steps}) == 3
    # One context for the whole chat: decided at the first call, adopted while loaded
    assert {r["options"]["num_ctx"] for r in steps} == {45056}
    assert planner.context_decisions()["qwen3.5:4b"]["num_ctx"] == 45056
    # Truncation guard: every prompt + the reply reserve fits num_ctx
    for r in steps:
        used = sum(estimate_tokens(m) for m in r["messages"]) + len(json.dumps(r["tools"] or [])) // 3
        assert used + reply_reserve(r["options"]["num_ctx"]) <= r["options"]["num_ctx"]
    # Each turn extends the previous one (prefix cache across turns)
    for previous, current in zip(steps, steps[1:]):
        if current["turn"] != previous["turn"]:
            head = previous["messages"]
            assert current["messages"][:len(head) - 1] == head[:-1] or current["messages"][:len(head)] == head
    # The prefill speed of the real calls was measured (used for CPU-only machines)
    assert planner._prefill_tps["qwen3.5:4b"] == pytest.approx(1500)


def test_a_measured_slow_prompt_speed_caps_the_window_with_a_gpu():
    """I219-1/2 (measured 2026-10-25): lfm2.5:24b split on 8 GB was planned at 98k-131k and re-read 63k tokens in 233 s.
    With the MEASURED prompt speed, a full re-read stays within ollama.max_reread_s; fast models are not touched."""
    common = dict(weights_mb=4000, kv=layout(QWEN3_MOE, "q8_0"), native=262144, cap=65536, floor=4096,
                  gpu_budget_mb=24000, ram_budget_mb=40000)
    free = plan_context(**common)
    slow = plan_context(**common, measured_tps=270.0, gpu_max_reread_s=60)
    assert slow.limit == "speed" and slow.num_ctx <= 270 * 60 < free.num_ctx
    fast = plan_context(**common, measured_tps=6000.0, gpu_max_reread_s=60)
    assert fast.num_ctx == free.num_ctx and fast.limit == free.limit                # 360k tokens a minute: no cap
    assert plan_context(**common, measured_tps=270.0, gpu_max_reread_s=0).num_ctx == free.num_ctx   # 0 = off
    needy = plan_context(**common, measured_tps=270.0, gpu_max_reread_s=60, min_ctx=30000)
    assert needy.num_ctx >= 30000 and needy.limit == "prompt"                        # never below what the prompt needs
