"""
faster-whisper off the CPU follows the rule of the GPU helpers (engine/assistant/speech/whisper_gpu.py; found live
2026-12-22: a helper on the GPU pushed the chat model to the CPU, 6.9 tokens/s instead of 76):

  - speech.stt_device cpu (the default): nothing changes, nothing of the GPU rule is made;
  - auto: the GPU only with CUDA, no generation / background job, and room beside the chat model's planned footprint
    (helper_gpu.room); else the CPU; without a running engine "auto" as before; cuda asked explicitly: CUDA;
  - on the GPU a transcription is counted and is a shared GPU use; the models are dropped when the GPU is wanted
    (never during a transcription) and loaded again (room asked again) by the next one.

Fake faster-whisper, fake CTranslate2 count, fake room: no model, no GPU.
"""

from __future__ import annotations

import asyncio
import sys
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from engine.assistant.speech import speech_to_text, whisper_gpu
from engine.assistant.speech.speech_to_text import SpeechToText
from engine.llm.residency import gpu_coordinator, helper_gpu
from engine.llm.residency.gpu_coordinator import GpuCoordinator

MB = 1024 * 1024


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(gpu_coordinator, "_ENGINE", None)
    yield
    helper_gpu._HOLDING.clear()


class FakeWhisper:
    """faster_whisper.WhisperModel: where it was asked to run, and what a transcription saw."""
    made: list = []
    during: list = []
    gate: threading.Event | None = None

    def __init__(self, name, device, compute_type, local_files_only):
        assert local_files_only
        self.model = SimpleNamespace(device="cpu" if device == "cpu" else "cuda")
        FakeWhisper.made.append((name, device))

    def transcribe(self, samples, **options):
        if FakeWhisper.gate is not None:
            FakeWhisper.gate.wait(5)
        found = gpu_coordinator.engine_coordinator()
        FakeWhisper.during.append(found[0].requests_in_progress if found else None)
        return iter([SimpleNamespace(text=" ciao", start=0.0, end=1.0, words=[])]), None


@pytest.fixture
def stt_with(tmp_path, monkeypatch):
    FakeWhisper.made, FakeWhisper.during, FakeWhisper.gate = [], [], None
    folder = tmp_path / "faster-whisper-small"
    folder.mkdir()
    (folder / "model.bin").write_bytes(b"x" * 1000)
    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=FakeWhisper))
    monkeypatch.setattr(speech_to_text, "local_model_path", lambda name: str(folder))
    monkeypatch.setattr(speech_to_text, "decode_audio", lambda data: np.zeros(16000, dtype=np.float32))
    monkeypatch.setattr(whisper_gpu, "cuda_devices", lambda: 1)

    def make(device: str, idle_s: float = 0) -> SpeechToText:
        settings = SimpleNamespace(stt_model="small", stt_model_fast="", stt_model_accurate="", stt_device=device,
                                   stt_compute_type="int8", stt_language="", stt_fast_idle_s=0, stt_gpu_idle_s=idle_s,
                                   stt_parakeet="off")
        return SpeechToText(settings, speed_file=tmp_path / "speed.json")
    return make


# --------------------------------------------------------------------------- the choice of the device

def test_the_device_of_a_model_about_to_load():
    asked: list = []

    def room(reason):
        return lambda need: asked.append(need) or reason

    def device(setting, reason="", refused="", devices=1):
        return whisper_gpu.device_for(setting, "small", None, lambda s: refused, room(reason), lambda: devices)

    assert device("cpu", "no room") == "cpu" and device("cuda", "no room") == "cuda" and asked == []   # as configured
    assert device("auto") == "cuda" and asked == [1200]                    # room beside the chat model's plan
    assert device("auto", "5200 MB planned for qwen3.5:4b") == "cpu"
    assert device("auto", None) == "auto"                                  # no running engine: CTranslate2 chooses
    assert device("auto", refused="a generation holds the GPU") == "cpu" and len(asked) == 3
    assert device("auto", devices=0) == "cpu" and len(asked) == 3          # no CUDA: not even asked


def test_its_need_is_its_weights_plus_the_working_memory_else_an_estimate_by_name(tmp_path):
    (tmp_path / "model.bin").write_bytes(b"x" * (3 * MB))
    assert whisper_gpu.need_mb("large-v3", str(tmp_path)) == 3 + whisper_gpu.WORK_MB
    assert whisper_gpu.need_mb("large-v3", None) == 3800
    assert whisper_gpu.need_mb("tiny", str(tmp_path / "missing")) == 800
    assert whisper_gpu.need_mb("someone/custom", None) == whisper_gpu.DEFAULT_NEED_MB


def test_on_the_cpu_nothing_of_the_gpu_rule_is_made(stt_with):
    stt = stt_with("cpu")
    assert stt.transcribe(b"audio") == "ciao"
    assert FakeWhisper.made == [("small", "cpu")] and stt._gpu is None and helper_gpu.holding() == []


# --------------------------------------------------------------------------- with a running engine

def test_auto_takes_the_gpu_only_with_room_and_gives_it_back_when_wanted(stt_with, monkeypatch):
    answers = iter(["", "4800 MB free < 1700 MB for it + 5200 MB planned for qwen3.5:4b + 0 MB of reserve", ""])
    monkeypatch.setattr(helper_gpu, "room", lambda need: next(answers))
    stt = stt_with("auto")

    async def scenario():
        gpu = GpuCoordinator()
        gpu.bind(asyncio.get_running_loop())
        assert await asyncio.to_thread(stt.transcribe, b"audio") == "ciao"
        assert FakeWhisper.made == [("small", "cuda")] and FakeWhisper.during == [1]    # a shared GPU use
        await asyncio.sleep(0.05)
        assert helper_gpu.holding() == ["faster-whisper"]
        assert await helper_gpu.give_way("qwen3.5:4b", "test") == ["faster-whisper"]
        assert stt._model is None and helper_gpu.holding() == []
        assert await asyncio.to_thread(stt.transcribe, b"audio") == "ciao"            # no room now: the CPU
        assert FakeWhisper.made[-1] == ("small", "cpu") and FakeWhisper.during[-1] == 0
        assert helper_gpu.holding() == [] and await helper_gpu.give_way("qwen3.5:4b", "test") == []
        assert stt._model is not None                                                 # on the CPU it stays

    asyncio.run(scenario())


def test_a_transcription_in_progress_is_never_dropped_and_a_generation_waits_for_it(stt_with, monkeypatch):
    monkeypatch.setattr(helper_gpu, "room", lambda need: "")
    stt = stt_with("cuda")
    FakeWhisper.gate = threading.Event()

    async def scenario():
        gpu = GpuCoordinator()
        gpu.bind(asyncio.get_running_loop())
        running = asyncio.ensure_future(asyncio.to_thread(stt.transcribe, b"audio"))
        while not stt._gpu or not stt._gpu.resident.in_use or gpu.requests_in_progress == 0:
            await asyncio.sleep(0.01)
        assert await helper_gpu.give_way("qwen3.5:4b", "test") == [] and stt._model is not None
        entered = asyncio.Event()

        async def generation():
            async with gpu.exclusive():
                entered.set()

        waiting = asyncio.ensure_future(generation())
        await asyncio.sleep(0.1)
        assert not entered.is_set()                                  # the transcription holds a shared use
        FakeWhisper.gate.set()
        assert await running == "ciao"
        await asyncio.wait_for(waiting, 2)

    asyncio.run(scenario())


def test_on_the_gpu_the_models_are_dropped_after_their_idle_time(stt_with, monkeypatch):
    monkeypatch.setattr(helper_gpu, "room", lambda need: "")
    monkeypatch.setitem(sys.modules, "torch", None)                  # no torch in the engine: nothing to empty
    stt = stt_with("auto", idle_s=0.2)

    async def scenario():
        gpu = GpuCoordinator()
        gpu.bind(asyncio.get_running_loop())
        await asyncio.to_thread(stt.transcribe, b"audio")
        assert stt._model is not None
        await asyncio.sleep(0.5)
        assert stt._model is None and helper_gpu.holding() == []

    asyncio.run(scenario())
