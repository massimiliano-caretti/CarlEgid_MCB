"""
Parakeet on the GPU never takes the chat model's VRAM (found live 2026-12-22: started with 2.5 GB free, it held 6.2 GB
of 8 and qwen3.5:4b loaded 23% on the GPU, 6.9 tokens/s instead of 76):

  helper (engine/sandbox/helpers/parakeet_stt.py, a fake torch)
    - on cuda the allocator is capped at the budget before the model loads, and given back after every request;
    - a model that does not load within the budget answers out_of_memory (the worker starts it on the CPU);
    - on cuda the audio is read in pieces of at most CUDA_CHUNK_S; a piece out of the budget is halved down to
      MIN_CUDA_CHUNK_S, then the request answers out_of_memory;
  worker (engine/assistant/speech/parakeet_worker.py, fake helper processes)
    - "auto" asks helper_gpu.room for its budget + the CUDA context: a reason = the CPU, "" = the GPU, None (no
      engine) = the free VRAM alone; "cpu" / "cuda" are kept;
    - the budget reaches the helper; a start or a request out of it is read again on the CPU;
    - on the GPU it stops after speech.parakeet_gpu_idle_s unused, on the CPU after the usual idle time.

No GPU, no model, no torch.
"""

from __future__ import annotations

import importlib.util
import io
import json
import sys
import textwrap
import time
from pathlib import Path
from types import ModuleType, SimpleNamespace

import numpy as np
import pytest

from engine.assistant.speech import parakeet_worker
from engine.assistant.speech.parakeet_worker import ParakeetWorker
from engine.llm.residency import gpu_coordinator, helper_gpu
from tests.unit.assistant.speech.test_parakeet_stt import model_folder

ROOT = Path(__file__).resolve().parents[4]
HELPER_FILE = ROOT / "engine" / "sandbox" / "helpers" / "parakeet_stt.py"
RATE = 16000
MB = 1024 * 1024


def helper_module():
    spec = importlib.util.spec_from_file_location("parakeet_stt_budget_helper", HELPER_FILE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeOutOfMemory(RuntimeError):
    pass


class FakeCuda:
    OutOfMemoryError = FakeOutOfMemory

    def __init__(self, total_mb: int = 8192):
        self.total, self.fraction, self.emptied, self.events = total_mb * MB, None, 0, []

    def is_available(self):
        return True

    def get_device_properties(self, index):
        return SimpleNamespace(total_memory=self.total)

    def set_per_process_memory_fraction(self, fraction, device=0):
        self.fraction = fraction
        self.events.append("cap")

    def empty_cache(self):
        self.emptied += 1


def fake_torch(total_mb: int = 8192):
    return SimpleNamespace(cuda=FakeCuda(total_mb), bfloat16="bf16", float32="f32", set_num_threads=lambda n: None,
                           get_num_threads=lambda: 16)


# -- the helper ------------------------------------------------------------------------------------------------------

def test_the_cap_is_the_budget_s_share_of_the_card():
    helper, torch = helper_module(), fake_torch(8192)
    assert helper.cap_gpu_memory(torch, 1536) == pytest.approx(1536 / 8192)
    assert torch.cuda.fraction == pytest.approx(0.1875)
    assert helper.out_of_memory(torch, FakeOutOfMemory("x"))
    assert helper.out_of_memory(torch, RuntimeError("CUDA out of memory. Tried to allocate 2.00 GiB"))
    assert not helper.out_of_memory(torch, ValueError("bad audio"))


def install_fake_libraries(monkeypatch, torch, load_error: Exception | None = None):
    loaded = []

    class Model:
        @classmethod
        def from_pretrained(cls, folder, dtype=None):
            torch.cuda.events.append(f"load {dtype}")
            return cls()

        def to(self, device):
            if load_error is not None and device == "cuda":
                raise load_error
            loaded.append(device)
            return self

        def eval(self):
            raise RuntimeError("stop here: the rest of the start needs the real model")

    transformers = ModuleType("transformers")
    transformers.AutoTokenizer = SimpleNamespace(from_pretrained=lambda folder: object())
    transformers.ParakeetForTDT = Model
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "transformers", transformers)
    return loaded


def test_on_cuda_the_cap_comes_before_the_model_and_a_load_out_of_it_is_out_of_memory(monkeypatch):
    helper, torch = helper_module(), fake_torch()
    install_fake_libraries(monkeypatch, torch)
    with pytest.raises(RuntimeError, match="stop here"):
        helper.Recognizer("/models/parakeet", "cuda", 1536)
    assert torch.cuda.events[:2] == ["cap", "load bf16"]                   # capped before a byte is loaded
    torch = fake_torch()
    install_fake_libraries(monkeypatch, torch, load_error=FakeOutOfMemory("CUDA out of memory"))
    with pytest.raises(helper.OutOfMemory, match="1536 MB"):
        helper.Recognizer("/models/parakeet", "cuda", 1536)
    torch = fake_torch()
    install_fake_libraries(monkeypatch, torch)
    with pytest.raises(RuntimeError, match="stop here"):
        helper.Recognizer("/models/parakeet", "cpu", 1536)
    assert "cap" not in torch.cuda.events                                  # the CPU: no CUDA at all


def recognizer_on(helper, device: str, fits_s: float | None = None):
    """A Recognizer without a model: _piece records the length it was given and fails above fits_s seconds."""
    recognizer = object.__new__(helper.Recognizer)
    recognizer.torch, recognizer.device = fake_torch(), device
    recognizer.pieces = []

    def piece(samples, offset_s):
        seconds = samples.size / RATE
        if fits_s is not None and seconds > fits_s:
            raise FakeOutOfMemory("CUDA out of memory")
        recognizer.pieces.append(round(seconds, 1))
        return [[round(offset_s, 3), round(offset_s + seconds, 3), f"w{len(recognizer.pieces)}."]]

    recognizer._piece = piece
    return recognizer


def test_on_cuda_long_audio_is_read_in_short_pieces():
    helper = helper_module()
    samples = np.ones(RATE * 100, dtype=np.float32)
    on_gpu = recognizer_on(helper, "cuda")
    on_gpu.transcribe(samples, helper.CHUNK_S)
    assert max(on_gpu.pieces) <= helper.CUDA_CHUNK_S and sum(on_gpu.pieces) == pytest.approx(100, abs=0.5)
    on_cpu = recognizer_on(helper, "cpu")
    on_cpu.transcribe(samples, helper.CHUNK_S)
    assert on_cpu.pieces == [100.0]                                        # the CPU keeps 5-minute pieces


def test_a_piece_out_of_the_budget_is_halved_then_out_of_memory():
    helper = helper_module()
    samples = np.ones(RATE * 30, dtype=np.float32)
    recognizer = recognizer_on(helper, "cuda", fits_s=16)
    segments = recognizer.transcribe(samples, helper.CHUNK_S)
    assert recognizer.pieces and max(recognizer.pieces) <= 16 and sum(recognizer.pieces) == pytest.approx(30, abs=0.5)
    assert recognizer.torch.cuda.emptied >= 1                              # the failed piece's blocks given back
    starts = [word[0] for segment in segments for word in segment["words"]]
    assert starts == sorted(starts) and starts[0] == 0.0 and starts[-1] > 10   # the halves keep their offsets
    tiny = recognizer_on(helper, "cuda", fits_s=1)
    with pytest.raises(helper.OutOfMemory):
        tiny.transcribe(samples, helper.CHUNK_S)
    cpu = recognizer_on(helper, "cpu", fits_s=1)
    with pytest.raises(FakeOutOfMemory):                                   # the CPU never halves: a real error
        cpu.transcribe(samples, helper.CHUNK_S)


class FakeRecognizer:
    made: list = []

    def __init__(self, folder, device, budget_mb):
        if folder.endswith("too_big"):
            raise self.helper.OutOfMemory("the model does not load within 100 MB of GPU memory")
        self.device, self.budget, self.released = device, budget_mb, 0
        FakeRecognizer.made.append(self)

    def transcribe(self, samples, chunk_s):
        if chunk_s == 15:
            raise self.helper.OutOfMemory("30 s of audio do not fit in the GPU budget")
        return [{"start": 0.0, "end": 1.0, "text": "ciao", "words": []}]

    def release(self):
        self.released += 1


def serve_lines(helper, monkeypatch, capsys, folder: str, requests: list[dict]) -> list[dict]:
    FakeRecognizer.helper, FakeRecognizer.made = helper, []
    for name in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "PYTORCH_CUDA_ALLOC_CONF"):   # serve() sets them
        monkeypatch.setenv(name, "1")
    monkeypatch.setattr(sys, "stdin", io.StringIO("".join(json.dumps(r) + "\n" for r in requests)))
    helper.serve(folder, "cuda", 1536, recognizer_class=FakeRecognizer)
    out = capsys.readouterr().out.splitlines()
    return [json.loads(line[len(helper.RESULT_PREFIX):]) for line in out if line.startswith(helper.RESULT_PREFIX)]


def test_serve_gives_the_cache_back_after_every_request_and_says_out_of_memory(monkeypatch, capsys, tmp_path):
    helper = helper_module()
    audio = tmp_path / "a.f32"
    np.ones(RATE, dtype=np.float32).tofile(audio)
    answers = serve_lines(helper, monkeypatch, capsys, "/models/parakeet",
                          [{"audio": str(audio)}, {"audio": str(audio), "chunk_s": 15}])
    assert answers[0] == {"ready": True, "device": "cuda"} and answers[1]["ok"]
    assert answers[2]["ok"] is False and answers[2]["out_of_memory"] is True
    assert FakeRecognizer.made[0].budget == 1536 and FakeRecognizer.made[0].released == 2
    answers = serve_lines(helper, monkeypatch, capsys, "/models/too_big", [])
    assert answers == [{"ready": False, "error": answers[0]["error"], "out_of_memory": True}]
    assert helper.budget_argument(["x", "--serve", "f", "cuda", "2048"]) == 2048
    assert helper.budget_argument(["x", "--serve", "f", "cuda"]) == helper.budget_argument(
        ["x", "--serve", "f", "cuda", "nonsense"]) == helper.GPU_BUDGET_MB


# -- the worker ------------------------------------------------------------------------------------------------------

FAKE_HELPER = textwrap.dedent('''
    import json, sys

    def answer(data):
        sys.stdout.write("@@RESULT " + json.dumps(data) + "\\n")
        sys.stdout.flush()

    folder, device, budget = sys.argv[2], sys.argv[3], sys.argv[4]
    if folder.endswith("too_big") and device == "cuda":
        answer({"ready": False, "error": "OutOfMemory: no", "out_of_memory": True})
        sys.exit(0)
    answer({"ready": True, "device": device})
    for line in sys.stdin:
        request = json.loads(line)
        if request.get("chunk_s") == 15 and device == "cuda":
            answer({"ok": False, "error": "OutOfMemory: 30 s", "out_of_memory": True})
            continue
        answer({"ok": True, "seconds": 0.01, "segments": [
            {"start": 0.0, "end": 1.0, "text": device + " " + budget, "words": []}]})
''')


@pytest.fixture(autouse=True)
def _no_engine(monkeypatch):
    monkeypatch.setattr(gpu_coordinator, "_ENGINE", None)
    yield
    helper_gpu._HOLDING.clear()


def worker(tmp_path, device="auto", name="parakeet", **options) -> ParakeetWorker:
    helper = tmp_path / "fake_parakeet_budget.py"
    helper.write_text(FAKE_HELPER, encoding="utf-8")
    options.setdefault("free_vram", lambda: 99999)
    return ParakeetWorker(Path(sys.executable), model_folder(tmp_path, name), helper=helper, device=device, **options)


def started_on(parakeet: ParakeetWorker) -> str:
    try:
        assert parakeet.warm()
        return parakeet.device
    finally:
        parakeet.stop()


def test_auto_asks_the_room_beside_the_chat_model(tmp_path, monkeypatch):
    asked = []

    def room(need_mb):
        asked.append(need_mb)
        return answer

    monkeypatch.setattr(helper_gpu, "room", room)
    answer = "6000 MB free < 2036 MB for it + 5200 MB planned for qwen3.5:4b + 912 MB of reserve"
    assert started_on(worker(tmp_path, gpu_budget_mb=1536)) == "cpu"       # 99999 MB "free": the chat's all the same
    assert asked == [1536 + parakeet_worker.CUDA_CONTEXT_MB]
    answer = ""
    assert started_on(worker(tmp_path)) == "cuda"
    answer = None                                                          # no running engine: the free VRAM alone
    assert started_on(worker(tmp_path, free_vram=lambda: 8000)) == "cuda"
    assert started_on(worker(tmp_path, free_vram=lambda: 1000)) == "cpu"
    answer, asked[:] = "tight", []
    assert started_on(worker(tmp_path, device="cuda")) == "cuda" and asked == []   # the owner's explicit choice
    assert started_on(worker(tmp_path, device="cpu")) == "cpu" and asked == []


def test_the_budget_reaches_the_helper_and_out_of_memory_goes_to_the_cpu(tmp_path):
    parakeet = worker(tmp_path, device="cuda", gpu_budget_mb=2048, idle_s=0)
    try:
        assert parakeet.transcribe(np.zeros(RATE, dtype=np.float32))[0]["text"] == "cuda 2048"
        found = parakeet.transcribe(np.zeros(RATE, dtype=np.float32), chunk_s=15)   # out of the budget on cuda
        assert found[0]["text"] == "cpu 2048" and parakeet.device == "cpu"         # read again on the CPU
    finally:
        parakeet.stop()
    too_big = worker(tmp_path, device="cuda", name="too_big", idle_s=0)
    try:
        assert too_big.transcribe(np.zeros(RATE, dtype=np.float32))[0]["text"].startswith("cpu")
        assert too_big.device == "cpu" and too_big.running
    finally:
        too_big.stop()


def test_on_the_gpu_it_stops_after_its_own_idle_time(tmp_path):
    on_gpu = worker(tmp_path, device="cuda", idle_s=900, gpu_idle_s=0.2)
    on_cpu = worker(tmp_path, device="cpu", idle_s=900, gpu_idle_s=0.2)
    try:
        assert on_gpu.warm() and on_cpu.warm()
        deadline = time.monotonic() + 5
        while on_gpu.running and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not on_gpu.running                                          # its VRAM back to the chat model
        assert on_cpu.running                                              # the CPU keeps the usual idle time
        assert worker(tmp_path, device="cuda", idle_s=0, gpu_idle_s=120)._idle_limit() == 0   # not started yet
        kept = worker(tmp_path, device="cuda", idle_s=0, gpu_idle_s=120)
        kept.device = "cuda"
        assert kept._idle_limit() == 120                                   # "kept loaded" is not kept on the GPU
    finally:
        on_gpu.stop()
        on_cpu.stop()


def test_the_worker_takes_its_budget_and_gpu_idle_from_the_settings(tmp_path):
    from engine.assistant.speech.speech_to_text import SpeechToText
    from engine.core.settings import SpeechSettings

    folder = model_folder(tmp_path)
    built = SpeechToText(SpeechSettings(stt_parakeet="both", parakeet_python=sys.executable, parakeet_model=str(folder),
                                        parakeet_gpu_budget_mb=1024, parakeet_gpu_idle_s=30)).parakeet_worker()
    assert built.gpu_need_mb == 1024 + parakeet_worker.CUDA_CONTEXT_MB and built._gpu_idle_s == 30
    default = SpeechToText(SpeechSettings(), models_dir=tmp_path / "models").parakeet_worker()
    assert default._gpu_budget_mb == parakeet_worker.GPU_BUDGET_MB == SpeechSettings().parakeet_gpu_budget_mb
    assert default._gpu_idle_s == parakeet_worker.GPU_IDLE_S == SpeechSettings().parakeet_gpu_idle_s
