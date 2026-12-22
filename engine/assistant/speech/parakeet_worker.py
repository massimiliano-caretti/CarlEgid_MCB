"""
NVIDIA Parakeet-TDT-0.6B-v3 (CC-BY-4.0: "Parakeet-TDT-0.6B-v3 by NVIDIA, licensed under CC BY 4.0"), an optional
speech-to-text engine next to faster-whisper (speech.stt_parakeet: off | fast | accurate | both; off by default).
It runs in the carlegid_vllm environment (torch + transformers with the Parakeet classes) through
engine/sandbox/helpers/parakeet_stt.py: one worker kept loaded while it is used and stopped after the idle time; the
engine never imports torch for it. Nothing is installed or downloaded: the model folder must already be on this
computer (speech.parakeet_model, else model_dir(): <paths.models_dir>/parakeet-tdt-0.6b-v3).

  missing(python, folder)       "" when the engine can run here, else ENVIRONMENT | HELPER | MODELS
  speaks(language)              True when the language (a code such as "it", or "" = detected) is one of its 25
  ParakeetWorker.transcribe(samples) -> [{"start", "end", "text", "words": [[start, end, word]]}] (blocking: called
                                from SpeechToText in a thread); ParakeetError on any failure (SpeechToText then falls
                                back to faster-whisper)
  ParakeetWorker.device         the device the running worker uses ("" before it starts)

The chat model comes first on the GPU (found live 2026-12-22: started on the GPU with 2.5 GB free, the worker held
6.2 GB of 8, the chat model then loaded 23% on the GPU and wrote at 6.9 tokens/s instead of 76):
  - "auto" starts it on the GPU only when the free VRAM covers the chat model's planned footprint PLUS the worker's
    own (helper_gpu.room: its capped budget speech.parakeet_gpu_budget_mb + the CUDA context); else the CPU, which is
    as fast for a spoken request (1.22 s vs 1.26 s for 9 s of audio, parakeet_stt.py). Without a running engine (a
    script) the free VRAM alone decides, as before;
  - on the GPU its memory is capped at that budget and given back after every request (parakeet_stt.py); a request
    or a start out of the budget is read again on the CPU;
  - it takes part in the engine's GPU coordination (engine/llm/residency/helper_gpu.py): never started there while a
    generation or a fine-tuning run holds it, each transcription (its start included) a shared GPU use, stopped first
    when a generation, a chat model's load or a chat turn whose model is not whole in VRAM needs the VRAM (never in
    the middle of a transcription); on the GPU it also stops after speech.parakeet_gpu_idle_s unused.
"""

from __future__ import annotations

import json
import logging
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

import numpy as np

logger = logging.getLogger(__name__)

HELPER = Path(__file__).resolve().parents[2] / "sandbox" / "helpers" / "parakeet_stt.py"
PYTHON = Path.home() / "miniforge3" / "envs" / "carlegid_vllm" / "bin" / "python"
MODEL_FOLDER = "parakeet-tdt-0.6b-v3"                # in paths.models_dir (model_dir) unless speech.parakeet_model
LABEL = "parakeet-tdt-0.6b-v3"
MODEL_FILES = ("model.safetensors", "config.json")
TOKENIZER_FILES = ("tokenizer.json", "tokenizer_config.json")      # either is enough for AutoTokenizer
ATTRIBUTION = "Parakeet-TDT-0.6B-v3 by NVIDIA, licensed under CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/)"
# The 25 languages of the model card (it detects which one is spoken by itself: no language argument)
LANGUAGES = frozenset({"bg", "hr", "cs", "da", "nl", "en", "et", "fi", "fr", "de", "el", "hu", "it", "lv", "lt", "mt",
                       "pl", "pt", "ro", "sk", "sl", "es", "sv", "ru", "uk"})
ENVIRONMENT, HELPER_MISSING, MODELS = "environment", "helper", "models"
RESULT_PREFIX = "@@RESULT "
START_TIMEOUT_S = 180.0
MIN_REQUEST_TIMEOUT_S = 120.0
REQUEST_SECONDS_PER_AUDIO_SECOND = 2.0   # generous: the CPU reads it faster than real time
MIN_FREE_VRAM_MB = 2500                  # without an engine (a script): "auto" takes the GPU with this much free
GPU_BUDGET_MB = 1536                     # its CUDA memory cap (speech.parakeet_gpu_budget_mb): bf16 weights ~1.2 GB
CUDA_CONTEXT_MB = 500                    # what the CUDA runtime takes beyond the allocator's cap (context, kernels)
GPU_IDLE_S = 120.0                       # on the GPU it stops after this long unused (speech.parakeet_gpu_idle_s)
CHUNK_S = 300.0                          # longer audio is read in pieces (the helper cuts at a quiet moment)
SAMPLE_RATE = 16000


class ParakeetError(RuntimeError):
    """Parakeet cannot transcribe now (environment, model, worker failure)."""


def model_dir(models_dir: str | Path | None = None) -> Path:
    """The model folder when speech.parakeet_model is empty: <paths.models_dir>/MODEL_FOLDER (without models_dir the
    engine's settings say it; ~/models, the setting's default, when they cannot be read)."""
    if models_dir is None:
        try:
            from engine.core.settings import get_settings

            models_dir = get_settings().paths.models_dir
        except Exception:                               # no readable configuration (a script): the default folder
            models_dir = None
    return Path(models_dir or Path.home() / "models").expanduser() / MODEL_FOLDER


def missing(python: Path, folder: Path, helper: Path = HELPER) -> str:
    if not Path(python).exists():
        return ENVIRONMENT
    if not Path(helper).is_file():
        return HELPER_MISSING
    folder = Path(folder)
    if not all((folder / name).is_file() for name in MODEL_FILES) or \
            not any((folder / name).is_file() for name in TOKENIZER_FILES):
        return MODELS
    return ""


def speaks(language: str | None) -> bool:
    code = str(language or "").strip().lower().replace("_", "-").split("-")[0]
    return not code or code in LANGUAGES


def _free_vram_mb() -> int | None:
    """Free VRAM summed over the NVIDIA GPUs, None without one (blocking: run from a worker thread)."""
    import asyncio

    from engine.llm.residency.memory_planner import query_gpu_memory
    try:
        gpu = asyncio.run(query_gpu_memory())
    except RuntimeError as exc:                         # called from an event loop: no GPU look, CPU then
        logger.debug("Parakeet: no GPU memory look (%s)", exc)
        return None
    return gpu.free_mb if gpu.available else None


def choose_device(setting: str, free_vram: Callable[[], int | None] = _free_vram_mb,
                  min_free_mb: int = MIN_FREE_VRAM_MB) -> str:
    """cpu | cuda: "auto" takes the GPU only when it has room now (the helper falls back to the CPU without CUDA)."""
    wanted = str(setting or "auto").strip().lower()
    if wanted in ("cpu", "cuda"):
        return wanted
    free = free_vram()
    return "cuda" if free is not None and free >= min_free_mb else "cpu"


class ParakeetWorker:
    def __init__(self, python: Path = PYTHON, folder: Path | None = None, helper: Path = HELPER,
                 idle_s: float = 900.0, device: str = "auto", free_vram: Callable[[], int | None] = _free_vram_mb,
                 gpu_budget_mb: float = GPU_BUDGET_MB, gpu_idle_s: float = GPU_IDLE_S):
        self._python, self._helper = Path(python), Path(helper)
        self._folder = Path(folder) if folder is not None else model_dir()   # None: <paths.models_dir>/MODEL_FOLDER
        self._idle_s, self._device_setting, self._free_vram = idle_s, device, free_vram
        self._gpu_budget_mb = float(gpu_budget_mb) if gpu_budget_mb and gpu_budget_mb > 0 else GPU_BUDGET_MB
        self._gpu_idle_s = float(gpu_idle_s or 0)
        self._process: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._timer: threading.Timer | None = None
        self.device = ""
        self._state = threading.Lock()              # _process swaps and _in_use (yield_gpu takes no _lock)
        self._in_use = False                        # a request is running (inside its GPU use)
        self._lease = None                          # helper_gpu.HelperLease, made at the first request

    @property
    def folder(self) -> Path:
        return self._folder

    def missing(self) -> str:
        return missing(self._python, self._folder, self._helper)

    @property
    def running(self) -> bool:
        return bool(self._process and self._process.poll() is None)

    @property
    def gpu_need_mb(self) -> float:
        """The VRAM it takes on the GPU: its capped budget plus the CUDA context."""
        return self._gpu_budget_mb + CUDA_CONTEXT_MB

    def transcribe(self, samples: np.ndarray, chunk_s: float = CHUNK_S) -> list[dict[str, Any]]:
        reason = self.missing()
        if reason:
            raise ParakeetError(f"Parakeet is not usable here ({reason})")
        with self._lock:
            self._cancel_timer()
            try:
                result = self._ask(samples, chunk_s)
                if result.get("out_of_memory") and self.device == "cuda":
                    logger.warning("Parakeet: the request does not fit in its GPU budget (%.0f MB): read on the CPU",
                                   self._gpu_budget_mb)
                    self._stop()
                    result = self._ask(samples, chunk_s, "cpu")
                if not result.get("ok"):
                    raise ParakeetError(result.get("error") or "transcription failed")
                segments = result.get("segments")
                if not isinstance(segments, list):
                    raise ParakeetError("the Parakeet worker gave no segments")
                return segments
            except (OSError, ValueError) as exc:
                self._stop()
                raise ParakeetError(f"Parakeet worker not responding: {exc!r}") from exc
            finally:
                self._schedule_stop()

    def _ask(self, samples: np.ndarray, chunk_s: float, device: str | None = None) -> dict:
        """One request to the worker (started on `device`, else the chosen one, when it is not running)."""
        with self._request(device) as device, tempfile.TemporaryDirectory(prefix="carlegid_parakeet_") as folder:
            self._ensure_started(device)
            audio = Path(folder) / "audio.f32"
            np.asarray(samples, dtype=np.float32).tofile(audio)
            self._process.stdin.write(json.dumps({"audio": str(audio), "chunk_s": float(chunk_s)}) + "\n")
            self._process.stdin.flush()
            seconds = samples.size / SAMPLE_RATE
            return self._read_result(max(MIN_REQUEST_TIMEOUT_S, seconds * REQUEST_SECONDS_PER_AUDIO_SECOND))

    def warm(self) -> bool:
        """Starts the worker ahead of a dictation (the microphone was pressed); True when it is ready."""
        with self._lock:
            self._cancel_timer()
            try:
                with self._request() as device:
                    self._ensure_started(device)
                return True
            except (ParakeetError, OSError, ValueError) as exc:
                logger.debug("Parakeet not started ahead: %s", exc)
                self._stop()
                return False
            finally:
                self._schedule_stop()

    @contextmanager
    def _request(self, device: str | None = None) -> Iterator[str]:
        """One request, its start included (the lock held): its share of the GPU (helper_gpu) and the mark that keeps
        a release for the GPU away from it. Yields the device a start uses (`device` when given)."""
        from engine.llm.residency import helper_gpu

        if self._lease is None:
            self._lease = helper_gpu.HelperLease("Parakeet speech worker", self.yield_gpu)
        device = self.device if self.running else (device or self._start_device(helper_gpu.refused, helper_gpu.room))
        with self._lease.use(device):
            with self._state:
                self._in_use = True
            try:
                yield device
            finally:
                with self._state:
                    self._in_use = False

    def _start_device(self, refused, room) -> str:
        """The setting's device (auto: the GPU only with room beside the chat model's plan), the CPU while the GPU is
        taken. room(MB): "" = room, else why not, None = no running engine (the free VRAM alone decides)."""
        setting = str(self._device_setting or "auto").strip().lower()
        why = refused(setting)
        if why:
            logger.info("Parakeet starts on the CPU: %s", why)
            return "cpu"
        if setting in ("cpu", "cuda"):
            return setting
        why = room(self.gpu_need_mb)
        if why is None:
            return choose_device(setting, self._free_vram)
        if why:
            logger.info("Parakeet starts on the CPU (the GPU is the chat model's): %s", why)
            return "cpu"
        return "cuda"

    def _ensure_started(self, device: str) -> None:
        if self.running:
            return
        logger.info("Starting the Parakeet speech worker (%s, %s)", self._folder.name, device)
        from engine.core.temporary_scope import outside
        with outside():                                 # it serves every chat: never a temporary chat's folders
            self._process = subprocess.Popen(
                [str(self._python), str(self._helper), "--serve", str(self._folder), device,
                 str(int(self._gpu_budget_mb))],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                encoding="utf-8", bufsize=1)
        started = time.monotonic()
        ready = self._read_result(START_TIMEOUT_S)
        if not ready.get("ready"):
            self._stop()
            if ready.get("out_of_memory") and device == "cuda":
                logger.warning("Parakeet does not load within its GPU budget (%.0f MB): it starts on the CPU",
                               self._gpu_budget_mb)
                return self._ensure_started("cpu")
            raise ParakeetError(ready.get("error") or "the Parakeet worker did not start")
        self.device = str(ready.get("device") or device)
        if self._lease is not None:
            self._lease.holding(self.device == "cuda")      # a generation stops it first
        logger.info("Parakeet speech worker ready on %s in %.1f s", self.device, time.monotonic() - started)

    def _read_result(self, timeout: float) -> dict:
        found: dict = {}
        process = self._process

        def read() -> None:
            for line in process.stdout:
                if line.startswith(RESULT_PREFIX):
                    found.update(json.loads(line[len(RESULT_PREFIX):]))
                    return

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        reader.join(timeout)
        if reader.is_alive() or not found:
            self._stop()
            raise ParakeetError("the Parakeet worker did not answer in time" if reader.is_alive()
                                else "the Parakeet worker has exited")
        return found

    def _idle_limit(self) -> float:
        """Seconds unused before it stops (0 = kept): on the GPU at most speech.parakeet_gpu_idle_s."""
        if self.device == "cuda" and self._gpu_idle_s > 0:
            return min(self._idle_s, self._gpu_idle_s) if self._idle_s > 0 else self._gpu_idle_s
        return self._idle_s

    def _schedule_stop(self) -> None:
        idle = self._idle_limit()
        if idle > 0 and self.running:
            self._timer = threading.Timer(idle, self.stop)
            self._timer.daemon = True
            self._timer.start()

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def release(self) -> int:
        """Stops the worker unless it is transcribing (Settings > release); 1 when it was running."""
        if not self._lock.acquire(blocking=False):
            return 0
        try:
            was = int(self.running)
            self._cancel_timer()
            self._stop()
            return was
        finally:
            self._lock.release()

    def stop(self) -> None:
        with self._lock:
            self._stop()

    def kill(self) -> int:
        """Ends the worker now, a transcription in progress included (the engine is stopping): no lock is taken (the
        transcribing thread holds it); that thread reads the end of the stream and raises ParakeetError. 1 when it
        was running."""
        process = self._process
        if process is None or process.poll() is not None:
            return 0
        process.kill()
        return 1

    def yield_gpu(self) -> int:
        """The GPU is wanted (a generation, a chat turn's model: helper_gpu): the worker stops unless a request is
        running. No _lock: a thread may hold it while it waits for the GPU. 1 when it stopped."""
        with self._state:
            if self._in_use or not self.running:
                return 0
            process, self._process = self._process, None
            self.device = ""
        self._end(process)
        return 1

    def _stop(self) -> None:
        with self._state:
            process, self._process = self._process, None
            self.device = ""
        self._end(process)

    def _end(self, process: subprocess.Popen | None) -> None:
        if self._lease is not None:
            self._lease.holding(False)
        if process and process.poll() is None:
            try:
                process.stdin.close()
                process.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                process.kill()
            logger.info("Parakeet speech worker stopped")


__all__ = ["ATTRIBUTION", "LABEL", "LANGUAGES", "MODEL_FOLDER", "PYTHON", "ParakeetError", "ParakeetWorker",
           "choose_device", "missing", "model_dir", "speaks"]
