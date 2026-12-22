"""
Reading the answers aloud with a SAVED custom voice (Qwen3-TTS, multilingual Chatterbox or WhisperSpeech small /
medium: clone_engines.py).

Each engine lives in a separate Python environment (carlegid_qwen3tts, carlegid_voice, carlegid_whisperspeech):
loading it takes a while, so a persistent worker (engine/sandbox/helpers/qwen3tts_tts.py, voice_clone.py,
whisperspeech_tts.py, each --serve) keeps it in memory and synthesises one sentence per request; only one engine's
worker runs at a time (exclusive()). The worker starts at the first request and is stopped after a few idle minutes
(or when the engine exits: its stdin is closed).

The chat model comes first on the GPU (as Parakeet's worker, found live 2026-12-22: a helper on the GPU pushed the chat
model to the CPU, 6.9 tokens/s instead of 76):
  - it starts on the GPU only when the free VRAM covers the chat model's planned footprint PLUS its own need
    (helper_gpu.room_here; its need is the engine's measured peak, its CUDA memory capped at that less CUDA_CONTEXT_MB),
    never while a generation or a fine-tuning run holds the GPU; else the CPU. Without a running engine (a script) the
    free VRAM alone decides, as before;
  - on the GPU the helper caps its CUDA allocator at the budget (CARLEGID_GPU_BUDGET_MB, voice_clone.cap_gpu_memory)
    and gives the cache back after every sentence; a start or a sentence out of the budget is spoken again on the CPU;
  - it takes part in the engine's GPU coordination (engine/llm/residency/helper_gpu.py): each sentence a shared GPU
    use, stopped first when a generation, a chat model's load or a chat turn whose model is not whole in VRAM needs
    the VRAM (never in the middle of a sentence); on the GPU it also stops after speech.voice_gpu_idle_s unused.

speak_saved() is the one way every caller speaks a saved voice: it gives each engine what it needs (WhisperSpeech the
speaker-embedding cache, Qwen3-TTS its clip and transcript: qwen3tts_reference.py) and, when another engine fails,
reads with Chatterbox instead and says why (Spoken.fallback_error). The audio it returns goes through the callers'
usual path (the avatar's lip-sync among them), whatever engine made it.

Only voices saved with a declaration of consent can be used (see engine/tools/media/voices.py);
Chatterbox always applies its audio watermark (Qwen3-TTS and WhisperSpeech have none).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from engine.assistant.speech import clone_engines
from engine.assistant.speech.text_to_speech import lexicon
from engine.core.background_tasks import background
from engine.llm.residency.memory_planner import query_gpu_memory
from engine.tools.media.voices import HELPER, MIN_FREE_VRAM_FOR_GPU_MB, VOICE_PYTHON, has_consent, voice_name
from engine.core.platform import spawn

logger = logging.getLogger(__name__)

RESULT_PREFIX = "@@RESULT "
IDLE_SHUTDOWN_S = 300
START_TIMEOUT_S = 300            # first load of the model (download excluded: it must already be in the cache)
SENTENCE_TIMEOUT_S = 180
CUDA_CONTEXT_MB = 500            # what the CUDA runtime takes beyond the allocator's cap (context, kernels)
GPU_IDLE_S = 120.0               # on the GPU the worker stops after this long unused (speech.voice_gpu_idle_s)
GPU_BUDGET_ENV = "CARLEGID_GPU_BUDGET_MB"    # the helper's CUDA memory cap (voice_clone.cap_gpu_memory)


class ClonedVoiceError(RuntimeError):
    """The saved voice cannot be used now (not installed, no consent, worker failure)."""


def saved_voices_folder(data_dir: Path, user_id: str | None, name: str = "") -> Path:
    """The folder of a user's saved voice `name` (engine/assistant/speech/voice_store.py: his account's, a person's
    or the place of before); without a name, where a new voice of his goes."""
    from engine.assistant.speech import voice_store

    return voice_store.folder_of(Path(data_dir), user_id, name) if name else voice_store.folder(Path(data_dir), user_id)


def consented_voices(data_dir: Path, user_id: str | None) -> list[str]:
    """Names of the saved voices of the user that carry a declaration of consent (in every folder of his voices)."""
    from engine.assistant.speech import voice_store

    return sorted(name for name, folder in voice_store.names(Path(data_dir), user_id).items()
                  if has_consent(folder, name))


def consented_reference(data_dir: Path, user_id: str | None, name: str) -> Path:
    """The reference sample of a saved voice, only if it was saved with consent."""
    clean = voice_name(name)
    folder = saved_voices_folder(data_dir, user_id, clean)
    reference = folder / f"{clean}.wav"
    if not clean or not reference.is_file() or not has_consent(folder, clean):
        raise ClonedVoiceError(f"saved voice not available or without consent: {name}")
    return reference


class ClonedVoiceSynthesizer:
    def __init__(self, python: Path = VOICE_PYTHON, helper: Path = HELPER, idle_shutdown_s: float = IDLE_SHUTDOWN_S,
                 engine: str = clone_engines.CHATTERBOX, min_free_vram_mb: int = MIN_FREE_VRAM_FOR_GPU_MB,
                 missing: Callable[[], str] | None = None, extra_args: tuple[str, ...] = (),
                 gpu_idle_s: float = GPU_IDLE_S):
        self._python = python
        self._extra_args = tuple(extra_args)     # after "--serve <device>" (WhisperSpeech: its T2S model)
        self._helper = helper
        self._idle_shutdown_s = idle_shutdown_s
        self._gpu_idle_s = float(gpu_idle_s or 0)
        self.engine = engine
        self._min_free_vram_mb = min_free_vram_mb    # its need on the GPU: the capped budget + the CUDA context
        self._missing = missing                  # "" when its models are there (WhisperSpeech), None = not checked
        self._process: asyncio.subprocess.Process | None = None
        self._lock = asyncio.Lock()
        self._idle_timer: asyncio.TimerHandle | None = None
        self.device = ""                         # the running worker's device ("" when none runs)
        self._lease = None                       # helper_gpu.HelperLease, made at the first request
        self._in_use = False                     # a sentence (its start included) is being spoken, inside its GPU use

    @property
    def gpu_budget_mb(self) -> int:
        """The cap of its CUDA memory: its need less the CUDA context."""
        return max(256, int(self._min_free_vram_mb) - CUDA_CONTEXT_MB)

    @property
    def installed(self) -> bool:
        return self._python.exists() and self._helper.exists() and not (self._missing and self._missing())

    @property
    def running(self) -> bool:
        return bool(self._process and self._process.returncode is None)

    async def synthesize(self, text: str, reference: Path, language: str = "en", expressiveness: float = 0.5,
                         cfg_weight: float | None = None, embedding: Path | None = None,
                         reference_text: str | None = None) -> bytes:
        """WAV bytes of `text` spoken with the reference voice (one request at a time); cfg_weight None = the
        helper's own choice for that expressiveness; embedding = the speaker-embedding cache (WhisperSpeech);
        reference_text = what the reference says (Qwen3-TTS)."""
        if not self.installed:
            raise ClonedVoiceError(f"voice engine not installed ({self.engine})")
        request = {"text": text, "reference": str(reference), "language": (language or "en")[:2],
                   "exaggeration": float(expressiveness)}
        if cfg_weight is not None:
            request["cfg_weight"] = min(1.0, max(0.0, float(cfg_weight)))
        if embedding is not None:
            request["embedding"] = str(embedding)
        if reference_text is not None:
            request["reference_text"] = reference_text
        async with self._lock:
            self._cancel_idle_timer()
            try:
                was_running = self.running
                device = self.device if was_running else await self._start_device()
                async with self._gpu_lease().use_async(device):          # a generation never runs under it
                    self._in_use = True
                    if was_running and not self.running:     # stopped for the GPU while it waited for it: asked again
                        device = await self._start_device()
                    await self._ensure_started(device)
                    with tempfile.TemporaryDirectory(prefix="carlegid_voice_") as folder:
                        output = Path(folder) / "sentence.wav"
                        result = await self._ask({**request, "output": str(output)})
                        if result.get("out_of_memory") and self.device == "cuda":
                            logger.warning("Saved voice: the sentence does not fit in the %s worker's GPU budget "
                                           "(%d MB): spoken on the CPU", self.engine, self.gpu_budget_mb)
                            await self._stop()
                            await self._ensure_started("cpu")
                            result = await self._ask({**request, "output": str(output)})
                        if not result.get("ok") or not output.exists():
                            raise ClonedVoiceError(result.get("error") or "synthesis failed")
                        return output.read_bytes()
            except (asyncio.TimeoutError, BrokenPipeError, ConnectionResetError) as exc:
                await self._stop()
                raise ClonedVoiceError(f"voice worker not responding: {exc!r}") from exc
            except asyncio.CancelledError:
                # The worker still answers the abandoned request: its result line would be read as the answer to the
                # NEXT request (and so on, one behind, until the worker stops). It is stopped now instead.
                self._discard_worker()
                raise
            finally:
                self._in_use = False
                self._schedule_idle_stop()

    async def _ask(self, request: dict) -> dict:
        """One sentence to the running worker; its answer."""
        self._process.stdin.write((json.dumps(request) + "\n").encode("utf-8"))
        await self._process.stdin.drain()
        return await self._read_result(SENTENCE_TIMEOUT_S)

    def _gpu_lease(self):
        from engine.llm.residency import helper_gpu

        if self._lease is None:
            self._lease = helper_gpu.HelperLease(f"{self.engine} saved-voice worker", self.yield_gpu)
        return self._lease

    async def _start_device(self) -> str:
        """The GPU only with room beside the chat model's plan (module docstring), else the CPU."""
        from engine.llm.residency import helper_gpu

        why = helper_gpu.refused("auto")
        if not why:
            why = await helper_gpu.room_here(self._min_free_vram_mb)
            if why is None:                              # no running engine (a script): the free VRAM alone
                gpu = await query_gpu_memory()
                return "cuda" if gpu.available and gpu.free_mb >= self._min_free_vram_mb else "cpu"
        if why:
            logger.info("The %s saved-voice worker starts on the CPU (the GPU is the chat model's): %s",
                        self.engine, why)
            return "cpu"
        return "cuda"

    async def _ensure_started(self, device: str = "cpu") -> None:
        if self._process and self._process.returncode is None:
            return
        logger.info("Starting the saved-voice worker (%s, %s)", self.engine, device)
        environment = {**os.environ, GPU_BUDGET_ENV: str(self.gpu_budget_mb)} if device == "cuda" else None
        from engine.core.temporary_scope import outside
        with outside():                                 # it serves every chat: never a temporary chat's folders
            self._process = await spawn.start(
                str(self._python), str(self._helper), "--serve", device, *self._extra_args,
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                env=environment,
            )
        ready = await self._read_result(START_TIMEOUT_S)
        if not ready.get("ready"):
            await self._stop()
            if ready.get("out_of_memory") and device == "cuda":
                logger.warning("The %s saved-voice worker does not load within its GPU budget (%d MB): it starts on "
                               "the CPU", self.engine, self.gpu_budget_mb)
                return await self._ensure_started("cpu")
            raise ClonedVoiceError("the voice worker did not start")
        self.device = device
        self._gpu_lease().holding(device == "cuda")      # a generation, a chat model's load stop it first

    async def _read_result(self, timeout: float) -> dict:
        """Next "@@RESULT" line of the worker (other output of the libraries is ignored)."""
        async def read() -> dict:
            while True:
                line = await self._process.stdout.readline()
                if not line:
                    raise ClonedVoiceError("the voice worker has exited")
                text = line.decode("utf-8", "replace").strip()
                if text.startswith(RESULT_PREFIX):
                    return json.loads(text[len(RESULT_PREFIX):])
        return await asyncio.wait_for(read(), timeout)

    # ------------------------------------------------------------------ #
    # Lifetime of the worker
    # ------------------------------------------------------------------ #

    def _idle_limit(self) -> float:
        """Seconds unused before it stops: on the GPU at most speech.voice_gpu_idle_s."""
        if self.device == "cuda" and self._gpu_idle_s > 0:
            return min(self._idle_shutdown_s, self._gpu_idle_s) if self._idle_shutdown_s > 0 else self._gpu_idle_s
        return self._idle_shutdown_s

    def _schedule_idle_stop(self) -> None:
        if self._process and self._process.returncode is None:
            loop = asyncio.get_running_loop()
            self._idle_timer = loop.call_later(self._idle_limit(), self._start_idle_shutdown)

    def _start_idle_shutdown(self) -> None:
        # The event loop keeps only weak references to tasks: the engine's tracker keeps this one until it ends (AR-18)
        background.track(asyncio.ensure_future(self.shutdown()))

    def _cancel_idle_timer(self) -> None:
        if self._idle_timer:
            self._idle_timer.cancel()
            self._idle_timer = None

    async def shutdown(self) -> None:
        await self.yield_gpu()

    async def yield_gpu(self) -> int:
        """Stops the worker unless a sentence is being spoken, its start included (the idle timer, exclusive(), the
        GPU wanted by a generation or the chat model: helper_gpu); 1 when it stopped. Never waits for the request lock:
        a request queued on it may itself wait for the generation asking (a deadlock); a request that waits for the
        GPU starts the worker again afterwards, where there is room."""
        if self._in_use or not self.running:
            return 0
        self._cancel_idle_timer()
        await self._stop()                          # _process is None at once: a second caller finds nothing to stop
        return 1

    def _discard_worker(self) -> None:
        """Kills the worker at once (no waiting: the caller is being cancelled); the next request starts a new one."""
        process, self._process = self._process, None
        self._left_gpu()
        if process is not None and process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            logger.info("Saved-voice worker stopped (request abandoned)")

    def _left_gpu(self) -> None:
        self.device = ""
        if self._lease is not None:
            self._lease.holding(False)

    async def _stop(self) -> None:
        process, self._process = self._process, None
        self._left_gpu()
        if not process or process.returncode is not None:
            return
        try:
            process.stdin.close()                    # the worker exits at the end of its input
            await asyncio.wait_for(process.wait(), 10)
        except (asyncio.TimeoutError, BrokenPipeError, ConnectionResetError):
            process.kill()
            await process.wait()
        logger.info("Saved-voice worker stopped")


# Each engine's need on the GPU (its CUDA memory capped at this less CUDA_CONTEXT_MB)
WHISPERSPEECH_MIN_FREE_VRAM_MB = 2500    # small T2S + base S2A + vocoder + speaker model, with headroom
WHISPERSPEECH_MEDIUM_MIN_FREE_VRAM_MB = 5500   # the medium T2S: peak 4.9 GB seen on the RTX 3070 (2026-11-16)
QWEN3TTS_MIN_FREE_VRAM_MB = 4000         # bfloat16 talker + speech tokenizer: peak 3.1 GB seen (2026-11-16)
_shared: dict[str, ClonedVoiceSynthesizer] = {}


def _make(engine: str) -> ClonedVoiceSynthesizer:
    from engine.core.settings import get_settings

    settings = get_settings()
    gpu_idle_s = float(getattr(getattr(settings, "speech", None), "voice_gpu_idle_s", GPU_IDLE_S) or 0)
    if engine in clone_engines.EXPERIMENTAL:
        python = clone_engines.whisperspeech_python(settings)           # setting speech.whisperspeech_python
        medium = engine == clone_engines.WHISPERSPEECH_MEDIUM
        return ClonedVoiceSynthesizer(
            python=python, helper=clone_engines.WHISPERSPEECH_HELPER, engine=engine,
            min_free_vram_mb=WHISPERSPEECH_MEDIUM_MIN_FREE_VRAM_MB if medium else WHISPERSPEECH_MIN_FREE_VRAM_MB,
            missing=lambda: clone_engines.whisperspeech_missing(python, engine=engine),
            extra_args=(clone_engines.WHISPERSPEECH_T2S[engine],), gpu_idle_s=gpu_idle_s)
    if engine == clone_engines.QWEN3TTS:
        python = clone_engines.qwen3tts_python(settings)                # setting speech.qwen3tts_python
        return ClonedVoiceSynthesizer(python=python, helper=clone_engines.QWEN3TTS_HELPER, engine=engine,
                                      min_free_vram_mb=QWEN3TTS_MIN_FREE_VRAM_MB,
                                      missing=lambda: clone_engines.qwen3tts_missing(python), gpu_idle_s=gpu_idle_s)
    from engine.tools.media.voices import voice_python

    return ClonedVoiceSynthesizer(python=voice_python(settings), gpu_idle_s=gpu_idle_s)   # setting speech.voice_python


def shared_synthesizer(engine: str = clone_engines.CHATTERBOX) -> ClonedVoiceSynthesizer:
    """The engine's worker for that voice engine (Chatterbox by default)."""
    engine = clone_engines.clean(engine)
    if engine not in _shared:
        _shared[engine] = _make(engine)
    return _shared[engine]


async def exclusive(engine: str = clone_engines.CHATTERBOX) -> ClonedVoiceSynthesizer:
    """The worker of `engine`, after stopping the other engines' idle workers (one voice model in memory at a time)."""
    wanted = shared_synthesizer(engine)
    for other in [worker for worker in _shared.values() if worker is not wanted and worker.running]:
        await other.shutdown()
    return wanted


def any_installed() -> bool:
    """True when at least one engine can speak a saved voice on this computer (blocking file checks)."""
    return any(shared_synthesizer(engine).installed for engine in clone_engines.ENGINES)


# ----- speaking a saved voice ---------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Spoken:
    wav: bytes
    engine: str                        # the engine that spoke
    fallback_error: str = ""           # set: the engine asked failed (this says why) and Chatterbox spoke instead


async def _speak_with(engine: str, workers: Callable, reference: Path, text: str, language: str,
                      expressiveness: float, cfg_weight: float | None, transcribe: Callable | None) -> bytes:
    worker = await workers(engine)
    extra: dict = {}
    if engine in clone_engines.EXPERIMENTAL:
        extra["embedding"] = clone_engines.embedding_cache(reference)
    elif engine == clone_engines.QWEN3TTS:
        from engine.assistant.speech import qwen3tts_reference

        reference, extra["reference_text"] = await asyncio.to_thread(qwen3tts_reference.prepare, reference, transcribe)
    return await worker.synthesize(text, reference, language, expressiveness, cfg_weight, **extra)


async def speak_saved(reference: Path, text: str, language: str = "en", expressiveness: float = 0.5,
                      engine: str = clone_engines.CHATTERBOX, cfg_weight: float | None = None,
                      transcribe: Callable[[bytes], str] | None = None, workers: Callable | None = None) -> Spoken:
    """The saved voice (its consented reference sample) saying `text` with `engine`; when that engine is not
    Chatterbox and fails, Chatterbox reads instead (Spoken.fallback_error says why). `transcribe` (WAV bytes -> text)
    gives Qwen3-TTS the words of its clip; `workers` is exclusive() (a test passes its own)."""
    engine, workers = clone_engines.clean(engine), workers or exclusive
    text = lexicon().spoken(text, language)              # the dictionary's respellings (UNS-24)
    arguments = (reference, text, language or "en", expressiveness, cfg_weight, transcribe)
    try:
        return Spoken(await _speak_with(engine, workers, *arguments), engine)
    except ClonedVoiceError as exc:
        if engine == clone_engines.CHATTERBOX:
            raise
        logger.warning("Saved voice: %s failed (%s), Chatterbox reads instead", engine, exc)
        return Spoken(await _speak_with(clone_engines.CHATTERBOX, workers, *arguments), clone_engines.CHATTERBOX,
                      str(exc)[:200] or type(exc).__name__)
