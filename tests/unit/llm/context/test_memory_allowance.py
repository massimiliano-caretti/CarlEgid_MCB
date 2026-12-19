"""
The prompt fits the context the memory allows (MemoryAllowanceMixin of engine/llm/context/context_hold.py,
performance.prompt_within_memory).

Live 2026-12-19 (a chat of 170 messages, 66 tool results, on a MoE with 8 GB of VRAM): "memory allows 53248", yet the
history grew to the recommended maximum (64k), the hold loaded 65536, the headroom planned 114688 and llama-server
started at 77824 tokens with the experts of 20/24 layers in RAM: no first token in 600 s.

  1. pure plan: the headroom above a need the memory holds stops at what it allows (fit_ctx); a need beyond it is
     planned as before; off = as before;
  2. the planner: a plan records its allowance; pinned for the turn, never below the turn's fixed part + some
     history; 0 when off, manual, remote; a plan made while CarlEgid's own server holds the model is not trusted;
  3. the ceiling, the hold and the builder's history budget never pass it;
  4. a long chat is compacted under it with the newest turns intact; a short chat is byte-identical.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.llm.catalogue.model_registry import ModelInfo
from engine.llm.context.context_builder import ContextBuilder, estimate_tokens
from engine.llm.context.context_hold import MIN_HISTORY_TOKENS
from engine.llm.context.context_plan import within_allowance
from engine.llm.residency import memory_planner as mp
from engine.llm.residency.memory_planner import ContextPolicy, GpuMemory, MemoryPlanner, kv_layout, plan_context

MB = 1024 * 1024
MODEL = ModelInfo(name="moe:16b", capabilities=["tools"], context_length=131072, parameter_size="9.0B",
                  size_bytes=9_000_000_000)


def run(coroutine):
    return asyncio.run(coroutine)


@pytest.fixture(autouse=True)
def f16_cache(monkeypatch):
    monkeypatch.setattr(mp.policy, "ollama_kv_cache_type", lambda: "f16")
    monkeypatch.setattr(mp.policy, "ollama_num_parallel", lambda: 1)


def planner(tmp_path, **policy) -> MemoryPlanner:
    return MemoryPlanner(SimpleNamespace(), 16384, policy=ContextPolicy(**policy), overrides_file=tmp_path / "c.json")


def plan(fit: int):
    return SimpleNamespace(fit_ctx=fit, memory_ctx=fit)


# --------------------------------------------------------------------------- #
# 1. The pure plan
# --------------------------------------------------------------------------- #

KV = kv_layout({"general.architecture": "llama", "llama.block_count": 32, "llama.attention.head_count": 32,
                "llama.attention.head_count_kv": 8, "llama.embedding_length": 4096}, "f16")
SPLIT = dict(weights_mb=4700, kv=KV, native=131072, cap=131072, floor=8192, gpu_budget_mb=8300, billions=8.0)


def test_the_headroom_stops_at_what_the_memory_allows():
    free = plan_context(**SPLIT)
    fit = free.fit_ctx
    assert free.limit == "vram" and fit == free.memory_ctx
    need = fit - 2000                                        # x1.25 would go past what the memory holds
    before = plan_context(**SPLIT, min_ctx=need)
    assert before.num_ctx > fit and before.limit == "prompt"   # as before (and off): layers pushed to the CPU
    within = plan_context(**SPLIT, min_ctx=need, within_memory=True)
    assert within.num_ctx == fit and within.fit_ctx == fit
    beyond = plan_context(**SPLIT, min_ctx=fit + 5000, within_memory=True)
    assert beyond.num_ctx == plan_context(**SPLIT, min_ctx=fit + 5000).num_ctx   # a need past it: as before
    small = plan_context(**SPLIT, min_ctx=8000, within_memory=True)
    assert small.num_ctx == plan_context(**SPLIT, min_ctx=8000).num_ctx         # room to spare: unchanged


def test_without_a_gpu_the_fit_is_the_ram_and_the_need_alone_is_untouched():
    cpu = dict(SPLIT, gpu_budget_mb=None, ram_budget_mb=12000)
    assert plan_context(**cpu).fit_ctx == plan_context(**cpu).memory_ctx
    assert plan_context(**cpu, min_ctx=4000, within_memory=True).num_ctx == plan_context(**cpu, min_ctx=4000).num_ctx


# --------------------------------------------------------------------------- #
# 2. The planner's allowance
# --------------------------------------------------------------------------- #

def test_a_plan_records_its_allowance_and_a_turn_keeps_the_first_one(tmp_path):
    p = planner(tmp_path)
    assert p.memory_allowance(MODEL) == 0                     # no plan yet: no limit (as before)
    p._note_allowance(MODEL, plan(53248), plan(53248))
    assert p.memory_allowance(MODEL) == 53248
    p.turn_opened()
    assert p.memory_allowance(MODEL) == 53248
    p._note_allowance(MODEL, plan(36864), plan(36864))         # a later plan in the turn: the compaction never moves
    assert p.memory_allowance(MODEL) == 53248
    p.turn_closed()
    assert p.memory_allowance(MODEL) == 36864                  # the next turn reads the latest


def test_the_roomy_plan_counts_and_the_native_maximum_bounds_it(tmp_path):
    p = planner(tmp_path)
    p._note_allowance(MODEL, plan(16384), plan(40960))         # idle models evicted by the load: their VRAM counts
    assert p.memory_allowance(MODEL) == 40960
    p._note_allowance(MODEL, plan(262144), plan(262144))
    assert p.memory_allowance(MODEL) == 131072


def test_a_turn_always_has_room_for_its_fixed_part_and_some_history(tmp_path):
    p = planner(tmp_path)
    p._note_allowance(MODEL, plan(12288), plan(12288))         # a model split at any context: the memory allows little
    p.turn_opened()
    p._turn_first[MODEL.name] = 15000                          # system prompt + tools + turn note + reply
    allowed = p.memory_allowance(MODEL)
    assert allowed >= 15000 + MIN_HISTORY_TOKENS and allowed % 4096 == 0
    p.turn_closed()


def test_no_allowance_when_off_manual_or_remote(tmp_path):
    off = planner(tmp_path, within_memory=False)
    off._note_allowance(MODEL, plan(53248), plan(53248))
    assert off.memory_allowance(MODEL) == 0 and off.history_ceiling(MODEL) == 65536
    manual = planner(tmp_path)
    manual._note_allowance(MODEL, plan(53248), plan(53248))
    manual.set_context_override(MODEL.name, 65536)
    assert manual.memory_allowance(MODEL) == 0
    remote = ModelInfo(name="cloud:x", capabilities=["tools"], context_length=131072, source="remote")
    manual._note_allowance(remote, plan(8192), plan(8192))
    assert manual.memory_allowance(remote) == 0


def test_a_plan_made_while_carlegids_own_server_holds_the_model_is_not_trusted(tmp_path):
    p = planner(tmp_path)
    p._note_allowance(MODEL, plan(53248), plan(53248))
    server = SimpleNamespace(model="moe", alive=True)          # the server runs the model under its local name
    p.yarn_backend = SimpleNamespace(_server=server, served_name=lambda name: "moe")
    p._note_allowance(MODEL, plan(16384), plan(16384))         # its VRAM looks taken: "memory allows 16384"
    assert p.memory_allowance(MODEL) == 53248
    server.alive = False
    p._note_allowance(MODEL, plan(36864), plan(36864))
    assert p.memory_allowance(MODEL) == 36864


# --------------------------------------------------------------------------- #
# 3. Ceiling, hold, history budget
# --------------------------------------------------------------------------- #

def test_the_history_ceiling_stops_at_the_allowance_the_hold_reads_the_quality_cap(tmp_path):
    p = planner(tmp_path)
    assert p.history_ceiling(MODEL) == 65536
    p._note_allowance(MODEL, plan(53248), plan(53248))
    assert p.history_ceiling(MODEL) == 53248
    assert p.history_ceiling(MODEL, within_memory=False) == 65536


class HoldClient:
    def __init__(self):
        self.running: list[dict] = []
        self.planned_context: dict[str, int] = {}

    async def list_running(self):
        return list(self.running)

    async def show_model(self, name):
        return {"model_info": {"general.architecture": "llama", "llama.block_count": 32,
                               "llama.attention.head_count": 32, "llama.attention.head_count_kv": 8,
                               "llama.embedding_length": 4096}, "tensors": []}

    async def list_models(self):
        return []


def test_a_fresh_load_is_held_within_the_allowance_not_at_the_largest_past_need(tmp_path):
    def decided(within: bool) -> int:
        client = HoldClient()
        p = MemoryPlanner(client, 16384, policy=ContextPolicy(within_memory=within), overrides_file=tmp_path / "h.json")
        p._gpu_cache = (1e18, GpuMemory(8192, 1048, 7144, True))
        p.ram = lambda: {"total_mb": 64000, "available_mb": 50000}
        p.context_needs.add({MODEL.name: 60000})              # an earlier turn needed 60k (x1.25 = the 64k ceiling)
        return run(p.options_for(MODEL, 16384, min_ctx=1000))["num_ctx"], p.memory_allowance(MODEL)

    before, _ = decided(False)
    after, allowed = decided(True)
    assert before == 65536                                    # as before: held at the recommended maximum
    assert allowed and after <= allowed < before              # now within what the memory allows


def test_the_history_budget_never_passes_the_allowance_nor_the_turns_cap():
    builder = ContextBuilder(16384)
    builder.history_ceiling = lambda model: 65536
    free = builder.history_budget(MODEL, "system", 32768)
    builder.memory_allowance = lambda model: 53248
    within = builder.history_budget(MODEL, "system", 32768)
    assert within < free and within == builder.history_budget(MODEL, "system", 53248)
    assert builder.history_budget(MODEL, "system", 98304) == within          # a larger request: still the allowance
    capped = builder.history_budget(MODEL, "system", 98304, cap=24576)          # the turn's own limit (prefill time)
    builder.memory_allowance = lambda model: 24576
    assert capped < within and capped == builder.history_budget(MODEL, "system", 98304)
    builder.memory_allowance = lambda model: 0
    assert builder.history_budget(MODEL, "system", 32768) == free             # no allowance known: as before
    assert within_allowance(65536, 0) == 65536 and within_allowance(40960, 53248) == 40960


def test_bind_planner_wires_both_limits(tmp_path):
    builder, p = ContextBuilder(16384), planner(tmp_path)
    builder.bind_planner(p)
    p._note_allowance(MODEL, plan(36864), plan(36864))
    assert builder.history_budget(MODEL, "s", 16384) == ContextBuilder(16384).history_budget(MODEL, "s", 36864)


# --------------------------------------------------------------------------- #
# 4. A long chat compacted under it, a short chat unchanged
# --------------------------------------------------------------------------- #

ANSWER = " The function reads the file and returns its parsed lines." * 40


def chat(turns: int, tool_chars: int = 5000, answer: str = ANSWER) -> list[dict]:
    """A coding chat: each turn a question, a tool call, its long result and a long answer."""
    history, seq = [], 0
    for turn in range(turns):
        for message in ({"role": "user", "content": f"question {turn}"},
                        {"role": "assistant", "content": "", "tool_calls": [{"name": "read_file",
                                                                              "arguments": {"path": f"f{turn}.py"}}]},
                        {"role": "tool", "tool_name": "read_file",
                         "content": f"result {turn} " + "x = 1\n" * (tool_chars // 6)},
                        {"role": "assistant", "content": f"answer {turn}{answer}"}):
            seq += 1
            history.append({"seq": seq, **message})
    return history


def split(history, allowance: int, num_ctx: int = 65536):
    builder = ContextBuilder(16384)
    builder.history_ceiling = lambda model: 65536
    builder.memory_allowance = lambda model: allowance
    budget = builder.history_budget(MODEL, "system prompt", num_ctx)
    return budget, run(builder.convert_and_split(history, MODEL, budget, state_key="c", turn_start=True))


def test_a_long_chat_is_compacted_under_the_allowance_with_the_newest_turns_intact():
    history = chat(42)                                         # 168 messages, 42 long tool results (~44k tokens)
    budget, compacted = split(history, 32768)
    free_budget, free = split(history, 0)
    sent = sum(estimate_tokens(m) for m in compacted.kept)
    assert not free.dropped_stored and sum(estimate_tokens(m) for m in free.kept) > budget   # before: all of it sent
    assert budget < free_budget and sent <= budget             # now the prompt fits what the memory allows
    assert compacted.dropped_stored[0]["seq"] == 1             # the oldest turns go to the summary
    newest = [m for m in compacted.kept if m["role"] != "system"][-8:]
    assert [m.get("content") for m in newest] == [m.get("content") for m in free.kept[-8:]]   # the last turns whole
    assert newest[-2]["content"].startswith("result 41") and newest[-2]["content"] == history[-2]["content"]


def test_a_short_chat_is_byte_identical():
    history = chat(3, tool_chars=600, answer="")
    assert split(history, 32768)[1] == split(history, 0)[1]
