"""
A helper worker on the GPU (Parakeet, Granite-Docling: engine/llm/residency/helper_gpu.py) never pushes the chat model
off it. Found live 2026-12-22: Parakeet started on the GPU with 2.5 GB free, held 6.2 GB of 8, and qwen3.5:4b loaded
23% on the GPU (6.9 tokens/s instead of 76; a desktop request took 6 minutes).

  start   helper_gpu.room / chat_room: "auto" takes the GPU only when the free VRAM covers the chat model's planned
          footprint (the planner's fit estimate at its decided context; 0 when it is whole in VRAM already) + the
          worker's need + the planner's reserve; never while a loaded model is split; no GPU information = the CPU;
          from a worker's thread it asks the engine's loop, without a running engine it says None (the caller decides
          as before);
  yield   a model's load that does not fit beside the workers stops them first (OllamaClient.before_load), so does a
          tight plan (backend_yield.planner_yield) and a slow mode while split; a request in progress is never cut.

Fake services, fake leases and fake helper processes: no GPU, no model, no Ollama.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.assistant.speech.parakeet_worker import CUDA_CONTEXT_MB, ParakeetWorker
from engine.llm.catalogue.model_registry import ModelInfo
from engine.llm.residency import backend_yield, contention, gpu_coordinator, helper_gpu, slow_mode
from engine.llm.residency.gpu_coordinator import GpuCoordinator
from engine.llm.residency.gpu_memory import GpuMemory
from engine.llm.residency.helper_gpu import HelperLease
from tests.unit.assistant.speech.test_parakeet_stt import FAKE_HELPER, model_folder

MB = 1024 * 1024
CHAT = ModelInfo(name="qwen3.5:4b", capabilities=["tools"], context_length=262144, size_bytes=3232 * MB,
                 parameter_size="4.7B", family="qwen35")
AGENT = ModelInfo(name="qwen3.5:9b", capabilities=["tools"], context_length=262144, size_bytes=6600 * MB,
                  parameter_size="9B", family="qwen35")
PLANNED = {CHAT.name: 5200, AGENT.name: 7400}            # what the fake planner expects each load to take (MB)
RESERVE_MB = 912                                          # FIT_MARGIN_MB + 5% of 8 GB, as the planner's own
NEED_MB = 1536 + CUDA_CONTEXT_MB                          # Parakeet's default budget + the CUDA context


def run(coroutine):
    return asyncio.run(coroutine)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(gpu_coordinator, "_ENGINE", None)
    yield
    helper_gpu._HOLDING.clear()


class FakePlanner:
    def __init__(self, free_mb: int | None, total_mb: int = 8192):
        self.memory = GpuMemory(total_mb, total_mb - (free_mb or 0), free_mb or 0, free_mb is not None)
        self.contexts: list[int] = []
        self._gpu_cache = "cached"

    async def gpu(self, fresh: bool = False):
        return self.memory

    def context_decisions(self):
        return {CHAT.name: {"num_ctx": 32768}}

    async def fit_estimate(self, model, context):
        self.contexts.append(context)
        needed = PLANNED[model.name]
        return {"fits": needed <= self.memory.free_mb, "needed_mb": needed, "available_mb": self.memory.free_mb}

    def _vram_reserve_mb(self, gpu):
        return RESERVE_MB


class FakeOllama:
    def __init__(self, loaded=()):
        self.loaded, self.gpu = list(loaded), None

    async def loaded_models(self, max_age=2.0):
        return [dict(entry) for entry in self.loaded]


def services(free_mb: int | None, loaded=(), latest: str | None = None):
    models = {CHAT.name: CHAT, AGENT.name: AGENT}

    async def get(name):
        return models.get(name)
    return SimpleNamespace(memory_planner=FakePlanner(free_mb), ollama=FakeOllama(loaded), models=SimpleNamespace(get=get),
                           settings=SimpleNamespace(ollama=SimpleNamespace(default_model=CHAT.name, num_ctx=16384)),
                           residency=SimpleNamespace(latest_chat_model=lambda: latest), llamacpp=None)


def whole(model: ModelInfo, share: float = 1.0) -> dict:
    return {"name": model.name, "size": model.size_bytes, "size_vram": int(model.size_bytes * share)}


# --------------------------------------------------------------------------- the room at a start

def test_the_live_case_an_unloaded_chat_model_keeps_its_room():
    """8 GB, nothing loaded (7.6 GB free): 2.5 GB free was enough before; the chat model's 5.2 GB come first now."""
    found = run(helper_gpu.chat_room(services(7600), NEED_MB))
    assert "planned for qwen3.5:4b" in found and "7600 MB free" in found
    assert run(helper_gpu.chat_room(services(12000), NEED_MB)) == ""       # a bigger card holds both
    planner_contexts = services(12000)
    run(helper_gpu.chat_room(planner_contexts, NEED_MB))
    assert planner_contexts.memory_planner.contexts == [32768]             # the planner's decided context


def test_a_chat_model_whole_in_vram_leaves_the_rest_to_the_worker():
    assert run(helper_gpu.chat_room(services(3200, loaded=[whole(CHAT)]), NEED_MB)) == ""   # 2036 + 912 <= 3200
    assert run(helper_gpu.chat_room(services(2600, loaded=[whole(CHAT)]), NEED_MB)) != ""
    split = run(helper_gpu.chat_room(services(6000, loaded=[whole(CHAT, 0.23)]), NEED_MB))
    assert "split" in split and "23%" in split                              # never beside a split model
    on_cpu = {"name": "nomic-embed-text", "size": 300 * MB, "size_vram": 0}  # a CPU-only load is not a split
    assert run(helper_gpu.chat_room(services(3200, loaded=[whole(CHAT), on_cpu]), NEED_MB)) == ""


def test_the_latest_chat_model_counts_too_and_unknowns_mean_the_cpu():
    assert "qwen3.5:9b" in run(helper_gpu.chat_room(services(9000, latest=AGENT.name), NEED_MB))
    assert run(helper_gpu.chat_room(services(10500, latest=AGENT.name), NEED_MB)) == ""
    assert helper_gpu.chat_models(services(1, latest=CHAT.name)) == [CHAT.name]          # once
    assert run(helper_gpu.chat_room(services(None), NEED_MB)) == "no GPU memory information"
    unknown = services(12000)
    unknown.models = SimpleNamespace(get=lambda name: _model(ModelInfo(name=name, size_bytes=0)))
    assert "not known" in run(helper_gpu.chat_room(unknown, NEED_MB))
    remote = services(4000)
    remote.models = SimpleNamespace(get=lambda name: _model(None))                     # not a local model
    assert run(helper_gpu.chat_room(remote, NEED_MB)) == ""


async def _model(info):
    return info


def test_room_from_a_worker_thread_asks_the_engine_and_without_one_says_none():
    assert helper_gpu.room(NEED_MB) is None                                 # no engine (a script)

    async def scenario():
        gpu = GpuCoordinator()
        gpu.bind(asyncio.get_running_loop())
        assert await asyncio.to_thread(helper_gpu.room, NEED_MB) is None    # an engine without its services
        gpu.engine_services = services(7600)
        assert "planned for qwen3.5:4b" in await asyncio.to_thread(helper_gpu.room, NEED_MB)
        gpu.engine_services = services(3200, loaded=[whole(CHAT)])
        assert await asyncio.to_thread(helper_gpu.room, NEED_MB) == ""
        assert helper_gpu.room(NEED_MB) is None                             # never blocks the loop itself

    run(scenario())


def test_install_hands_the_services_to_the_engine_s_coordinator():
    found = SimpleNamespace(ollama=SimpleNamespace(gpu=GpuCoordinator()))
    backend_yield.install(found)
    assert found.ollama.gpu.engine_services is found and found.ollama.before_load is not None


def test_parakeet_auto_starts_on_the_cpu_while_the_chat_model_needs_the_gpu(tmp_path):
    helper = tmp_path / "fake_parakeet.py"
    helper.write_text(FAKE_HELPER, encoding="utf-8")

    def device_of(engine_services) -> str:
        gpu.engine_services = engine_services
        worker = ParakeetWorker(Path(sys.executable), model_folder(tmp_path), helper=helper, idle_s=0, device="auto",
                                free_vram=lambda: 99999)
        try:
            assert worker.warm()
            return worker.device
        finally:
            worker.stop()

    async def scenario():
        assert await asyncio.to_thread(device_of, services(7600)) == "cpu"                   # the live case
        assert await asyncio.to_thread(device_of, services(6000, loaded=[whole(CHAT, 0.23)])) == "cpu"
        assert await asyncio.to_thread(device_of, services(3200, loaded=[whole(CHAT)])) == "cuda"

    gpu = GpuCoordinator()

    async def bound():
        gpu.bind(asyncio.get_running_loop())
        await scenario()

    run(bound())


# --------------------------------------------------------------------------- the yield when the chat model loads

def worker_on_gpu(name: str = "Parakeet speech worker", busy: bool = False) -> HelperLease:
    """A lease registered as holding the GPU; its release says 0 while busy (a request in progress)."""
    def release() -> int:
        if busy:
            return 0
        helper_gpu._HOLDING.discard(lease)
        return 1

    lease = HelperLease(name, release)
    helper_gpu._HOLDING.add(lease)
    return lease


def test_a_load_that_does_not_fit_beside_the_worker_stops_it_first():
    worker_on_gpu()
    found = services(4000)                                                  # 5200 MB planned, 4000 free
    assert run(backend_yield.before_ollama_load(found, CHAT.name, {"num_ctx": 32768})) is None
    assert helper_gpu.holding() == []                                       # stopped before the load
    worker_on_gpu()
    assert run(backend_yield.before_ollama_load(services(7000), CHAT.name, {})) is None
    assert helper_gpu.holding() == ["Parakeet speech worker"]               # fits beside it: it stays
    assert run(backend_yield.before_ollama_load(services(4000, loaded=[whole(CHAT)]), CHAT.name, {})) is None
    assert run(backend_yield.before_ollama_load(services(4000), CHAT.name, {"num_gpu": 0})) is None
    assert helper_gpu.holding() == ["Parakeet speech worker"]               # loaded already / a CPU-only load
    helper_gpu._HOLDING.clear()
    worker_on_gpu(busy=True)
    run(backend_yield.before_ollama_load(services(4000), CHAT.name, {}))
    assert helper_gpu.holding() == ["Parakeet speech worker"]               # a transcription is never cut


def plan(gpu_layers: int, total: int = 32, limit: str = "gpu"):
    return SimpleNamespace(gpu_layers=gpu_layers, total_layers=total, limit=limit, num_ctx=16384)


def test_a_tight_plan_stops_the_workers_and_plans_again():
    planner, model = FakePlanner(4000), SimpleNamespace(name=CHAT.name)
    planner.yarn_backend = None
    worker_on_gpu()
    assert run(backend_yield.planner_yield(planner, model, plan(32), lambda budget: plan(32), 4000)) is False
    assert helper_gpu.holding() == ["Parakeet speech worker"]               # whole on the GPU beside it
    assert run(backend_yield.planner_yield(planner, model, plan(8), lambda budget: plan(32), 4000)) is True
    assert helper_gpu.holding() == [] and planner._gpu_cache is None        # the next plan sees the freed VRAM
    assert run(backend_yield.planner_yield(planner, model, plan(8), lambda budget: plan(32), 4000)) is False


def test_a_slow_mode_while_split_stops_the_workers(monkeypatch):
    async def diagnose(ollama, model, seconds, **kwargs):
        return contention.Diagnosis(model=model, seconds=seconds, loaded=True, vram_percent=23)

    monkeypatch.setattr(contention, "diagnose", diagnose)
    worker_on_gpu()
    found = SimpleNamespace(settings=SimpleNamespace(performance=SimpleNamespace(embedding_device="gpu")),
                            ollama=None, memory_planner=None, llamacpp=None)
    note, data = run(slow_mode.handle(found, slow_mode.SlowCall(CHAT.name, 6.9, 76.0, 0.4)))
    assert data["helpers_stopped"] == ["Parakeet speech worker"] and helper_gpu.holding() == []
