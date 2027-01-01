"""
A card other programs use too (ollama.context_shared_card; engine/llm/residency/shared_card.py).

The day of 2026-12-28 on a fake 8 GB card: a 9B that fits whole at 32768 tokens is loaded while another program holds
3 GB, grows, and must be whole again when the card is free. Every case also runs with the switch off, where the
behaviour is the one of before.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from engine.llm.catalogue.model_registry import ModelInfo
from engine.llm.context.context_calibration import CalibrationStore, CostModel
from engine.llm.residency import memory_planner as mp
from engine.llm.residency.memory_planner import ContextPolicy, GpuMemory, MemoryPlanner
from engine.llm.residency.shared_card import shared_cost, split_ceiling, whole_target

MB = 1024 * 1024
INFO = {"general.architecture": "qwen35", "qwen35.block_count": 32, "qwen35.attention.head_count": 16,
        "qwen35.attention.head_count_kv": None, "qwen35.attention.key_length": 256,
        "qwen35.attention.value_length": 256, "qwen35.embedding_length": 4096,
        "qwen35.full_attention_interval": 4, "qwen35.ssm.state_size": 128, "qwen35.context_length": 262144}
TENSORS = [{"name": f"blk.{i}.attn_{kind}.weight", "shape": [4096, 1024]}
           for i in range(3, 32, 4) for kind in ("k", "v")]
MODEL = ModelInfo(name="qwen3.5:9b", capabilities=["tools", "thinking"], context_length=262144,
                  size_bytes=5000 * MB, parameter_size="9.7B", family="qwen35", quantization="Q4_K_M")


def run(coroutine):
    return asyncio.run(coroutine)


@pytest.fixture(autouse=True)
def cache_type(monkeypatch):
    monkeypatch.setattr(mp.policy, "ollama_kv_cache_type", lambda: "q8_0")
    monkeypatch.setattr(mp.policy, "ollama_num_parallel", lambda: 1)


class Card:
    """Ollama on an 8 GB card: sizes as measured on 2026-12-28 (5528 MB at 16384, about 25 KB per token, a split load
    overstated by 900 MB), `foreign` MB held by programs that are not Ollama."""

    TOTAL, FREE, EXTRA, MARGIN, CPU = 8192, 7700, 300, 500, 900

    def __init__(self):
        self.foreign, self.entry, self.loads = 0, None, []

    def size(self, ctx):
        return 5120 + 25 * ctx / 1024

    def fits(self, ctx):
        return self.size(ctx) + self.EXTRA + self.MARGIN <= self.FREE - self.foreign

    def load(self, ctx):
        if self.entry and self.entry["context_length"] == ctx:
            return
        self.loads.append(ctx)
        size = self.size(ctx)
        vram = size if self.fits(ctx) else self.FREE - self.foreign - self.EXTRA - self.MARGIN
        size = size if self.fits(ctx) else size + self.CPU
        self.entry = {"name": MODEL.name, "model": MODEL.name, "context_length": ctx, "size": int(size * MB),
                      "size_vram": int(vram * MB)}

    @property
    def whole(self):
        return self.entry["size_vram"] == self.entry["size"]

    async def gpu(self):
        used = self.foreign + (self.entry["size_vram"] / MB + self.EXTRA if self.entry else 0)
        free = int(self.FREE - used)
        return GpuMemory(self.TOTAL, self.TOTAL - free, free, True)

    async def unload_model(self, name):
        self.entry = None

    async def list_running(self):
        return [dict(self.entry)] if self.entry else []

    async def show_model(self, name):
        return {"model_info": INFO, "tensors": TENSORS}

    async def list_models(self):
        return []


def planner_on(card, folder, monkeypatch, shared=True):
    monkeypatch.setattr(mp.planner, "query_gpu_memory", card.gpu)
    planner = MemoryPlanner(card, 16384, policy=ContextPolicy(shared_card=shared), overrides_file=folder / "ctx.json")
    planner.ram = lambda: {"total_mb": 64000, "available_mb": 45000}
    return planner


def forget_caches(planner):
    planner._running_cache = planner._gpu_cache = None


def step(planner, card, need):
    forget_caches(planner)
    ctx = run(planner.options_for(MODEL, 16384, min_ctx=need))["num_ctx"]
    card.load(ctx)
    forget_caches(planner)
    return ctx


def turn(planner, card, *needs):
    """In the engine's order (engine/agents/chat/turn_phases/prepare.py): the turn is opened, then measured."""
    forget_caches(planner)
    planner.turn_opened()
    try:
        run(planner.begin_turn(MODEL))
        return [step(planner, card, need) for need in needs]
    finally:
        planner.turn_closed()


# ---- the day of 28 December --------------------------------------------------------------------------------- #

def the_day(card, planner):
    """Whole on the free card, evicted, loaded again while another program holds 3 GB, then the card is free."""
    turn(planner, card, 18000, 18000)
    assert card.whole
    card.entry, card.foreign = None, 3000
    turn(planner, card, 18000, 27000)
    turn(planner, card, 20000)                                   # measured split while the card is taken
    assert not card.whole
    card.foreign = 0
    return turn(planner, card, 20000, 20000)


def test_a_model_split_on_a_crowded_card_is_whole_again_when_the_card_is_free(tmp_path, monkeypatch):
    card = Card()
    planner = planner_on(card, tmp_path, monkeypatch)
    sizes = the_day(card, planner)
    assert card.whole and len(set(sizes)) == 1 and sizes[0] >= 27000
    loads = list(card.loads)
    turn(planner, card, 20000, 20000)
    turn(planner, card, 27000)
    assert card.loads == loads                                   # then stable: no other reload


class RealCard(Card):
    """The sizes measured in the check of 2026-12-29: 5704 MB at 24576 tokens and 88 MB a step, 1063 MB beside them. Of
    the 7826 MB free Ollama sees 7675 and keeps 1927 beyond a projection 240 MB under the size: 28672 tokens are whole
    with 196 MB to spare. A split load is reported 739 MB larger."""

    FREE, EXTRA, MARGIN, CPU = 7826, 1063, 1927 - 240 + 151 - 1063, 739

    def size(self, ctx):
        return 5176 + 88 * ctx / 4096


def test_on_the_real_sizes_one_load_brings_it_back_at_the_same_context(tmp_path, monkeypatch):
    monkeypatch.setattr(mp.policy, "ollama_kv_cache_type", lambda: "f16")
    card = RealCard()
    planner = planner_on(card, tmp_path, monkeypatch)
    turn(planner, card, 18000, 18000)
    card.entry, card.foreign = None, 3000
    turn(planner, card, 18000, 27000)
    turn(planner, card, 20000)
    assert card.entry["context_length"] == 28672 and not card.whole
    card.foreign, before = 0, len(card.loads)
    for _ in range(3):
        assert turn(planner, card, 20000) == [28672] and card.whole
    assert card.loads[before:] == [28672]


def test_off_it_stays_split_as_before(tmp_path, monkeypatch):
    card = Card()
    the_day(card, planner_on(card, tmp_path, monkeypatch, shared=False))
    assert not card.whole


def test_nothing_is_loaded_again_while_the_card_is_still_taken(tmp_path, monkeypatch):
    card = Card()
    planner = planner_on(card, tmp_path, monkeypatch)
    turn(planner, card, 18000)
    card.entry, card.foreign = None, 3000
    turn(planner, card, 18000, 18000)
    loads = list(card.loads)
    for _ in range(4):
        turn(planner, card, 18000, 18000)
    assert card.loads == loads


def test_a_try_that_comes_out_split_is_not_repeated(tmp_path, monkeypatch):
    # the runtime keeps more memory free than what was measured: one try for that much room, not one a turn
    card = Card()
    planner = planner_on(card, tmp_path, monkeypatch)
    turn(planner, card, 18000)
    card.entry, card.foreign = None, 3000
    turn(planner, card, 27000)
    card.foreign, card.MARGIN = 0, 2600
    for _ in range(6):
        turn(planner, card, 20000)
    assert len(card.loads) <= 2 + 1 + mp.MAX_RECALIBRATIONS


def test_never_inside_a_running_turn(tmp_path, monkeypatch):
    card = Card()
    planner = planner_on(card, tmp_path, monkeypatch)
    turn(planner, card, 18000, 18000)
    card.entry, card.foreign = None, 3000
    turn(planner, card, 18000)
    planner.turn_opened()                                        # another chat is in the middle of its turn
    step(planner, card, 18000)
    card.foreign = 0
    forget_caches(planner)
    assert run(planner._take_room_back(MODEL)) is False          # e.g. an editor's request through the API
    planner.turn_opened()
    assert run(planner._take_room_back(MODEL)) is False and MODEL.name not in planner._reload_to
    planner.turn_closed()
    planner.turn_closed()
    planner.turn_opened()
    assert run(planner._take_room_back(MODEL)) is True


def test_a_manual_choice_is_left_alone(tmp_path, monkeypatch):
    card = Card()
    planner = planner_on(card, tmp_path, monkeypatch)
    turn(planner, card, 18000)
    card.entry, card.foreign = None, 3000
    planner.set_context_override(MODEL.name, 65536)
    turn(planner, card, 18000)
    card.foreign = 0
    assert set(turn(planner, card, 18000)) == {65536}


# ---- the turn's pin ----------------------------------------------------------------------------------------- #

def evicted_in_the_turn(card, planner):
    planner.turn_opened()
    step(planner, card, 18000)
    planner._turn_pins[MODEL.name] = 57344                       # what a growth on the crowded card had pinned
    card.entry = None                                            # another program's model took its place
    ctx = step(planner, card, 20000)
    planner.turn_closed()
    return ctx


def test_a_model_evicted_in_the_turn_comes_back_at_the_plan_not_at_the_pin(tmp_path, monkeypatch):
    card = Card()
    ctx = evicted_in_the_turn(card, planner_on(card, tmp_path, monkeypatch))
    assert 20000 <= ctx < 57344 and card.whole
    card = Card()
    assert evicted_in_the_turn(card, planner_on(card, tmp_path / "off", monkeypatch, shared=False)) == 57344


def test_the_pin_holds_while_the_model_is_loaded_and_for_the_need_of_the_turn(tmp_path, monkeypatch):
    card = Card()
    planner = planner_on(card, tmp_path, monkeypatch)
    planner.turn_opened()
    step(planner, card, 30000)
    assert not run(planner._pin_released(MODEL.name, 32768))     # loaded: a smaller size would be a reload
    card.entry = None
    forget_caches(planner)
    assert not run(planner._pin_released(MODEL.name, 28672))     # under the largest need of this turn
    assert run(planner._pin_released(MODEL.name, 32768))


# ---- what is kept on disk ------------------------------------------------------------------------------------ #

def test_a_split_load_never_replaces_a_whole_one_and_the_file_keeps_its_format(tmp_path):
    store = CalibrationStore(tmp_path / "c.json")
    store.record("m", ctx=32768, size_mb=5632, vram_mb=5632, keep_whole=True)
    store.record("m", ctx=32768, size_mb=6602, vram_mb=5328, overhead_mb=2575, keep_whole=True)
    points = json.loads((tmp_path / "c.json").read_text())["m"]["points"]
    assert [(p["ctx"], p["size_mb"]) for p in points] == [(32768, 5632.0)] and set(points[0]) == {
        "ctx", "size_mb", "vram_mb", "t"}
    for i in range(12):                                          # many split loads never push the whole one out
        store.record("m", ctx=36864 + 4096 * i, size_mb=7000, vram_mb=5000, keep_whole=True)
    assert any(p["ctx"] == 32768 for p in store.entry("m")["points"])
    store.record("m", ctx=32768, size_mb=6602, vram_mb=5328)     # off: as before, the last load wins
    assert [p["size_mb"] for p in store.entry("m")["points"] if p["ctx"] == 32768] == [6602.0]


def test_the_file_of_that_day_is_read_right_on_the_free_card(tmp_path, monkeypatch):
    # the measurements found on disk: one whole load, five split ones, a margin of 2146 MB
    points = [(16384, 5528.7, 5528.7), (61440, 7297.9, 5841.1), (28672, 6480.7, 5405.0), (32768, 6602.3, 5328.5),
              (36864, 6716.2, 4638.5), (57344, 7264.8, 5305.4)]
    entry = {"extra_mb": 241.3, "file_mb": 5000, "overhead_mb": 2146.5, "parallel": 1, "updated": 1,
             "points": [{"ctx": c, "size_mb": s, "vram_mb": v, "t": i} for i, (c, s, v) in enumerate(points)]}

    def fresh(shared, folder):
        folder.mkdir()
        (folder / "context_calibration.json").write_text(json.dumps({"qwen3.5:9b|Q4_K_M|q8_0": entry}))
        card = Card()
        turn(planner_on(card, folder, monkeypatch, shared), card, 22000)
        return card

    assert fresh(True, tmp_path / "on").whole
    cost = shared_cost(entry, analytic_bpt=25 * 1024, analytic_min_mb=5300, min_ctx=8192, reserve_mb=900)
    assert cost.points == 1 and cost.overhead_mb == pytest.approx(1141.3)
    assert cost.size_mb(32768) == pytest.approx(5928.7)          # measured whole: 5632-5880, split: 6602


# ---- the arithmetic ------------------------------------------------------------------------------------------ #

COST = CostModel("calibrated", 5128.0, 25 * 1024, 900.0, 1)
WHOLE = [{"ctx": 16384, "size_mb": 5528.0, "vram_mb": 5528.0}]


def test_a_split_load_says_nothing_about_a_larger_room():
    split = {"ctx": 36864, "vram_mb": 5700.0, "room_mb": 6700.0}
    assert split_ceiling(split, 7700, WHOLE, COST) == 0
    assert 16384 <= split_ceiling(split, 6700, WHOLE, COST) < 36864
    assert split_ceiling({**split, "vram_mb": 4600.0, "room_mb": 5000.0}, 5000, WHOLE, COST) == 4096
    assert split_ceiling(split, 6700, [], COST) == 0             # never seen whole: the estimate alone


def test_the_context_a_split_model_is_loaded_again_with():
    assert whole_target(57344, 28672, COST, 7000) == 36864       # the largest that is whole
    assert whole_target(28672, 32768, COST, 7000) == 32768       # the need is larger than the loaded context
    assert whole_target(28672, 28672, COST, 7000) == 28672       # the same size: the planner unloads it first
    assert whole_target(28672, 28672, COST, 6750) == 28672
    assert whole_target(28672, 28672, COST, 6600) == 0           # the need is not whole in that room
    assert whole_target(57344, 45056, COST, 7000) == 0           # the need does not fit whole
    assert whole_target(12288, 4096, COST, 7700, native=8192) == 8192


def test_the_switch_is_on_by_default_and_reaches_the_policy():
    from types import SimpleNamespace

    from engine.core.settings.models import OllamaSettings
    assert OllamaSettings().context_shared_card is True and ContextPolicy().shared_card is False
    assert ContextPolicy.from_settings(SimpleNamespace(ollama=SimpleNamespace(context_shared_card=True))).shared_card
