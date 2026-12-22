"""
The other GPU helpers follow Parakeet's rule (engine/llm/residency/helper_gpu.py; found live 2026-12-22: a helper on
the GPU held 6.2 GB of 8 and the chat model wrote at 6.9 tokens/s instead of 76): "auto" takes the GPU only when the
free VRAM covers the chat model's planned footprint + the helper's need + the planner's reserve, else the CPU; on the
GPU a request is a shared GPU use and the helper gives way to a generation or a chat model's load, never mid-request.

  speak_with_voice   one Chatterbox / Qwen3-TTS / WhisperSpeech run (engine/tools/media/voices.py)
  separate_audio     one Demucs / BS-RoFormer run (engine/tools/media/separation.py)
  local reranker     a cross-encoder in the engine's process (engine/knowledge/reranker.py: GpuResident)
  pyannote           the diarization pipeline in the engine's process (diarization/backends.py: GpuResident)

Fake services, fake torch, fake models: no GPU, no model.
"""

from __future__ import annotations

import asyncio
import sys
import time
from types import SimpleNamespace

import numpy as np
import pytest

from engine.assistant.speech.diarization import backends
from engine.knowledge import reranker as reranker_module
from engine.llm.residency import gpu_coordinator, helper_gpu
from engine.llm.residency.gpu_coordinator import GpuCoordinator
from engine.llm.residency.helper_gpu import GpuResident
from engine.tools.media import separation, voices
from tests.unit.llm.residency.test_helper_gpu_room import CHAT, services, whole


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(gpu_coordinator, "_ENGINE", None)
    backends.clear_engines()
    backends._resident_of.clear()
    yield
    helper_gpu._HOLDING.clear()
    backends.clear_engines()
    backends._resident_of.clear()


async def _engine(engine_services) -> GpuCoordinator:
    gpu = GpuCoordinator()
    gpu.bind(asyncio.get_running_loop())
    gpu.engine_services = engine_services
    return gpu


class FakeCuda:
    def __init__(self, available: bool = True):
        self.available, self.emptied = available, 0

    def is_available(self):
        return self.available

    def empty_cache(self):
        self.emptied += 1


# --------------------------------------------------------------------------- the in-process lease

def test_a_resident_model_on_the_gpu_is_dropped_when_wanted_never_in_use_and_after_its_idle_time(monkeypatch):
    cuda = FakeCuda()
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(cuda=cuda))
    dropped: list[str] = []
    resident = GpuResident("test model", lambda: dropped.append("x"), idle_s=0.2)

    async def scenario():
        await _engine(None)                                        # without an engine nothing is coordinated
        resident.placed("cpu")
        assert helper_gpu.holding() == [] and await helper_gpu.give_way(CHAT.name, "test") == []
        resident.placed("cuda")
        await asyncio.sleep(0.05)
        assert helper_gpu.holding() == ["test model"]
        with resident.counted():                                   # a request in progress: kept
            assert await helper_gpu.give_way(CHAT.name, "test") == [] and dropped == []
        assert await helper_gpu.give_way(CHAT.name, "test") == ["test model"]
        assert dropped == ["x"] and cuda.emptied == 1 and helper_gpu.holding() == [] and not resident.on_gpu
        resident.placed("cuda")
        await asyncio.sleep(0.5)                                   # unused: its idle time
        assert dropped == ["x", "x"] and helper_gpu.holding() == []

    asyncio.run(scenario())


# --------------------------------------------------------------------------- speak_with_voice

def test_speak_with_voice_takes_the_gpu_only_with_room_and_holds_a_shared_use(monkeypatch):
    async def memory():
        return SimpleNamespace(available=True, free_mb=voices.MIN_FREE_VRAM_FOR_GPU_MB)

    monkeypatch.setattr(voices, "query_gpu_memory", memory)

    async def scenario():
        assert await voices.synthesis_device() == "cuda"            # no engine (a script): the free VRAM alone
        gpu = await _engine(services(7600))
        assert await voices.synthesis_device() == "cpu"             # the chat model's 5.2 GB come first
        gpu.engine_services = services(voices.MIN_FREE_VRAM_FOR_GPU_MB + 1000, loaded=[whole(CHAT)])
        assert await voices.synthesis_device() == "cuda"
        async with gpu.preemptible("fine-tuning run"):
            assert await voices.synthesis_device() == "cpu"

    asyncio.run(scenario())


# --------------------------------------------------------------------------- separate_audio

def test_separation_auto_takes_the_gpu_only_with_room_beside_the_chat_model(tmp_path, monkeypatch):
    from engine.llm.residency import gpu_memory

    async def memory():
        return gpu_memory.GpuMemory(8000, 1000, 7000, True)

    monkeypatch.setattr(gpu_memory, "query_gpu_memory", memory)
    settings = SimpleNamespace(audio=SimpleNamespace(separation_device="auto"))
    model = SimpleNamespace(vram_mb=3000)

    async def device(engine_services=None, wanted="auto"):
        settings.audio.separation_device = wanted
        gpu = GpuCoordinator()
        gpu.bind(asyncio.get_running_loop())
        gpu.engine_services = engine_services
        chosen, slot = await separation.choose_device(SimpleNamespace(settings=settings,
                                                                      ollama=SimpleNamespace(gpu=gpu)), model)
        return chosen

    async def scenario():
        assert await device() == "cuda"                                         # no services: as before
        assert await device(services(7000)) == "cpu"                            # 5.2 GB planned + 3 GB > 7 GB
        assert await device(services(7000, loaded=[whole(CHAT)])) == "cuda"     # whole already: room left
        assert await device(services(7000, loaded=[whole(CHAT, 0.5)])) == "cpu"  # never beside a split model
        assert await device(services(7000), wanted="cuda") == "cuda"            # asked explicitly

    asyncio.run(scenario())


# --------------------------------------------------------------------------- the local reranker

class FakeCrossEncoder:
    def __init__(self, device, slow=0.0):
        self.device, self.slow = device, slow

    def predict(self, pairs):
        time.sleep(self.slow)
        return [float(len(passage)) for _query, passage in pairs]


def _reranker(monkeypatch, free_mb: int = 8000, slow: float = 0.0):
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(cuda=FakeCuda()))

    async def probe():
        return SimpleNamespace(available=True, free_mb=free_mb)

    found = reranker_module.Reranker(mode="local", gpu_probe=probe)
    found._status = reranker_module.RerankerStatus(reranker_module.LOCAL, "bge-reranker-base", "", "")
    loads: list[str] = []

    def load(model, device):
        loads.append(device)
        return FakeCrossEncoder(device, slow)

    monkeypatch.setattr(found, "_load_local", load)
    return found, loads


def test_the_local_reranker_auto_takes_the_gpu_only_with_room(monkeypatch):
    async def scenario():
        found, loads = _reranker(monkeypatch)
        await found._local_scores("q", ["a", "bb"])                # no engine: the free VRAM alone, as before
        assert loads == ["cuda"]
        gpu = await _engine(services(6000))                        # 5200 planned + 700 + 912 of reserve > 6000
        found, loads = _reranker(monkeypatch)
        await found._local_scores("q", ["a", "bb"])
        assert loads == ["cpu"] and helper_gpu.holding() == []      # the chat model's plan comes first
        gpu.engine_services = services(3000, loaded=[whole(CHAT)])
        found, loads = _reranker(monkeypatch)
        assert await found._local_scores("q", ["a", "bb"]) == [1.0, 2.0]
        assert loads == ["cuda"] and helper_gpu.holding() == ["local reranker"]

    asyncio.run(scenario())


def test_the_local_reranker_gives_the_gpu_back_never_during_a_rerank(monkeypatch):
    async def scenario():
        gpu = await _engine(services(3000, loaded=[whole(CHAT)]))
        found, loads = _reranker(monkeypatch, slow=0.4)
        ranking = asyncio.create_task(found._local_scores("q", ["a", "bb"]))
        await asyncio.sleep(0.2)
        assert await helper_gpu.give_way(CHAT.name, "test") == []   # a rerank in progress is never cut
        await ranking
        assert await helper_gpu.give_way(CHAT.name, "test") == ["local reranker"]
        assert found._model is None and helper_gpu.holding() == []
        await found._local_scores("q", ["a"])                       # loaded again at the next rerank
        assert loads == ["cuda", "cuda"]
        async with gpu.exclusive():                                 # a generation drops it too
            assert found._model is None

    asyncio.run(scenario())


# --------------------------------------------------------------------------- pyannote

class FakePipeline:
    def __init__(self, slow: float = 0.0):
        self.device, self.slow = None, slow

    def to(self, device):
        self.device = device

    def __call__(self, audio, **options):
        time.sleep(self.slow)
        segment = SimpleNamespace(start=0.0, end=1.0)
        return SimpleNamespace(itertracks=lambda yield_label: iter([(segment, "A", "SPEAKER_00")]))


def _pyannote(monkeypatch, slow: float = 0.0, cuda: bool = True) -> list[FakePipeline]:
    made: list[FakePipeline] = []

    def from_pretrained(name):
        made.append(FakePipeline(slow))
        return made[-1]

    audio = SimpleNamespace(Pipeline=SimpleNamespace(from_pretrained=from_pretrained))
    monkeypatch.setitem(sys.modules, "pyannote", SimpleNamespace(audio=audio))
    monkeypatch.setitem(sys.modules, "pyannote.audio", audio)
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(cuda=FakeCuda(cuda), device=lambda name: name,
                                                              from_numpy=lambda array: array))
    return made


SETTINGS = SimpleNamespace(diarization_device="auto", diarization_pyannote_pipeline="local/pipeline")
SAMPLES = np.zeros(16000, dtype=np.float32)


def test_pyannote_auto_takes_the_gpu_only_with_room(monkeypatch):
    torch = SimpleNamespace(cuda=FakeCuda())
    assert backends.pyannote_device("auto", torch, room=lambda mb: None) == "cuda"         # no engine: as before
    assert backends.pyannote_device("auto", torch, room=lambda mb: "") == "cuda"
    assert backends.pyannote_device("auto", torch, room=lambda mb: "7600 MB free < ...") == "cpu"
    assert backends.pyannote_device("cuda", torch, room=lambda mb: "no room") == "cuda"     # asked explicitly
    assert backends.pyannote_device("auto", SimpleNamespace(cuda=FakeCuda(False))) == "cpu"
    made = _pyannote(monkeypatch)

    async def scenario():
        gpu = await _engine(services(7600))
        assert await asyncio.to_thread(backends._turns_pyannote, SAMPLES, SETTINGS, None) == [(0.0, 1.0, 0)]
        assert made[-1].device == "cpu" and helper_gpu.holding() == []
        backends.clear_engines()
        gpu.engine_services = services(4000, loaded=[whole(CHAT)])
        await asyncio.to_thread(backends._turns_pyannote, SAMPLES, SETTINGS, None)
        assert made[-1].device == "cuda" and helper_gpu.holding() == ["pyannote diarization"]

    asyncio.run(scenario())


def test_pyannote_on_the_gpu_gives_way_never_during_a_run(monkeypatch):
    made = _pyannote(monkeypatch, slow=0.4)

    async def scenario():
        await _engine(services(4000, loaded=[whole(CHAT)]))
        running = asyncio.create_task(asyncio.to_thread(backends._turns_pyannote, SAMPLES, SETTINGS, None))
        await asyncio.sleep(0.2)
        assert await helper_gpu.give_way(CHAT.name, "test") == []   # a diarization in progress is never cut
        await running
        assert await helper_gpu.give_way(CHAT.name, "test") == ["pyannote diarization"]
        assert backends._engines == {} and helper_gpu.holding() == []
        await asyncio.to_thread(backends._turns_pyannote, SAMPLES, SETTINGS, None)
        assert len(made) == 2 and made[-1].device == "cuda"         # loaded again at the next run

    asyncio.run(scenario())


def test_the_lease_of_a_thread_and_a_loop_worker_counts_with_a_generation():
    """use_async on the loop holds a shared use: a generation waits for the request, as use() from a thread."""
    async def scenario():
        gpu = await _engine(None)
        lease = helper_gpu.HelperLease("loop worker", lambda: 0)
        order: list[str] = []

        async def request():
            async with lease.use_async("cuda"):
                order.append("request")
                await asyncio.sleep(0.2)
                order.append("request done")

        async def generation():
            await asyncio.sleep(0.05)
            async with gpu.exclusive():
                order.append("generation")

        await asyncio.gather(request(), generation())
        assert order == ["request", "request done", "generation"]
        async with lease.use_async("cpu"):                         # the CPU takes nothing
            assert gpu.requests_in_progress == 0

    asyncio.run(scenario())


