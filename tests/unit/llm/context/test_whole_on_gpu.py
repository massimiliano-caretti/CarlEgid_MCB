"""
G1.2 of docs/documenti_di_piano/PLAN_CODING_BEAT_OPENHANDS.md: the context is chosen so that the model stays WHOLE on the GPU
(ollama.context_whole_on_gpu, on by default; engine/llm/context/context_plan.py, memory_planner, planner_calibration).

Live 2026-12-12 (trial, qwen3.5:9b on an 8 GB card): every task ran at 49152 tokens, 6923 MB, 85% on the GPU, 31.9
tok/s against 42.5 whole; the largest prompt was 21k. The headroom above the turn's need (x1.25) pushed the context
past what fits, and the measured partial load was never corrected (the analytic estimate said the 9B could not be
whole at any context, so "nothing to gain").

  1. pure plan: the headroom never takes a model that fits whole past its largest whole context; the need itself
     always wins; off = as before; a model partly on the CPU at any context keeps the headroom (fewer reloads);
  2. a measured partial load gives a whole-on-GPU ceiling, and the next turn is decided again under it (never below
     the turn's need, never above the measured fit), on a fake 8 GB card with a 9B;
  3. a manual choice of the model menu and the quality caps still win.
"""

from __future__ import annotations

import asyncio

import pytest

from engine.llm.catalogue.model_registry import ModelInfo
from engine.llm.residency import memory_planner as mp
from engine.llm.residency.memory_planner import ContextPolicy, GpuMemory, MemoryPlanner, kv_layout, plan_context

MB = 1024 * 1024
# qwen3.5:9b as /api/show reports it: 32 blocks, one attention layer every 4, 4 KV heads of 256
QWEN35_9B_INFO = {"general.architecture": "qwen35", "qwen35.block_count": 32, "qwen35.attention.head_count": 16,
                  "qwen35.attention.head_count_kv": None, "qwen35.attention.key_length": 256,
                  "qwen35.attention.value_length": 256, "qwen35.embedding_length": 4096,
                  "qwen35.full_attention_interval": 4, "qwen35.ssm.state_size": 128, "qwen35.context_length": 262144}
QWEN35_9B_TENSORS = [{"name": f"blk.{i}.attn_{kind}.weight", "shape": [4096, 1024]}
                     for i in range(3, 32, 4) for kind in ("k", "v")]
QWEN35_9B = ModelInfo(name="qwen3.5:9b", capabilities=["tools", "thinking"], context_length=262144,
                      size_bytes=6100 * MB, parameter_size="9.7B", family="qwen35", quantization="Q4_K_M")


def run(coroutine):
    return asyncio.run(coroutine)


@pytest.fixture(autouse=True)
def f16_cache(monkeypatch):
    monkeypatch.setattr(mp.policy, "ollama_kv_cache_type", lambda: "f16")
    monkeypatch.setattr(mp.policy, "ollama_num_parallel", lambda: 1)


class Fake8GbCard:
    """Ollama on an 8 GB card with the 9B: whole on the GPU up to 32768 tokens, 6923 MB and 85% at 49152 (as measured
    on 2026-12-12). A partial load's size carries its CPU-side buffers, the GPU part is what the runtime left free."""

    def __init__(self, free_mb=7450, intercept_mb=4591.0, bytes_per_token=34816, extra_mb=909, margin_mb=850,
                 cpu_buffers_mb=700):
        self.free_mb, self.intercept, self.bpt = free_mb, intercept_mb, bytes_per_token
        self.extra, self.margin, self.cpu = extra_mb, margin_mb, cpu_buffers_mb
        self.running: list[dict] = []
        self.loads: list[int] = []

    def full_size(self, ctx: int) -> float:
        return self.intercept + self.bpt * ctx / MB

    def fits(self, ctx: int) -> bool:
        return self.full_size(ctx) + self.extra + self.margin <= self.free_mb

    def load(self, name: str, ctx: int) -> None:
        if self.running and self.running[0]["context_length"] == ctx:
            return
        self.loads.append(ctx)
        size = self.full_size(ctx)
        vram = size if self.fits(ctx) else self.free_mb - self.extra - self.margin
        size = size if self.fits(ctx) else size + self.cpu
        self.running = [{"name": name, "model": name, "context_length": ctx, "size": int(size * MB),
                         "size_vram": int(vram * MB)}]

    async def gpu(self) -> GpuMemory:
        used = sum(e["size_vram"] / MB + self.extra for e in self.running)
        free = int(self.free_mb - used)
        return GpuMemory(8192, 8192 - free, free, True)

    async def list_running(self):
        return [dict(e) for e in self.running]

    async def show_model(self, name):
        return {"model_info": QWEN35_9B_INFO, "tensors": QWEN35_9B_TENSORS}

    async def list_models(self):
        return []


def planner_on(card: Fake8GbCard, tmp_path, monkeypatch, **policy) -> MemoryPlanner:
    monkeypatch.setattr(mp.planner, "query_gpu_memory", card.gpu)
    planner = MemoryPlanner(card, 16384, policy=ContextPolicy(**policy), overrides_file=tmp_path / "ctx.json")
    planner.ram = lambda: {"total_mb": 64000, "available_mb": 45000}
    return planner


def turn(planner: MemoryPlanner, card: Fake8GbCard, need: int, steps: int = 3) -> list[int]:
    run(planner.begin_turn(QWEN35_9B))
    planner.turn_opened()
    sizes = []
    for _ in range(steps):
        planner._running_cache = None
        options = run(planner.options_for(QWEN35_9B, 16384, min_ctx=need))
        card.load(QWEN35_9B.name, options["num_ctx"])
        planner._running_cache = None
        sizes.append(options["num_ctx"])
    planner.turn_closed()
    return sizes


# --------------------------------------------------------------------------- #
# 1. The pure plan
# --------------------------------------------------------------------------- #

def test_the_headroom_never_pushes_a_model_that_fits_whole_onto_the_cpu():
    kv = kv_layout({"general.architecture": "llama", "llama.block_count": 32, "llama.attention.head_count": 32,
                    "llama.attention.head_count_kv": 8, "llama.embedding_length": 4096}, "f16")
    common = dict(weights_mb=4700, kv=kv, native=131072, cap=65536, floor=8192, gpu_budget_mb=8300, billions=8.0)
    free_plan = plan_context(**common)
    whole = free_plan.num_ctx                                   # the largest context that keeps it whole
    assert free_plan.limit == "vram" and free_plan.gpu_layers == free_plan.total_layers
    need = whole - 2000                                         # x1.25 would go well past `whole`
    before = plan_context(**common, min_ctx=need)
    assert before.num_ctx > whole and before.limit == "prompt"  # as before: layers pushed to the CPU
    after = plan_context(**common, min_ctx=need, whole_on_gpu=True)
    assert after.num_ctx == whole and after.whole_ctx == whole   # the need fits whole: no headroom past it
    bigger = plan_context(**common, min_ctx=whole + 5000, whole_on_gpu=True)
    assert bigger.num_ctx == -(-(whole + 5000) // 4096) * 4096   # the need itself, never below it, no headroom
    small = plan_context(**common, min_ctx=8000, whole_on_gpu=True)
    assert small.num_ctx == whole                                # room to spare: unchanged (the largest whole)


def test_a_model_partly_on_the_cpu_at_any_context_keeps_the_headroom():
    kv = kv_layout({"general.architecture": "llama", "llama.block_count": 48, "llama.attention.head_count": 32,
                    "llama.attention.head_count_kv": 4, "llama.embedding_length": 2048}, "f16")
    common = dict(weights_mb=17697, kv=kv, native=262144, cap=131072, floor=8192, gpu_budget_mb=6222, billions=30.5)
    assert plan_context(**common, min_ctx=20480, whole_on_gpu=True).num_ctx == \
        plan_context(**common, min_ctx=20480).num_ctx == 28672
    assert plan_context(**common, whole_on_gpu=True).whole_ctx == 0


def test_a_measured_ceiling_bounds_an_optimistic_estimate():
    kv = kv_layout({"general.architecture": "llama", "llama.block_count": 32, "llama.attention.head_count": 32,
                    "llama.attention.head_count_kv": 8, "llama.embedding_length": 4096}, "f16")
    common = dict(weights_mb=4700, kv=kv, native=131072, cap=65536, floor=8192, gpu_budget_mb=8300, billions=8.0)
    estimate = plan_context(**common, whole_on_gpu=True).num_ctx
    measured = plan_context(**common, whole_on_gpu=True, whole_ceiling=estimate - 8192)
    assert measured.num_ctx == estimate - 8192 and measured.limit == "measured"
    # never below the need
    assert plan_context(**common, whole_on_gpu=True, whole_ceiling=12288, min_ctx=20000).num_ctx == 20480


# --------------------------------------------------------------------------- #
# 2. The 9B on an 8 GB card
# --------------------------------------------------------------------------- #

def test_9b_on_8gb_card_the_trial_sequence_is_corrected_at_the_next_turn(tmp_path, monkeypatch):
    card = Fake8GbCard()
    assert card.fits(32768) and not card.fits(36864)            # the card: whole up to 32k
    card.load(QWEN35_9B.name, 49152)                             # the trial's load: 6923 MB, 85% on the GPU
    entry = card.running[0]
    assert int(entry["size"] / MB) == 6923 and round(100 * entry["size_vram"] / entry["size"]) in (82, 83, 84, 85)
    planner = planner_on(card, tmp_path, monkeypatch)
    # The turn needs ~26k (prompt + tools + reply room): measured at the turn start, decided again at once
    sizes = turn(planner, card, need=26000)
    assert len(set(sizes)) == 1                                  # one context for the whole turn
    ctx = sizes[0]
    assert 26000 <= ctx <= 32768 and card.fits(ctx)              # ~32k whole on the GPU, not 49k split
    assert planner._whole_ceiling[QWEN35_9B.name] < 49152
    # Then stable: the next turns keep it (no reload, the hold keeps no headroom past the whole fit)
    assert set(turn(planner, card, need=26000)) == {ctx}
    assert card.loads == [49152, ctx]


def test_9b_on_8gb_card_a_fresh_load_with_the_ceiling_learned(tmp_path, monkeypatch):
    card = Fake8GbCard()
    planner = planner_on(card, tmp_path, monkeypatch)
    first = turn(planner, card, need=30000)[0]                   # analytic: the 9B "never fits whole" -> need x1.25
    assert first == 40960 and not card.fits(first)
    second = turn(planner, card, need=30000)[0]                  # measured split -> decided again, under the fit
    assert 30000 <= second < first and card.fits(second)
    assert turn(planner, card, need=30000)[0] == second and card.loads == [first, second]
    # Off: as before (the split load stays)
    card = Fake8GbCard()
    off = planner_on(card, tmp_path / "off", monkeypatch, whole_on_gpu=False)
    assert turn(off, card, need=30000)[0] == turn(off, card, need=30000)[0] == 40960


def test_never_below_the_turn_need_even_when_it_cannot_be_whole(tmp_path, monkeypatch):
    card = Fake8GbCard()
    card.load(QWEN35_9B.name, 49152)
    planner = planner_on(card, tmp_path, monkeypatch)
    sizes = turn(planner, card, need=38000)                      # a need beyond the whole fit (32k)
    assert min(sizes) >= 38000 and max(sizes) <= 49152


# --------------------------------------------------------------------------- #
# 3. The user's choices still win
# --------------------------------------------------------------------------- #

def test_a_manual_choice_and_the_quality_caps_still_win(tmp_path, monkeypatch):
    card = Fake8GbCard()
    planner = planner_on(card, tmp_path, monkeypatch)
    planner.set_context_override(QWEN35_9B.name, 65536)
    assert set(turn(planner, card, need=26000)) == {65536}       # the menu's choice, split or not
    card = Fake8GbCard(free_mb=24000)                            # a big card: the cap (ollama.context_caps) binds
    planner = planner_on(card, tmp_path / "big", monkeypatch, quality_caps=((14.0, 16384), (None, 131072)))
    assert turn(planner, card, need=12000)[0] == 16384


def test_the_setting_reaches_the_policy():
    from types import SimpleNamespace

    assert ContextPolicy().whole_on_gpu is True
    assert ContextPolicy.from_settings(SimpleNamespace(ollama=SimpleNamespace(context_whole_on_gpu=False))).whole_on_gpu \
        is False
    from engine.core.settings.models import OllamaSettings
    assert OllamaSettings().context_whole_on_gpu is True


# --------------------------------------------------------------------------- #
# 4. The coding rematch of 2026-12-14: a turn whose need grows mid-turn
# --------------------------------------------------------------------------- #

def steps(planner: MemoryPlanner, card: Fake8GbCard, needs: list[int]) -> list[int]:
    """One turn whose steps need different contexts (the prompt grows as files are read)."""
    run(planner.begin_turn(QWEN35_9B))
    planner.turn_opened()
    sizes = []
    for need in needs:
        planner._running_cache = None
        options = run(planner.options_for(QWEN35_9B, 16384, min_ctx=need))
        card.load(QWEN35_9B.name, options["num_ctx"])
        planner._running_cache = None
        sizes.append(options["num_ctx"])
    planner.turn_closed()
    return sizes


def test_a_need_that_grows_mid_turn_stays_whole_on_the_gpu(tmp_path, monkeypatch):
    # Live: 20480 whole, then the turn's need grew and the jump (x1.5, then the headroom) took it to 36864 and 40960,
    # 1-2 of the 9B's 33 layers on the CPU while 32768 fits whole on the card
    card = Fake8GbCard()
    planner = planner_on(card, tmp_path, monkeypatch)
    assert steps(planner, card, [15000, 15000, 28000, 28000]) == [20480, 20480, 28672, 28672]
    assert steps(planner, card, [15000, 28000]) == [28672, 28672]          # the hold adds no headroom past the fit
    assert steps(planner, card, [15000, 31000]) == [28672, 32768]          # a larger need: the need itself
    assert all(card.fits(ctx) for ctx in card.loads) and card.loads == [20480, 28672, 32768]


def test_a_load_measured_whole_bounds_the_ceiling_a_partial_load_gives(tmp_path, monkeypatch):
    # Live: whole at 20480, then 88% at 36864; the partial load alone gave a ceiling of 4096
    card = Fake8GbCard()
    planner = planner_on(card, tmp_path, monkeypatch)
    card.load(QWEN35_9B.name, 20480)
    run(planner.measure(QWEN35_9B))
    planner._running_cache = None
    card.load(QWEN35_9B.name, 40960)
    run(planner.measure(QWEN35_9B))
    ceiling = planner._whole_ceiling[QWEN35_9B.name]
    assert 20480 <= ceiling < 40960 and card.fits(ceiling)


def test_the_growth_keeps_its_jump_when_the_rule_is_off(tmp_path, monkeypatch):
    card = Fake8GbCard()
    off = planner_on(card, tmp_path, monkeypatch, whole_on_gpu=False, within_memory=False)
    sizes = steps(off, card, [15000, 28000])
    assert sizes[1] == 36864                     # as before: max(need x1.25, current x1.5)
    # performance.prompt_within_memory (on by default): the jump stops at what the memory allows, the need itself
    card = Fake8GbCard()
    within = planner_on(card, tmp_path, monkeypatch, whole_on_gpu=False)
    assert steps(within, card, [15000, 28000])[1] == 28672
