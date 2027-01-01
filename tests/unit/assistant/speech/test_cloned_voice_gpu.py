"""
The saved-voice workers (engine/assistant/speech/cloned_voice.py: Chatterbox, WhisperSpeech, Qwen3-TTS) never push
the chat model off the GPU, as Parakeet's (found live 2026-12-22: a helper on the GPU held 6.2 GB of 8 and the chat
model wrote at 6.9 tokens/s instead of 76):

  start   the GPU only when helper_gpu.room_here says the free VRAM covers the chat model's planned footprint + the
          worker's need + the planner's reserve; else the CPU; without a running engine the free VRAM alone;
  cap     on the GPU the helper gets its budget (CARLEGID_GPU_BUDGET_MB) and caps its CUDA allocator before the model
          loads (voice_clone.cap_gpu_memory), gives the cache back after every sentence; a start or a sentence out of
          the budget is spoken again on the CPU;
  yield   a generation, a chat model's load (give_way) stop the idle worker on the GPU, never one speaking a sentence;
          on the GPU it stops after its own idle time (speech.voice_gpu_idle_s).

Fake helper processes, fake torch, fake services: no GPU, no model.
"""

from __future__ import annotations

import asyncio
import json
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.assistant.speech import cloned_voice
from engine.llm.residency import gpu_coordinator, helper_gpu
from engine.llm.residency.gpu_coordinator import GpuCoordinator
from engine.sandbox.helpers import qwen3tts_tts, voice_clone, whisperspeech_tts
from tests.unit.llm.residency.test_helper_gpu_room import CHAT, services, whole

# Says its device and budget; "oom" runs out of a GPU budget, "slow" takes a while, LOAD_OOM fails the start on cuda
FAKE_HELPER = textwrap.dedent('''
    import json, os, sys, time, wave
    device = sys.argv[2]
    budget = os.environ.get("CARLEGID_GPU_BUDGET_MB", "")
    if device == "cuda" and os.environ.get("LOAD_OOM"):
        print("@@RESULT " + json.dumps({"ready": False, "error": "OutOfMemoryError", "out_of_memory": True}),
              flush=True)
        sys.exit(0)
    print("@@RESULT " + json.dumps({"ready": True, "device": device}), flush=True)
    for line in sys.stdin:
        request = json.loads(line)
        if request["text"] == "oom" and device == "cuda":
            print("@@RESULT " + json.dumps({"ok": False, "error": "OutOfMemoryError", "out_of_memory": True}),
                  flush=True)
            continue
        if request["text"] == "slow":
            time.sleep(0.6)
        with wave.open(request["output"], "wb") as out:
            out.setnchannels(1); out.setsampwidth(2); out.setframerate(24000)
            out.writeframes(b"\\x00\\x00" * 10)
        with open(request["output"] + ".json", "w") as note:
            json.dump({"device": device, "budget": budget}, note)
        print("@@RESULT " + json.dumps({"ok": True}), flush=True)
''')

NEED_MB = cloned_voice.QWEN3TTS_MIN_FREE_VRAM_MB


@pytest.fixture(autouse=True)
def _no_engine(monkeypatch):
    monkeypatch.setattr(gpu_coordinator, "_ENGINE", None)
    yield
    helper_gpu._HOLDING.clear()


def _worker(tmp_path: Path, **options) -> cloned_voice.ClonedVoiceSynthesizer:
    helper = tmp_path / "fake_voice.py"
    helper.write_text(FAKE_HELPER, encoding="utf-8")
    options.setdefault("idle_shutdown_s", 300)
    return cloned_voice.ClonedVoiceSynthesizer(Path(sys.executable), helper, engine="qwen3tts",
                                               min_free_vram_mb=NEED_MB, **options)


async def _engine(engine_services) -> GpuCoordinator:
    gpu = GpuCoordinator()
    gpu.bind(asyncio.get_running_loop())
    gpu.engine_services = engine_services
    return gpu


async def _speak(worker, tmp_path: Path, text: str = "Ciao.") -> None:
    await worker.synthesize(text, tmp_path / "ref.wav", "it")


def test_auto_takes_the_gpu_only_with_room_beside_the_chat_model(tmp_path):
    async def scenario():
        gpu = await _engine(services(7600))                       # nothing loaded: the chat model's 5.2 GB first
        worker = _worker(tmp_path)
        await _speak(worker, tmp_path)
        assert worker.device == "cpu" and helper_gpu.holding() == []
        await worker.shutdown()
        gpu.engine_services = services(6000, loaded=[whole(CHAT, 0.23)])      # never beside a split model
        await _speak(worker, tmp_path)
        assert worker.device == "cpu"
        await worker.shutdown()
        gpu.engine_services = services(NEED_MB + 1000, loaded=[whole(CHAT)])  # whole in VRAM, room for the worker
        await _speak(worker, tmp_path)
        assert worker.device == "cuda" and helper_gpu.holding() == ["qwen3tts saved-voice worker"]
        await worker.shutdown()
        assert worker.device == "" and helper_gpu.holding() == []

    asyncio.run(scenario())


def test_a_background_job_keeps_it_on_the_cpu_and_without_an_engine_the_free_vram_decides(tmp_path, monkeypatch):
    async def free(mb):
        return SimpleNamespace(available=True, free_mb=mb)

    async def scenario():
        worker = _worker(tmp_path)
        monkeypatch.setattr(cloned_voice, "query_gpu_memory", lambda: free(NEED_MB))
        await _speak(worker, tmp_path)                            # a script: as before
        assert worker.device == "cuda"
        await worker.shutdown()
        monkeypatch.setattr(cloned_voice, "query_gpu_memory", lambda: free(NEED_MB - 1))
        await _speak(worker, tmp_path)
        assert worker.device == "cpu"
        await worker.shutdown()
        gpu = await _engine(services(99999, loaded=[whole(CHAT)]))
        async with gpu.preemptible("fine-tuning run"):
            await _speak(worker, tmp_path)
        assert worker.device == "cpu"
        await worker.shutdown()

    asyncio.run(scenario())


def test_on_the_gpu_the_helper_gets_its_budget_and_a_sentence_out_of_it_is_spoken_on_the_cpu(tmp_path, monkeypatch):
    seen: list[dict] = []
    real_read_bytes = Path.read_bytes

    def read_bytes(path):
        note = Path(str(path) + ".json")
        if note.exists():
            seen.append(json.loads(note.read_text()))
        return real_read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)

    async def scenario():
        await _engine(services(NEED_MB + 1000, loaded=[whole(CHAT)]))
        worker = _worker(tmp_path)
        await _speak(worker, tmp_path)
        assert seen[-1] == {"device": "cuda", "budget": str(NEED_MB - cloned_voice.CUDA_CONTEXT_MB)}
        await _speak(worker, tmp_path, "oom")
        assert seen[-1] == {"device": "cpu", "budget": ""} and worker.device == "cpu"
        assert helper_gpu.holding() == []                          # on the CPU it no longer holds the GPU
        await worker.shutdown()
        monkeypatch.setenv("LOAD_OOM", "1")                        # the model does not load within the budget
        await _speak(worker, tmp_path)
        assert worker.device == "cpu" and seen[-1]["device"] == "cpu"
        await worker.shutdown()

    asyncio.run(scenario())


def test_a_generation_or_a_chat_model_s_load_stops_it_never_mid_sentence(tmp_path):
    async def scenario():
        gpu = await _engine(services(NEED_MB + 1000, loaded=[whole(CHAT)]))
        worker = _worker(tmp_path)
        await _speak(worker, tmp_path)
        assert worker.device == "cuda"
        async with gpu.exclusive():                                # a ComfyUI generation: stopped first
            assert not worker.running and helper_gpu.holding() == []
        await _speak(worker, tmp_path)
        assert worker.device == "cuda"
        speaking = asyncio.create_task(_speak(worker, tmp_path, "slow"))
        await asyncio.sleep(0.2)
        assert await helper_gpu.give_way(CHAT.name, "test") == []  # a sentence is never cut
        await speaking
        assert worker.running
        assert await helper_gpu.give_way(CHAT.name, "test") == ["qwen3tts saved-voice worker"]
        assert not worker.running and worker.device == ""

    asyncio.run(scenario())


def test_a_sentence_waiting_for_the_gpu_does_not_keep_the_worker_there_through_a_generation(tmp_path):
    """A speaks, a generation queues behind it, B waits for the worker's lock: the generation still stops the worker
    on the GPU (never waiting for that lock: B may wait for the generation, it once hung here), and B speaks
    afterwards, started again on the CPU while the generation holds the GPU or on the GPU after it."""
    async def scenario():
        gpu = await _engine(services(NEED_MB + 1000, loaded=[whole(CHAT)]))
        worker = _worker(tmp_path)
        await _speak(worker, tmp_path)
        seen: list[str] = []

        async def generation():
            await asyncio.sleep(0.15)
            async with gpu.exclusive():
                seen.append(worker.device)

        first = asyncio.create_task(_speak(worker, tmp_path, "slow"))
        await asyncio.sleep(0.05)
        second = asyncio.create_task(_speak(worker, tmp_path))
        await asyncio.wait_for(asyncio.gather(first, generation(), second), 10)
        assert len(seen) == 1 and seen[0] != "cuda"                 # out of the GPU during the generation
        assert worker.running                                       # started again for the waiting sentence
        await worker.shutdown()

    asyncio.run(scenario())


def test_on_the_gpu_it_stops_after_its_own_idle_time(tmp_path):
    async def scenario():
        gpu = await _engine(services(NEED_MB + 1000, loaded=[whole(CHAT)]))
        worker = _worker(tmp_path, gpu_idle_s=0.2)
        await _speak(worker, tmp_path)
        assert worker.device == "cuda"
        await asyncio.sleep(0.6)
        assert not worker.running and helper_gpu.holding() == []
        gpu.engine_services = services(7600)                       # on the CPU: its usual idle time
        await _speak(worker, tmp_path)
        await asyncio.sleep(0.6)
        assert worker.running and worker.device == "cpu"
        await worker.shutdown()

    asyncio.run(scenario())


def test_the_gpu_idle_time_comes_from_the_settings(monkeypatch):
    from engine.core.settings import get_settings

    monkeypatch.setattr(get_settings().speech, "voice_gpu_idle_s", 45)
    for engine in ("chatterbox", "whisperspeech", "qwen3tts"):
        assert cloned_voice._make(engine)._gpu_idle_s == 45
    assert cloned_voice._make("whisperspeech_medium").gpu_budget_mb == 5000


# --------------------------------------------------------------------------- the helpers' side

class FakeCuda:
    def __init__(self, total_mb: int = 8192):
        self.total, self.fraction, self.emptied = total_mb * 1024 * 1024, None, 0

    def get_device_properties(self, index):
        return SimpleNamespace(total_memory=self.total)

    def set_per_process_memory_fraction(self, fraction, index):
        self.fraction = fraction

    def is_available(self):
        return True

    def empty_cache(self):
        self.emptied += 1


def test_the_cap_is_the_budget_s_share_of_the_card_and_only_on_cuda(monkeypatch):
    torch = SimpleNamespace(cuda=FakeCuda())
    monkeypatch.delenv(voice_clone.GPU_BUDGET_ENV, raising=False)
    assert voice_clone.cap_gpu_memory("cuda", torch) is None and torch.cuda.fraction is None
    monkeypatch.setenv(voice_clone.GPU_BUDGET_ENV, "3500")
    assert voice_clone.cap_gpu_memory("cpu", torch) is None
    assert voice_clone.cap_gpu_memory("cuda", torch) == pytest.approx(3500 / 8192)
    assert torch.cuda.fraction == pytest.approx(3500 / 8192)
    monkeypatch.setenv(voice_clone.GPU_BUDGET_ENV, "nonsense")
    assert voice_clone.gpu_budget_mb() == 0


class OutOfMemoryError(RuntimeError):
    pass


@pytest.mark.parametrize("module", [voice_clone, qwen3tts_tts, whisperspeech_tts])
def test_a_load_out_of_the_budget_answers_out_of_memory(module, monkeypatch, capsys):
    def loader(*args):
        raise OutOfMemoryError("CUDA out of memory. Tried to allocate 2.00 GiB")

    if module is voice_clone:                                       # its serve imports torchaudio and chatterbox
        monkeypatch.setitem(sys.modules, "torchaudio", SimpleNamespace())
        monkeypatch.setitem(sys.modules, "chatterbox", SimpleNamespace())
        monkeypatch.setitem(sys.modules, "chatterbox.mtl_tts", SimpleNamespace(SUPPORTED_LANGUAGES={"it"}))
    monkeypatch.setattr(module, "RESULTS", sys.stdout, raising=False)
    monkeypatch.setattr(sys, "stdout", sys.stdout)                  # the helpers redirect it: restored after
    module.serve("cuda", loader=loader)
    answer = json.loads(capsys.readouterr().out.strip().splitlines()[-1].split("@@RESULT ", 1)[1])
    assert answer["ready"] is False and answer["out_of_memory"] is True
    assert voice_clone.failure(ValueError("bad")) == {"ok": False, "error": "ValueError: bad"}


def test_qwen3tts_serve_gives_the_cache_back_after_every_sentence(monkeypatch, capsys):
    cuda = FakeCuda()
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(cuda=cuda))
    monkeypatch.setattr(qwen3tts_tts, "RESULTS", sys.stdout)
    monkeypatch.setattr(sys, "stdout", sys.stdout)
    monkeypatch.setattr(qwen3tts_tts, "Prompts", lambda model: None)

    def handle(model, prompts, request):
        if request["text"] == "oom":
            raise OutOfMemoryError("CUDA out of memory")
        return {"ok": True, "mode": "xvector"}

    monkeypatch.setattr(qwen3tts_tts, "handle", handle)
    monkeypatch.setattr(sys, "stdin", iter(['{"text": "a"}\n', '{"text": "oom"}\n']))
    qwen3tts_tts.serve("cuda", loader=lambda device: object())
    answers = [json.loads(line.split("@@RESULT ", 1)[1]) for line in capsys.readouterr().out.splitlines()
               if "@@RESULT " in line]
    assert answers[0] == {"ready": True, "device": "cuda"} and answers[1]["ok"] is True
    assert answers[2]["ok"] is False and answers[2]["out_of_memory"] is True
    assert cuda.emptied == 2
