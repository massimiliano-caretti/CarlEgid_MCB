"""
Slow-mode detection (engine/llm/residency/slow_mode.py): a model writing below a share of its own 90th-percentile speed.

  1. the judgement: enough samples, the configured share, off at 0;
  2. the recent speeds are kept per model + machine; a slow call is reported, a normal one is not;
  3. the handling: diagnosis in the note, one re-plan per session at the next turn (real memory planner), the
     embedding model unloaded from a split GPU;
  4. the agent loop: a slow step adds one note per turn and a "slow_mode" trace event; off = nothing.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.agents.strategy import strategy_budget
from engine.llm.residency import contention, slow_mode
from engine.llm.residency.memory_planner import MemoryPlanner
from engine.llm.catalogue.model_registry import ModelInfo
from tests.unit.agents.loop.test_agent_robustness import harness, run_turn, statuses  # noqa: F401  (fixture: real AgentLoop)


def run(coroutine):
    return asyncio.run(coroutine)


@pytest.fixture(autouse=True)
def isolated_stores():
    """The machine key and the cached speed stores are process globals: restored after every test."""
    saved = list(strategy_budget._MACHINE)
    yield
    strategy_budget._MACHINE[:] = saved
    strategy_budget.forget_stores()


def fake_services(tmp_path, ratio=0.4):
    strategy_budget.forget_stores()
    strategy_budget._MACHINE[:] = ["test-machine"]
    return SimpleNamespace(settings=SimpleNamespace(performance=SimpleNamespace(slow_mode_ratio=ratio,
                                                                                embedding_device="auto"),
                                                    paths=SimpleNamespace(data_dir=tmp_path)))


# --------------------------------------------------------------------------- #
# 1. Judgement
# --------------------------------------------------------------------------- #

def test_judge_needs_samples_and_uses_the_models_own_p90():
    usual = [50.0] * 9 + [60.0]
    assert slow_mode.judge(usual[:5], 5.0, 0.4) is None                   # too few samples
    assert slow_mode.judge(usual, 15.0, 0.4) == 50.0                      # 15 < 0.4 x 50
    assert slow_mode.judge(usual, 25.0, 0.4) is None
    assert slow_mode.judge(usual, 1.0, 0.0) is None                       # off
    # A slow machine is judged against itself: 3 tokens/s is normal where the usual is 4
    assert slow_mode.judge([4.0] * 10, 3.0, 0.4) is None


# --------------------------------------------------------------------------- #
# 2. Observation
# --------------------------------------------------------------------------- #

def test_observe_call_reports_a_slow_call_and_keeps_the_speeds(tmp_path):
    services = fake_services(tmp_path)
    for _ in range(10):
        assert run(slow_mode.observe_call(services, "m", 500, 10.0)) is None      # 50 tokens/s
    assert run(slow_mode.observe_call(services, "m", 20, 10.0)) is None           # too short to judge
    slow = run(slow_mode.observe_call(services, "m", 100, 10.0))                  # 10 tokens/s
    assert slow is not None and slow.usual == 50.0 and round(slow.speed) == 10
    store = strategy_budget.store_for(services)
    assert len(store.recent_gen_speeds("m", "test-machine")) == 11
    assert run(slow_mode.observe_call(services, "other", 100, 10.0)) is None      # per model
    store.save()
    strategy_budget.forget_stores()
    assert len(strategy_budget.store_for(services).recent_gen_speeds("m", "test-machine")) == 11   # persisted
    off = fake_services(tmp_path, ratio=0)
    assert run(slow_mode.observe_call(off, "m", 100, 10.0)) is None


def test_recent_speeds_are_bounded(tmp_path):
    services = fake_services(tmp_path)
    for _ in range(slow_mode.RECENT_KEPT + 20):
        run(slow_mode.observe_call(services, "m", 500, 10.0))
    assert len(strategy_budget.store_for(services).recent_gen_speeds("m", "test-machine")) == slow_mode.RECENT_KEPT


# --------------------------------------------------------------------------- #
# 3. Handling
# --------------------------------------------------------------------------- #

class SplitOllama:
    """The chat model 72% in VRAM, the embedding model in VRAM beside it."""

    def __init__(self):
        self.unloaded = []
        self.models = [{"name": "qwen3.5:4b", "size": 100, "size_vram": 72},
                       {"name": "bge-m3:latest", "size": 10, "size_vram": 10}]

    async def loaded_models(self, max_age=0):
        return [dict(m) for m in self.models]

    async def unload_model(self, name):
        self.unloaded.append(name)


def test_handle_diagnoses_replans_once_and_frees_the_embedding_vram(tmp_path, monkeypatch):
    services = fake_services(tmp_path)
    services.ollama = SplitOllama()
    services.memory_planner = MemoryPlanner(services.ollama, 16384)

    async def diagnose(ollama, model, seconds, **kwargs):
        return contention.Diagnosis(model=model, seconds=seconds, loaded=True, vram_percent=72)

    monkeypatch.setattr(contention, "diagnose", diagnose)
    slow = slow_mode.SlowCall(model="qwen3.5:4b", speed=6.2, usual=48.0, ratio=0.4)
    note, data = run(slow_mode.handle(services, slow))
    assert "72%" in note and "planned again" in note and data["replanned"] is True
    assert services.ollama.unloaded == ["bge-m3:latest"]
    assert "qwen3.5:4b" in services.memory_planner._pending
    # Once per session: the next slow call only notes it
    services.memory_planner._pending.clear()
    note, data = run(slow_mode.handle(services, slow))
    assert "planned again" not in note and data["replanned"] is False
    assert services.ollama.unloaded == ["bge-m3:latest"]


def test_the_replan_happens_at_the_next_turn_and_respects_a_manual_choice(tmp_path):
    client = SplitOllama()
    planner = MemoryPlanner(client, 16384, overrides_file=tmp_path / "ctx.json")
    assert planner.replan_after_slow_mode("qwen3.5:4b", "slow")
    assert not planner.replan_after_slow_mode("qwen3.5:4b", "slow again")
    planner.set_context_override("manual:7b", 32768)
    assert not planner.replan_after_slow_mode("manual:7b", "slow")

    async def no_measure(model):
        return None

    planner.measure = no_measure
    model = ModelInfo(name="qwen3.5:4b", capabilities=["tools"], context_length=262144)
    assert run(planner.begin_turn(model)) is True                    # decided again at the start of the turn
    assert "qwen3.5:4b" in planner._redecide and planner._recalibrating["qwen3.5:4b"]


def test_programs_on_the_gpu_are_named_and_gpu_setting_keeps_the_embedding(tmp_path, monkeypatch):
    services = fake_services(tmp_path)
    services.settings.performance.embedding_device = "gpu"
    services.ollama = SplitOllama()
    services.memory_planner = None

    async def diagnose(ollama, model, seconds, **kwargs):
        return contention.Diagnosis(model=model, seconds=seconds, loaded=True, vram_percent=100, nvidia_smi=True,
                                    programs=[contention.GpuProgram(42, "python3", 5300)])

    monkeypatch.setattr(contention, "diagnose", diagnose)
    note, data = run(slow_mode.handle(services, slow_mode.SlowCall("m", 3.0, 20.0, 0.4)))
    assert "python3 (pid 42, 5300 MB)" in note and data["replanned"] is False
    assert services.ollama.unloaded == []


def test_a_model_wholly_in_gpu_memory_is_not_planned_again(tmp_path, monkeypatch):
    """Slow at 100% in VRAM (ComfyUI or heat): a smaller context cannot help; the reload would lose the cache."""
    services = fake_services(tmp_path)
    services.ollama = SplitOllama()
    services.memory_planner = MemoryPlanner(services.ollama, 16384)

    async def diagnose(ollama, model, seconds, **kwargs):
        return contention.Diagnosis(model=model, seconds=seconds, loaded=True, vram_percent=100)

    monkeypatch.setattr(contention, "diagnose", diagnose)
    note, data = run(slow_mode.handle(services, slow_mode.SlowCall("qwen3.5:4b", 16.3, 51.1, 0.4)))
    assert "is writing slowly" in note and "planned again" not in note and data["replanned"] is False
    assert "qwen3.5:4b" not in services.memory_planner._pending and services.ollama.unloaded == []


# --------------------------------------------------------------------------- #
# 4. Agent loop
# --------------------------------------------------------------------------- #

def test_a_slow_step_adds_one_note_per_turn(harness, monkeypatch):
    h = harness
    strategy_budget.forget_stores()
    strategy_budget._MACHINE[:] = ["test-machine"]
    store = strategy_budget.store_for(h.services)
    for _ in range(12):
        store.add_gen_speed("coder:30b", "test-machine", 40.0, slow_mode.RECENT_KEPT)
    # Every step writes 100 tokens in 20 s: 5 tokens/s, far below the usual 40
    h.fake.final_extra = {"eval_count": 100, "eval_duration": 20 * 10 ** 9}

    async def diagnose(ollama, model, seconds, **kwargs):
        return contention.Diagnosis(model=model, seconds=seconds, loaded=True, vram_percent=64)

    monkeypatch.setattr(contention, "diagnose", diagnose)
    loop, final = run(run_turn(h, "Read the files", tool_steps=2))
    notes = [s for s in statuses(h) if "is writing slowly" in s]
    assert len(notes) == 1 and "64%" in notes[0]                      # three slow steps, one note
    assert "coder:30b" in h.services.memory_planner._pending

    h.events.clear()
    h.services.settings.performance.slow_mode_ratio = 0               # off: nothing at all
    run(run_turn(h, "Again", tool_steps=1))
    assert not [s for s in statuses(h) if "is writing slowly" in s]
