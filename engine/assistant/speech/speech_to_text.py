"""
Speech recognition (microphone -> text) with faster-whisper.

The model is loaded at the first request from the LOCAL files only and then reused (D80): when the fast model is
not on this computer yet, it is downloaded ONCE after the user's OK (engine/assistant/speech/model_download.py: the online
consent dialog in a chat, the microphone button's confirmation, a refusal with the install hint where nobody can
answer), then it works offline. It accepts the audio recorded by the browser (webm/ogg/wav).
The audio is decoded here into 16 kHz mono samples (ffmpeg, or PyAV without ffmpeg) and the
samples are passed to faster-whisper: its own decoder breaks with some PyAV versions
(PyAV 15+ no longer accepts the metadata_errors argument used by faster-whisper 1.2).

Two qualities: "fast" (speech.stt_model_fast, default stt_model) serves the voice input and the quick file
transcriptions; "accurate" (speech.stt_model_accurate, e.g. large-v3) is loaded on demand from the LOCAL files only
(never downloaded: model_available() says whether it is on disk) and freed after speech.stt_accurate_idle_s without
use, so at most one large model stays in memory. Every run on at least MIN_MEASURED_SECONDS of audio records its
real-time factor (seconds of work per second of audio) in data/stt_speed.json (SpeedLog): the transcription tools
estimate the duration of the next job from it (engine/assistant/speech/transcription_quality.py).

Optional second engine: NVIDIA Parakeet-TDT-0.6B-v3 (speech.stt_parakeet: off | fast | accurate | both, off by
default; engine/assistant/speech/parakeet_worker.py, a worker in the carlegid_vllm environment). For the qualities it
is chosen for, it transcribes when it is usable here (environment, helper and model folder present) and the language
asked is one of its 25 (it detects the spoken one by itself); model_name() then names it. Any failure falls back to
faster-whisper for that request (a warning the first time, debug lines after); after GIVE_UP_AFTER failures in a row it
is left aside until the engine restarts.

speech.stt_device cpu (the default) | auto | cuda: off the CPU faster-whisper follows the rule of the GPU helpers (the
chat model first: engine/assistant/speech/whisper_gpu.py).
"""

from __future__ import annotations

import contextlib
import io
import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from engine.core.platform import processes
from engine.core.platform import os_support
from engine.core.settings import SpeechSettings

if TYPE_CHECKING:
    from engine.assistant.speech import parakeet_worker, whisper_gpu

logger = logging.getLogger(__name__)


def _parakeet():
    """engine/assistant/speech/parakeet_worker.py, imported at its first use: with speech.stt_parakeet off (the
    default) the engine never loads it (a switched-off feature costs nothing at start-up)."""
    from engine.assistant.speech import parakeet_worker as module

    return module


class SpeechModelMissing(RuntimeError):
    """The fast speech model is not on this computer: it is downloaded only after the user's OK (D80)."""

    def __init__(self, model: str):
        self.model = model
        super().__init__(f"the speech recognition model {model} is not on this computer yet: CarlEgid downloads it "
                         "once, only after the user's OK (asked in a chat or by the microphone button)")


SAMPLE_RATE = 16000

FAST = "fast"
ACCURATE = "accurate"
QUALITIES = (FAST, ACCURATE)
WHISPER, PARAKEET = "whisper", "parakeet"
PARAKEET_BOTH = "both"
GIVE_UP_AFTER = 3                    # Parakeet failures in a row before faster-whisper takes over for good

MIN_MEASURED_SECONDS = 20.0          # shorter clips are dominated by fixed costs: not recorded
SPEED_SMOOTHING = 0.3                # weight of a new measurement in the stored factor
SMALL_MODEL_WORDS = ("tiny", "base", "small")

# Real-time factors used before this machine has measured a model (CPU int8, conservative): seconds of work per
# second of audio. A GPU is much faster, so these overestimate there until the first measurement replaces them.
DEFAULT_REAL_TIME_FACTORS = (("parakeet", 0.3), ("tiny", 0.08), ("base", 0.12), ("small", 0.25), ("distil", 0.6), ("medium", 0.6),
                             ("turbo", 0.6), ("large", 1.2))
FALLBACK_REAL_TIME_FACTOR = 1.2


def decode_audio(audio_bytes: bytes) -> np.ndarray:
    """Audio file bytes -> float32 mono samples at 16 kHz."""
    if os_support.find_program("ffmpeg"):
        result = processes.run(
            [os_support.program("ffmpeg"), "-nostdin", "-loglevel", "error", "-i", "pipe:0", "-f", "f32le", "-ac", "1",
             "-ar", str(SAMPLE_RATE), "pipe:1"],
            input=audio_bytes, capture_output=True, timeout=120, check=False)
        if result.returncode == 0:
            return np.frombuffer(result.stdout, dtype=np.float32).copy()
        logger.warning("ffmpeg could not decode the audio, trying PyAV: %s", result.stderr.decode(errors="replace")[-300:])
    return _decode_with_pyav(audio_bytes)


def _decode_with_pyav(audio_bytes: bytes) -> np.ndarray:
    import av                                           # installed with faster-whisper
    chunks = []
    with av.open(io.BytesIO(audio_bytes), mode="r") as container:
        resampler = av.AudioResampler(format="flt", layout="mono", rate=SAMPLE_RATE)
        for frame in container.decode(audio=0):
            for resampled in resampler.resample(frame) or []:
                chunks.append(resampled.to_ndarray().reshape(-1))
        for resampled in resampler.resample(None) or []:
            chunks.append(resampled.to_ndarray().reshape(-1))
    return np.concatenate(chunks).astype(np.float32) if chunks else np.zeros(0, dtype=np.float32)


def default_real_time_factor(model: str) -> float:
    name = model.lower()
    return next((factor for word, factor in DEFAULT_REAL_TIME_FACTORS if word in name), FALLBACK_REAL_TIME_FACTOR)


@dataclass
class TimedWord:
    start: float
    end: float
    word: str


@dataclass
class TimedSegment:
    """A Parakeet segment in the shape of a faster-whisper one (start, end, text, words)."""
    start: float
    end: float
    text: str
    words: list[TimedWord] = field(default_factory=list)


def parakeet_segments(found: list) -> list[TimedSegment]:
    segments = []
    for item in found:
        words = [TimedWord(float(w[0]), float(w[1]), " " + str(w[2]).strip()) for w in item.get("words") or []
                 if len(w) == 3 and str(w[2]).strip()]
        segments.append(TimedSegment(float(item.get("start") or 0.0), float(item.get("end") or 0.0),
                                     " " + str(item.get("text") or "").strip(), words))
    return segments


def is_large_model(model: str) -> bool:
    return not any(word in model.lower() for word in SMALL_MODEL_WORDS)


def local_model_path(model: str) -> str | None:
    """Folder of a faster-whisper model already on this computer (a folder path or the Hugging Face cache), else None."""
    folder = Path(model).expanduser()
    if folder.is_dir():
        return str(folder) if (folder / "model.bin").is_file() else None
    try:
        from faster_whisper.utils import _MODELS
        from huggingface_hub import try_to_load_from_cache
    except ImportError:
        return None
    repo = _MODELS.get(model) or (model if "/" in model else None)
    if not repo:
        return None
    try:
        cached = try_to_load_from_cache(repo, "model.bin")       # a path only once the whole file is in the cache
    except Exception as exc:
        logger.debug("Speech model %s not looked up: %s", model, exc)
        return None
    return os.path.dirname(cached) if isinstance(cached, str) else None


class SpeedLog:
    """Measured real-time factors per model / device / compute type (a small JSON file in data/)."""

    def __init__(self, path: Path | None):
        self._path = path
        self._lock = threading.Lock()

    def _read(self) -> dict:
        if self._path is None or not self._path.is_file():
            return {}
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def factor(self, key: str) -> float | None:
        entry = self._read().get(key)
        try:
            return float(entry["factor"]) if entry else None
        except (KeyError, TypeError, ValueError):
            return None

    def record(self, key: str, audio_seconds: float, work_seconds: float) -> None:
        if self._path is None or audio_seconds < MIN_MEASURED_SECONDS or work_seconds <= 0:
            return
        measured = work_seconds / audio_seconds
        with self._lock:
            data = self._read()
            entry = data.get(key) if isinstance(data.get(key), dict) else {}
            previous = entry.get("factor")
            factor = measured if previous is None else (1 - SPEED_SMOOTHING) * float(previous) + SPEED_SMOOTHING * measured
            data[key] = {"factor": round(factor, 4), "runs": int(entry.get("runs", 0)) + 1, "last": round(measured, 4)}
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                temporary = self._path.with_name(self._path.name + ".tmp")
                temporary.write_text(json.dumps(data, indent=1), encoding="utf-8")
                temporary.replace(self._path)                     # CarlEgid's own file in data/
            except OSError as exc:
                logger.info("Speech speed not recorded: %s", exc)


class SpeechToText:
    def __init__(self, settings: SpeechSettings, speed_file: Path | None = None, models_dir: Path | None = None):
        self._settings = settings
        self._models_dir = models_dir        # paths.models_dir, for Parakeet (None = the engine's settings)
        self._model = None                   # the fast model (voice input, quick transcriptions)
        self._accurate = None                # the accurate model, loaded on demand and freed when idle
        self._lock = threading.Lock()
        self._accurate_users = 0
        self._idle_timer: threading.Timer | None = None
        # P2-6: the fast model is freed after speech.stt_fast_idle_s unused (it held its RAM, or VRAM on cuda, for
        # good); the interface asks for it again when the microphone is pressed (preload), before the audio arrives
        self._fast_users = 0
        self._fast_used = 0.0
        self._fast_timer: threading.Timer | None = None
        self.speed = SpeedLog(speed_file)
        self._parakeet: parakeet_worker.ParakeetWorker | None = None
        self._parakeet_failures = 0
        self._parakeet_warned: set[str] = set()      # what was already logged as a warning (once each)
        self._stopping = False                       # the engine's stop ended the worker: no faster-whisper run after
        self._gpu: whisper_gpu.WhisperGpu | None = None   # faster-whisper off the CPU (speech.stt_device auto | cuda)

    # -- models ---------------------------------------------------------------------------------------------------

    def _whisper_name(self, quality: str = FAST) -> str:
        if quality == ACCURATE:
            return str(getattr(self._settings, "stt_model_accurate", "") or "").strip()
        return str(getattr(self._settings, "stt_model_fast", "") or "").strip() or self._settings.stt_model

    def _whisper_gpu(self) -> whisper_gpu.WhisperGpu | None:
        """The GPU side of faster-whisper (whisper_gpu.py); None with speech.stt_device cpu (nothing imported)."""
        if str(self._settings.stt_device or "cpu").strip().lower() == "cpu":
            return None
        if self._gpu is None:
            from engine.assistant.speech.whisper_gpu import GPU_IDLE_S, WhisperGpu

            self._gpu = WhisperGpu(self._drop_gpu_models,
                                   float(getattr(self._settings, "stt_gpu_idle_s", GPU_IDLE_S) or 0))
        return self._gpu

    def _whisper_device(self, name: str, quality: str) -> str:
        """The device of a faster-whisper model about to load (auto: the GPU only with room beside the chat model)."""
        device = self._settings.stt_device
        if self._whisper_gpu() is not None:
            from engine.assistant.speech.whisper_gpu import device_for
            device = device_for(device, name, local_model_path(name))
        logger.info("Loading faster-whisper '%s' (%s, %s, local files only)", name, quality, device)
        return device

    def _drop_gpu_models(self) -> None:
        """The GPU is wanted (whisper_gpu.WhisperGpu.resident): the models on it are forgotten, loaded again later."""
        with self._lock:
            for quality in self._gpu.forget_gpu():
                if quality == FAST:
                    self._model = None
                else:
                    self._accurate = None

    def model_name(self, quality: str = FAST) -> str:
        """The model a transcription of this quality runs on: Parakeet's name when it is chosen and usable."""
        return _parakeet().LABEL if self.engine(quality) == PARAKEET else self._whisper_name(quality)

    # -- Parakeet (optional engine) -------------------------------------------------------------------------------

    def parakeet_wanted(self, quality: str = FAST) -> bool:
        choice = str(getattr(self._settings, "stt_parakeet", "off") or "off").strip().lower()
        return choice == PARAKEET_BOTH or choice == quality

    def parakeet_worker(self) -> parakeet_worker.ParakeetWorker:
        if self._parakeet is None:
            from engine.core.settings import resolve_executable

            python = str(getattr(self._settings, "parakeet_python", "") or "").strip()
            folder = str(getattr(self._settings, "parakeet_model", "") or "").strip()
            module = _parakeet()
            self._parakeet = module.ParakeetWorker(
                resolve_executable(python) if python else module.PYTHON,
                Path(folder).expanduser() if folder else module.model_dir(self._models_dir),
                idle_s=self._fast_idle_s(), device=str(getattr(self._settings, "parakeet_device", "auto") or "auto"),
                gpu_budget_mb=float(getattr(self._settings, "parakeet_gpu_budget_mb", 0) or module.GPU_BUDGET_MB),
                gpu_idle_s=float(getattr(self._settings, "parakeet_gpu_idle_s", module.GPU_IDLE_S) or 0))
        return self._parakeet

    def engine(self, quality: str = FAST) -> str:
        """whisper | parakeet: Parakeet when it is chosen for this quality, usable here and not given up on."""
        if not self.parakeet_wanted(quality) or self._parakeet_failures >= GIVE_UP_AFTER:
            return WHISPER
        reason = self.parakeet_worker().missing()
        if reason:
            self._warn_once(f"missing:{reason}", "Parakeet is chosen for speech recognition but is not usable here "
                            "(%s missing): faster-whisper is used", reason)
            return WHISPER
        return PARAKEET

    def _warn_once(self, key: str, message: str, *args) -> None:
        if key in self._parakeet_warned:
            logger.debug(message, *args)
        else:
            self._parakeet_warned.add(key)
            logger.warning(message, *args)

    def parakeet_running(self) -> int:
        return int(self._parakeet is not None and self._parakeet.running)

    def release_parakeet(self) -> int:
        """Stops the Parakeet worker unless it is transcribing (Settings > release)."""
        return self._parakeet.release() if self._parakeet is not None else 0

    def shutdown_parakeet(self) -> int:
        """Ends the Parakeet worker with the engine, a transcription in progress included (engine/app/main.py); that
        transcription fails then, it is not read again by faster-whisper."""
        self._stopping = True
        return self._parakeet.kill() if self._parakeet is not None else 0

    def _run_parakeet(self, samples: np.ndarray, quality: str) -> list:
        started = time.monotonic()
        found = parakeet_segments(self.parakeet_worker().transcribe(samples))
        self._parakeet_failures = 0
        self.speed.record(self.speed_key(quality), samples.size / SAMPLE_RATE, time.monotonic() - started)
        return found

    def _parakeet_failed(self, exc: Exception) -> None:
        self._parakeet_failures += 1
        self._warn_once("failed", "Parakeet speech recognition failed, faster-whisper is used instead: %s", exc)
        if self._parakeet_failures == GIVE_UP_AFTER:
            logger.warning("Parakeet failed %d times in a row: faster-whisper until the engine restarts",
                           GIVE_UP_AFTER)

    def model_available(self, quality: str = FAST) -> bool:
        """
        The fast model is always usable (downloaded once after the user's OK when missing: fast_model_on_disk); the
        accurate one only when it is on disk.
        """
        if quality != ACCURATE or self.engine(ACCURATE) == PARAKEET:
            return True
        return self._whisper_accurate_available()

    def _whisper_accurate_available(self) -> bool:
        name = self._whisper_name(ACCURATE)
        return bool(name) and (name == self._whisper_name(FAST) or local_model_path(name) is not None)

    def _whisper_uses_fast(self, quality: str) -> bool:
        return not (quality == ACCURATE and self._whisper_name(ACCURATE) not in ("", self._whisper_name(FAST)))

    def uses_fast_model(self, quality: str = FAST) -> bool:
        """True when a transcription of this quality runs on the fast model (the accurate one is a different model)."""
        return not (quality == ACCURATE and self.model_name(ACCURATE) not in ("", self.model_name(FAST)))

    def fast_model_on_disk(self) -> bool:
        """The fast model is on this computer (a model folder or the Hugging Face cache): no download needed."""
        if self.engine(FAST) == PARAKEET:
            return True
        return self._model is not None or local_model_path(self._whisper_name(FAST)) is not None

    def download_fast_model(self) -> str:
        """
        Downloads the fast model ONCE (blocking: call it in a thread), ONLY after the user's OK (model_download.py);
        returns its folder. Afterwards it is loaded from the local files, offline.
        """
        from faster_whisper import download_model

        name = self._whisper_name(FAST)
        logger.info("Downloading the speech recognition model '%s' (allowed by the user)", name)
        return str(download_model(name))

    def speed_key(self, quality: str = FAST) -> str:
        if self.engine(quality) == PARAKEET:
            return f"{_parakeet().LABEL}|{getattr(self._settings, 'parakeet_device', 'auto') or 'auto'}"
        return self._whisper_speed_key(quality)

    def _whisper_speed_key(self, quality: str) -> str:
        return f"{self._whisper_name(quality)}|{self._settings.stt_device}|{self._settings.stt_compute_type}"

    def real_time_factor(self, quality: str = FAST) -> tuple[float, bool]:
        """(seconds of work per second of audio, measured on this machine?)."""
        measured = self.speed.factor(self.speed_key(quality))
        if measured is not None:
            return measured, True
        return default_real_time_factor(self.model_name(quality)), False

    def _load_model(self):
        with self._lock:
            if self._model is None:
                from faster_whisper import WhisperModel

                name = self._whisper_name(FAST)
                if local_model_path(name) is None:
                    raise SpeechModelMissing(name)          # never downloaded without the user's OK (D80)
                device = self._whisper_device(name, FAST)
                self._model = WhisperModel(name, device=device, compute_type=self._settings.stt_compute_type,
                                            local_files_only=True)
                if self._gpu is not None:
                    self._gpu.loaded(FAST, self._model, device)
        return self._model

    def _load_accurate(self):
        name = self._whisper_name(ACCURATE)
        if not self._whisper_accurate_available():
            raise RuntimeError(f"the accurate speech model {name or '(none)'} is not on this computer "
                               "(it is never downloaded)")
        with self._lock:
            self._cancel_idle_timer()
            if self._accurate is None:
                from faster_whisper import WhisperModel

                if self._model is not None and is_large_model(self._whisper_name(FAST)):
                    self._model = None                     # at most one large model in memory
                device = self._whisper_device(name, ACCURATE)
                self._accurate = WhisperModel(name, device=device, compute_type=self._settings.stt_compute_type,
                                               local_files_only=True)
                if self._gpu is not None:
                    self._gpu.loaded(ACCURATE, self._accurate, device)
            self._accurate_users += 1
        return self._accurate

    def _done_with_accurate(self) -> None:
        with self._lock:
            self._accurate_users = max(0, self._accurate_users - 1)
            if self._accurate_users or self._accurate is None:
                return
            idle = float(getattr(self._settings, "stt_accurate_idle_s", 300) or 0)
            if idle <= 0:
                self._accurate = None
                return
            self._idle_timer = threading.Timer(idle, self.release_accurate)
            self._idle_timer.daemon = True
            self._idle_timer.start()

    def _cancel_idle_timer(self) -> None:
        if self._idle_timer is not None:
            self._idle_timer.cancel()
            self._idle_timer = None

    def _fast_idle_s(self) -> float:
        return float(getattr(self._settings, "stt_fast_idle_s", 900) or 0)

    def _done_with_fast(self) -> None:
        with self._lock:
            self._fast_users = max(0, self._fast_users - 1)
            self._fast_used = time.monotonic()
            self._arm_fast_timer(self._fast_idle_s())

    def _arm_fast_timer(self, delay: float) -> None:
        if delay > 0 and self._fast_timer is None and self._model is not None:
            self._fast_timer = threading.Timer(delay, self._fast_idle_check)
            self._fast_timer.daemon = True
            self._fast_timer.start()

    def _fast_idle_check(self) -> None:
        idle = self._fast_idle_s()
        with self._lock:
            self._fast_timer = None
            if self._model is None or idle <= 0:
                return
            left = idle - (time.monotonic() - self._fast_used)
            if self._fast_users or left > 0:
                self._arm_fast_timer(max(left, 1.0))           # used meanwhile: look again when it may be idle
                return
            logger.info("Freeing the fast speech model %s (idle)", self._whisper_name(FAST))
            self._model = None

    def release_fast(self) -> int:
        """Frees the fast model unless a transcription uses it (Settings > release, engine/app/release.py)."""
        with self._lock:
            if self._model is None or self._fast_users:
                return 0
            self._model = None
            return 1

    def preload(self) -> bool:
        """Loads the fast model ahead of a dictation (the microphone was pressed); True when it is ready."""
        if self.engine(FAST) == PARAKEET and self.parakeet_worker().warm():
            return True
        try:
            self._load_model()
        except Exception as exc:                            # not on disk, no faster-whisper: the dictation says so
            logger.debug("Fast speech model not preloaded: %s", exc)
            return False
        with self._lock:
            self._fast_used = time.monotonic()
            self._arm_fast_timer(self._fast_idle_s())
        return True

    def release_accurate(self) -> None:
        """Frees the accurate model (idle timer), unless a transcription is using it."""
        with self._lock:
            self._cancel_idle_timer()
            if self._accurate is not None and not self._accurate_users:
                logger.info("Freeing the accurate speech model %s (idle)", self._whisper_name(ACCURATE))
                self._accurate = None

    # -- transcription --------------------------------------------------------------------------------------------

    def _run(self, audio_bytes: bytes, language: str | None, quality: str, word_timestamps: bool = False) -> list:
        language = language or self._settings.stt_language or None
        samples = None
        if self.engine(quality) == PARAKEET and _parakeet().speaks(language):
            samples = decode_audio(audio_bytes)
            if samples.size == 0:
                return []
            processes.check_cancelled()                     # the turn was stopped while decoding: no model run
            try:
                return self._run_parakeet(samples, quality)
            except _parakeet().ParakeetError as exc:
                if self._stopping:
                    raise
                self._parakeet_failed(exc)
            processes.check_cancelled()                     # stopped meanwhile: no second run with faster-whisper
            if quality == ACCURATE and not self._whisper_accurate_available():
                quality = FAST                              # the fallback reads with the fast model then
        return self._run_whisper(audio_bytes, samples, language, quality, word_timestamps)

    def _run_whisper(self, audio_bytes: bytes, samples: np.ndarray | None, language: str | None, quality: str,
                     word_timestamps: bool) -> list:
        accurate = not self._whisper_uses_fast(quality)
        with contextlib.ExitStack() as gpu_use:
            gpu = self._whisper_gpu()
            if gpu is not None:
                gpu_use.enter_context(gpu.resident.counted())   # never dropped for the GPU under a transcription
            return self._whisper_pass(audio_bytes, samples, language, accurate, word_timestamps, gpu, gpu_use)

    def _whisper_pass(self, audio_bytes: bytes, samples: np.ndarray | None, language: str | None, accurate: bool,
                      word_timestamps: bool, gpu: whisper_gpu.WhisperGpu | None, gpu_use: contextlib.ExitStack) -> list:
        model = self._load_accurate() if accurate else self._load_model()
        if not accurate:
            with self._lock:
                self._fast_users += 1
        try:
            started = time.monotonic()
            samples = decode_audio(audio_bytes) if samples is None else samples
            if samples.size == 0:
                return []
            processes.check_cancelled()                     # the turn was stopped while decoding: no model run
            if gpu is not None:                             # on the GPU a shared use: a generation waits for it
                gpu_use.enter_context(gpu.resident.lease.use("cuda" if gpu.on_gpu(ACCURATE if accurate else FAST)
                                                             else "cpu"))
            options = {"word_timestamps": True} if word_timestamps else {}     # only the speaker transcript asks
            segments, _ = model.transcribe(
                samples,
                language=language,
                vad_filter=True,
                beam_size=5,
                **options,
            )
            collected = []                                  # the generator does the work: measure all of it
            for segment in segments:
                processes.check_cancelled()                 # a Stop ends the transcription at the next segment
                collected.append(segment)
            segments = collected
            self.speed.record(self._whisper_speed_key(ACCURATE if accurate else FAST), samples.size / SAMPLE_RATE,
                              time.monotonic() - started)
            return segments
        finally:
            if accurate:
                self._done_with_accurate()
            else:
                self._done_with_fast()

    def transcribe(self, audio_bytes: bytes, language: str | None = None, quality: str = FAST) -> str:
        """Transcribes the audio (blocking operation: call it in a thread)."""
        return " ".join(segment.text.strip() for segment in self._run(audio_bytes, language, quality)).strip()

    def transcribe_segments(self, audio_bytes: bytes, language: str | None = None,
                            quality: str = FAST) -> list[tuple[float, float, str]]:
        """The transcription as timed segments [(start s, end s, text)] (blocking: call it in a thread), for subtitles."""
        return [(float(segment.start), float(segment.end), segment.text.strip())
                for segment in self._run(audio_bytes, language, quality) if segment.text.strip()]

    def transcribe_words(self, audio_bytes: bytes, language: str | None = None,
                         quality: str = FAST) -> list[tuple[float, float, str, list[tuple[float, float, str]]]]:
        """
        Timed segments with their timed words [(start, end, text, [(start, end, word)])] (blocking: call it in a
        thread), for the speaker transcript: a segment where the speaker changes is split between two words.
        """
        result = []
        for segment in self._run(audio_bytes, language, quality, word_timestamps=True):
            text = segment.text.strip()
            if not text:
                continue
            words = [(float(word.start), float(word.end), str(word.word)) for word in (getattr(segment, "words", None) or [])]
            result.append((float(segment.start), float(segment.end), text, words))
        return result
