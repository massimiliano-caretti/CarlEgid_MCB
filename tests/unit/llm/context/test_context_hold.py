"""
One context per loaded model (engine/llm/context/context_hold.py, performance.one_context_per_model).

  1. the pure rules: the need floor (largest recent need, token factor, headroom, ceiling) and the held size;
  2. the planner: a fresh load starts at the need floor; while loaded, later calls (the next turns too) keep the loaded
     size and never shrink it; a turn that needs more grows it once; a measured re-decision of a split load goes down
     to the need floor and no lower; a manual choice is followed; off = as before;
  3. the Ollama client: a call asking less than the planner's decision (or the loaded size, or the need floor when not
     loaded) is sent with that size; a larger one is sent as asked; never above the model's maximum; off = as asked;
  4. the November sequence: a split load re-decided at the next turn no longer shrinks and grows back (two reloads).
"""

from __future__ import annotations

import asyncio

import pytest

from engine.llm.context.context_hold import held_context, held_options, need_floor
from engine.llm.residency import memory_planner as mp
from engine.llm.residency.memory_planner import ContextPolicy, GpuMemory, MemoryPlanner
from engine.llm.catalogue.model_registry import ModelInfo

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
        self.planned_context: dict[str, int] = {}

    async def list_running(self):
        return list(self.running)

    async def show_model(self, name):
        return {"model_info": QWEN3_MOE, "tensors": []}

    async def list_models(self):
        return []

    def load(self, name: str, num_ctx: int) -> None:
        self.running = [{"name": name, "context_length": num_ctx, "size": 18000 * MB, "size_vram": 6000 * MB}]


def planner_for(client, tmp_path, policy=None) -> MemoryPlanner:
    # The hold's own rule, with needs above what the memory allows this split 30B (8-12k): the memory's allowance on
    # top of it (performance.prompt_within_memory) is tested in test_memory_allowance.py
    planner = MemoryPlanner(client, 16384, policy=policy or ContextPolicy(within_memory=False),
                            overrides_file=tmp_path / "ctx.json")
    planner._gpu_cache = (1e18, GpuMemory(8192, 1048, 7144, True))
    planner.ram = lambda: {"total_mb": 64000, "available_mb": 50000}
    return planner


def call(planner: MemoryPlanner, client: FakeClient, min_ctx: int = 0) -> int:
    """One request: the planner's options, then Ollama holds the model at that size."""
    planner._running_cache = None
    num_ctx = run(planner.options_for(CODER, 16384, min_ctx=min_ctx))["num_ctx"]
    client.load(CODER.name, num_ctx)
    planner._running_cache = None
    return num_ctx


def one_turn(planner: MemoryPlanner, client: FakeClient, min_ctx: int) -> int:
    planner.turn_opened()
    try:
        return call(planner, client, min_ctx)
    finally:
        planner.turn_closed()


# --------------------------------------------------------------------------- #
# 1. Pure rules
# --------------------------------------------------------------------------- #

def test_need_floor_is_the_largest_need_with_headroom_rounded_and_capped():
    assert need_floor(None, 1.0, 0) == 0 and need_floor(0, 1.3, 65536) == 0
    assert need_floor(20000, 1.0, 0) == 28672                     # 25000 rounded up to a multiple of 4096
    assert need_floor(20000, 1.2, 0) == 32768                     # the learned token factor scales it
    assert need_floor(20000, 0.5, 0) == 28672                     # a factor never shrinks it
    assert need_floor(60000, 1.0, 65536) == 65536                 # never above the model's recommended maximum


def test_held_context_raises_to_the_floor_and_never_lowers_what_was_asked():
    assert held_context(8192, 32768) == 32768
    assert held_context(40960, 32768) == 40960
    assert held_context(8192, 0) == 8192
    assert held_context(8192, 90000, ceiling=65536) == 65536
    assert held_context(70000, 90000, ceiling=65536) == 70000     # asked more itself: as asked


# --------------------------------------------------------------------------- #
# 2. The planner
# --------------------------------------------------------------------------- #

def test_a_fresh_load_starts_at_the_largest_recent_need(tmp_path):
    client = FakeClient()
    planner = planner_for(client, tmp_path)
    planner.context_needs.add({CODER.name: 30000})
    planner.context_needs.add({CODER.name: 12000})
    assert call(planner, client, min_ctx=1000) == 40960            # 30000 x 1.25 = 37500 -> 40960
    assert planner.context_decisions()[CODER.name]["num_ctx"] == 40960
    assert client.planned_context[CODER.name] == 40960             # the client holds the same size


def test_while_loaded_the_next_turns_keep_the_size_and_a_real_need_grows_it_once(tmp_path):
    client = FakeClient()
    planner = planner_for(client, tmp_path)
    first = one_turn(planner, client, 20480)
    assert one_turn(planner, client, 1000) == first                # a smaller turn: the loaded size, no reload
    grown = one_turn(planner, client, 60000)
    assert grown > first
    assert one_turn(planner, client, 1000) == grown                # never shrinks back on the next call
    client.running, planner._running_cache = [], None              # evicted (another model)
    assert call(planner, client, 1000) == grown                    # reloaded at the largest need seen


def test_a_measured_redecision_goes_down_to_the_need_floor_and_no_lower(tmp_path):
    client = FakeClient()
    planner = planner_for(client, tmp_path)
    planner.context_needs.add({CODER.name: 20000})                 # floor 28672
    client.load(CODER.name, 65536)                                 # split at 64k by someone
    planner._recalibrating[CODER.name] = True
    planner._redecide.add(CODER.name)
    decided = call(planner, client, 1000)
    assert decided == 28672                                         # the need floor, not the 12k the GPU would allow
    assert call(planner, client, 1000) == 28672                     # then held


def test_a_manual_choice_is_followed(tmp_path):
    client = FakeClient()
    planner = planner_for(client, tmp_path)
    planner.context_needs.add({CODER.name: 30000})
    client.load(CODER.name, 40960)
    planner.set_context_override(CODER.name, 8192)
    assert call(planner, client, 1000) == 8192
    assert call(planner, client, 1000) == 8192


def test_off_plans_as_before(tmp_path):
    client = FakeClient()
    planner = planner_for(client, tmp_path, policy=ContextPolicy(one_context=False))
    planner.context_needs.add({CODER.name: 30000})
    assert call(planner, client, 1000) == 12288                     # the VRAM-sized plan of today
    assert planner.need_floor_for(CODER.name) == 0


# --------------------------------------------------------------------------- #
# 3. The Ollama client
# --------------------------------------------------------------------------- #

class Client:
    def __init__(self, loaded: int | None = None, floor: int = 0, maximum: int | None = None, on: bool = True):
        self.planned_context: dict[str, int] = {}
        self.context_floor = (lambda name: floor) if on else None
        self._loaded = loaded
        self._maximum = maximum

    async def _loaded_ctx(self, model):
        return self._loaded

    def max_context(self, model):
        return self._maximum


def test_client_a_background_call_reuses_the_loaded_size():
    assert run(held_options(Client(loaded=36864), "m", {"num_ctx": 8192}))["num_ctx"] == 36864
    assert run(held_options(Client(loaded=36864), "m", {"num_ctx": 49152}))["num_ctx"] == 49152


def test_client_the_planners_decision_comes_first_then_the_need_floor():
    client = Client(loaded=65536, floor=40960)
    client.planned_context["m"] = 28672                             # decided smaller (a manual choice): followed
    assert run(held_options(client, "m", {"num_ctx": 8192}))["num_ctx"] == 28672
    assert run(held_options(Client(loaded=None, floor=40960), "m", {"num_ctx": 8192}))["num_ctx"] == 40960


def test_client_never_above_the_models_maximum_and_off_as_asked():
    assert run(held_options(Client(loaded=None, floor=90000, maximum=32768), "m", {"num_ctx": 8192}))["num_ctx"] == 32768
    options = {"num_ctx": 8192, "temperature": 0}
    assert run(held_options(Client(loaded=36864, on=False), "m", options)) is options
    assert run(held_options(Client(loaded=36864), "m", {"temperature": 0})) == {"temperature": 0}


# --------------------------------------------------------------------------- #
# 4. The November sequence
# --------------------------------------------------------------------------- #

def test_a_split_load_is_not_shrunk_and_grown_back_at_the_next_turn(tmp_path):
    """Live 2026-11-24, 10:37-10:40: 57344 split, re-decided at the next turn to 36864, then raised to 57344 again."""
    client = FakeClient()
    planner = planner_for(client, tmp_path)
    loads = []
    for need in (45000, 30000, 45000):
        planner._recalibrating[CODER.name] = True                  # "only 82% on the GPU": decided again
        planner._redecide.add(CODER.name)
        planner.turn_opened()
        for step_need in (need // 2, need):
            size = call(planner, client, step_need)
            if not loads or loads[-1] != size:
                loads.append(size)
        planner.turn_closed()
    assert len(loads) <= 2, loads                                    # at most the first load and one growth
