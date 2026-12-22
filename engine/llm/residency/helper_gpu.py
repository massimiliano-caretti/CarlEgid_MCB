"""
The GPU lease of the helper workers: Granite-Docling (engine/knowledge/granite_docling.py) and Parakeet
(engine/assistant/speech/parakeet_worker.py), programs in their own environments driven from worker threads, both off
by default; the saved-voice workers (engine/assistant/speech/cloned_voice.py: Chatterbox, WhisperSpeech, Qwen3-TTS),
driven from the engine's loop (room_here, use_async, an async release); the local reranker, pyannote and faster-whisper
off the CPU, models in the engine's own process (engine/knowledge/reranker.py, engine/assistant/speech/diarization/
backends.py, engine/assistant/speech/whisper_gpu.py); the reranker's llama-server with GPU layers asked (a lease
without its own generation hook: engine/knowledge/reranker_server.py). Imported at their first request only: a
switched-off feature costs nothing at start-up. The audit of every GPU user: docs/research/2026-12-22-gpu-helpers-
audit.md.

Like the reranker's llama-server with GPU layers (engine/knowledge/reranker_server.py) they take part in the engine's
GPU coordination (engine/llm/residency/gpu_coordinator.py). The chat model comes first: a helper never pushes it off the
GPU (found live 2026-12-22: Parakeet on the GPU held 6.2 GB of 8, the chat model loaded 23% on it, 6.9 tokens/s
instead of 76).
  start      refused()     a worker never loads on the GPU while a background job (a fine-tuning run, an engine
                           calibration) holds a lease, nor, with device "auto", while a ComfyUI generation holds or
                           awaits the GPU: the CPU then ("cuda" waits for the generation instead: use())
             room()        with device "auto" it loads on the GPU only when the free VRAM covers the chat model's
                           planned footprint (the memory planner's estimate at its decided context; 0 when it is
                           already whole in VRAM) PLUS the worker's own need PLUS the planner's reserve; never while a
                           loaded model is split between GPU and CPU. Asked on the engine's loop from the worker's thread
             room_here()   the same, awaited by a worker that runs on the engine's loop
  requests   use()         on the GPU each request, its start included, is a shared GPU use taken from the worker's
                           thread: a generation waits for it, it waits for a generation (it never loads under one);
                           a stopped turn or indexing ends the wait (ProcessCancelled); use_async() the same for a
                           worker on the engine's loop
  release    holding()     while a worker runs on the GPU it is a release hook: a generation that takes the GPU stops
                           it first (no request runs then: each holds a shared use); release_idle() stops those unused
                           when a chat turn's model is not whole in VRAM (chat_priority.make_room), when a model's
                           load would not fit beside them (backend_yield: the planner's plan, OllamaClient.before_load)
                           and when the chat model writes in slow mode split (slow_mode); never during a request
Without a running engine (a script, the tests) nothing is coordinated: as before.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from contextlib import asynccontextmanager, contextmanager
from typing import TYPE_CHECKING, AsyncIterator, Callable, Iterator

from engine.core.platform import processes
from engine.llm.residency.gpu_coordinator import engine_coordinator, shared_use

if TYPE_CHECKING:
    from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

WAIT_POLL_S = 0.25                  # a thread waiting for the GPU looks this often whether its work was stopped
ROOM_TIMEOUT_S = 15.0               # room(): the engine's answer (nvidia-smi, Ollama's /api/ps) awaited this long
MB = 1024 * 1024

_HOLDING: set["HelperLease"] = set()             # the workers running on the GPU now
_HOLDING_LOCK = threading.Lock()


def refused(setting: str) -> str:
    """Why a worker about to start must not load on the GPU now ("" = it may; the module's docstring)."""
    found = engine_coordinator()
    if found is None or setting == "cpu":
        return ""
    gpu = found[0]
    try:
        holders = list(gpu.background_holders)
    except RuntimeError:                         # its leases changed while this thread read them: taken, to be safe
        return "a background GPU job holds the GPU"
    if holders:
        return f"{', '.join(holders)} holds the GPU"
    if setting != "cuda" and gpu.generation_busy:
        return "a generation holds the GPU"
    return ""


def room(need_mb: float, timeout_s: float = ROOM_TIMEOUT_S) -> str | None:
    """From a worker's thread, about to start with device "auto": "" when the GPU has room for need_mb beside the chat
    model (module docstring), else why not; None without a running engine (the caller decides as before)."""
    found = engine_coordinator()
    services = getattr(found[0], "engine_services", None) if found is not None else None   # backend_yield.install
    if found is None or services is None or _on_loop(found[1]):
        return None
    try:
        future = asyncio.run_coroutine_threadsafe(chat_room(services, need_mb), found[1])
    except RuntimeError:                         # the loop closed meanwhile
        return None
    try:
        return future.result(timeout_s)
    except Exception as exc:                     # not measurable: the chat model first, the CPU
        future.cancel()
        return f"the GPU room could not be measured ({type(exc).__name__}: {exc})"


async def room_here(need_mb: float, timeout_s: float = ROOM_TIMEOUT_S) -> str | None:
    """room() for a worker running on the engine's loop (the saved-voice workers, a tool, the local reranker)."""
    found = engine_coordinator()
    services = getattr(found[0], "engine_services", None) if found is not None else None
    if found is None or services is None or not _on_loop(found[1]):
        return None
    try:
        return await asyncio.wait_for(chat_room(services, need_mb), timeout_s)
    except Exception as exc:                     # not measurable: the chat model first, the CPU
        return f"the GPU room could not be measured ({type(exc).__name__}: {exc})"


async def chat_room(services: ModelAccess, need_mb: float) -> str:
    """On the engine's loop: "" when the free VRAM covers the chat model's planned footprint + need_mb + the planner's
    reserve, else why not."""
    from engine.llm.residency.residency import SPLIT_THRESHOLD

    planner = getattr(services, "memory_planner", None)
    if planner is not None:
        gpu = await planner.gpu(fresh=True)
    else:
        from engine.llm.residency.gpu_memory import query_gpu_memory
        gpu = await query_gpu_memory()
    if not gpu.available:
        return "no GPU memory information"
    loaded: dict[str, dict] = {}
    ollama = getattr(services, "ollama", None)
    for entry in (await ollama.loaded_models(max_age=0) if ollama is not None else []):
        name = str(entry.get("name") or entry.get("model") or "")
        size, in_vram = int(entry.get("size") or 0), int(entry.get("size_vram") or 0)
        if size and 0 < in_vram < size * SPLIT_THRESHOLD:
            return f"{name} is split between GPU and CPU ({round(100 * in_vram / size)}% in VRAM)"
        loaded[name] = entry
    holder = getattr(getattr(services, "llamacpp", None), "gpu_holder", None)
    served = holder() if callable(holder) else None
    planned, chat = 0, ""
    for name in chat_models(services):
        if name in loaded or (served and served[0] == name):
            continue                             # in VRAM already: the free VRAM is what is left beside it
        need = await _planned_mb(services, planner, name)
        if need is None:
            return f"the VRAM {name} needs is not known"
        if need > planned:
            planned, chat = need, name
    reserve_of = getattr(planner, "_vram_reserve_mb", None)          # what the planner keeps free on the card
    reserve = int(reserve_of(gpu)) if callable(reserve_of) else 0
    if gpu.free_mb < planned + need_mb + reserve:
        return (f"{gpu.free_mb} MB free < {int(need_mb)} MB for it + {planned} MB planned for "
                f"{chat or 'the chat model'} + {reserve} MB of reserve")
    return ""


def chat_models(services: ModelAccess) -> list[str]:
    """The models a chat turn loads next: the default model and the one the latest chat turn ran on."""
    names = [str(getattr(getattr(getattr(services, "settings", None), "ollama", None), "default_model", "") or "")]
    latest = getattr(getattr(services, "residency", None), "latest_chat_model", None)
    names.append(str(latest() or "") if callable(latest) else "")
    return [name for index, name in enumerate(names) if name and name not in names[:index]]


async def _planned_mb(services: ModelAccess, planner, name: str) -> int | None:
    """The VRAM the planner expects `name` to take when it loads at its decided context; 0 for a model that is not a
    local one (nothing loads on this GPU); None when its size is unknown."""
    models = getattr(services, "models", None)
    info = await models.get(name) if models is not None else None
    if info is None:
        return 0
    size = int(getattr(info, "size_bytes", 0) or 0)
    if not size:
        return None
    if planner is None:
        return int(size / MB * 1.2)
    decided = planner.context_decisions().get(name, {})
    context = int(decided.get("num_ctx") or getattr(getattr(services.settings, "ollama", None), "num_ctx", 0) or 0)
    return int((await planner.fit_estimate(info, context)).get("needed_mb") or 0)


def holding() -> list[str]:
    """The names of the workers running on the GPU now."""
    with _HOLDING_LOCK:
        return sorted(lease.name for lease in _HOLDING)


async def release_idle(min_idle_s: float) -> list[str]:
    """The workers on the GPU unused for min_idle_s stop (a request in progress is never touched); their names."""
    with _HOLDING_LOCK:
        leases = list(_HOLDING)
    stopped = []
    for lease in leases:
        if time.monotonic() - lease.last_used >= min_idle_s and await lease.released():
            stopped.append(lease.name)
    return stopped


async def give_way(model: str, reason: str) -> list[str]:
    """Every worker on the GPU stops for `model`'s load (none in the middle of a request); the names of those stopped."""
    stopped = await release_idle(0.0)
    if stopped:
        logger.info("GPU: %s stopped to give the VRAM to %s (%s)", ", ".join(stopped), model, reason)
    return stopped


def _on_loop(loop: asyncio.AbstractEventLoop) -> bool:
    try:
        return asyncio.get_running_loop() is loop
    except RuntimeError:
        return False


def _call_on(loop: asyncio.AbstractEventLoop, function, *args) -> None:
    """function(*args) on the loop (the coordinator's lists are the loop's); nothing once the loop has closed."""
    try:
        loop.call_soon_threadsafe(function, *args)
    except RuntimeError:
        pass


class HelperLease:
    """One worker's part: its shared GPU uses, and its release hook while it runs on the GPU."""

    def __init__(self, name: str, release: Callable[[], int]):
        self.name = name
        self.release = release              # stops the worker unless a request uses it; 1 when it did (blocking,
                                            # run in a thread, or a coroutine function awaited on the loop)
        self.last_used = time.monotonic()
        self._hooked = None                 # (coordinator, loop, with its release hook) while it holds the GPU
        self._lock = threading.Lock()

    async def released(self) -> int:
        """Its release, from the engine's loop: a coroutine function awaited there, a blocking one in a thread."""
        if asyncio.iscoroutinefunction(self.release):
            return int(await self.release() or 0)
        return int(await asyncio.to_thread(self.release) or 0)

    @asynccontextmanager
    async def use_async(self, device: str) -> AsyncIterator[None]:
        """One request of a worker driven from the engine's loop: a shared GPU use on "cuda" (as use())."""
        found = engine_coordinator() if device == "cuda" else None
        if found is None or not _on_loop(found[1]):
            yield
            return
        async with shared_use(found[0], "helpers", self.name):
            self.last_used = time.monotonic()
            try:
                yield
            finally:
                self.last_used = time.monotonic()

    @contextmanager
    def use(self, device: str) -> Iterator[None]:
        """One request of the worker (blocking, from its thread): a shared GPU use on "cuda", nothing else."""
        found = engine_coordinator() if device == "cuda" else None
        if found is None or _on_loop(found[1]):     # the CPU, no engine, or the event loop itself (never blocked)
            yield
            return
        gpu, loop = found
        entered, leave = threading.Event(), []

        async def hold() -> None:
            leave.append(asyncio.Event())
            async with shared_use(gpu, "helpers", self.name):     # counted with the runtime coordinator
                entered.set()
                await leave[0].wait()

        request = hold()
        try:
            held = asyncio.run_coroutine_threadsafe(request, loop)
        except RuntimeError:                         # the loop closed meanwhile: nothing to share
            request.close()
            held = None
        try:
            while held is not None and not entered.wait(WAIT_POLL_S):
                if held.done():                      # ended without the use (the engine stopping)
                    break
                processes.check_cancelled()          # the turn or the indexing was stopped: no more waiting
        except BaseException:
            if held is not None:
                held.cancel()
            raise
        self.last_used = time.monotonic()
        try:
            yield
        finally:
            self.last_used = time.monotonic()
            if leave:
                _call_on(loop, leave[0].set)

    def holding(self, on_gpu: bool, generation_hook: bool = True) -> None:
        """The worker runs on the GPU now (a generation stops it first) or not any more. generation_hook False: the
        worker has its own release hook with the coordinator (the reranker's llama-server); only the chat model's
        releases (release_idle, give_way) reach it through this lease."""
        with self._lock:
            if on_gpu:
                found = engine_coordinator()
                if found is None or self._hooked is not None:
                    return
                self._hooked = (*found, generation_hook)
                if generation_hook:
                    _call_on(found[1], found[0].add_release_hook, self._for_generation)
                with _HOLDING_LOCK:
                    _HOLDING.add(self)
                return
            hooked, self._hooked = self._hooked, None
        if hooked is not None and hooked[2]:
            _call_on(hooked[1], hooked[0].remove_release_hook, self._for_generation)
        with _HOLDING_LOCK:
            _HOLDING.discard(self)

    async def _for_generation(self) -> None:
        """The release hook: a generation takes the whole GPU (no request of the worker runs now)."""
        if await self.released():
            logger.info("GPU: the %s stopped for a generation", self.name)


class GpuResident:
    """A model loaded on the GPU inside the engine's own process (the local reranker, pyannote): the same lease as a
    worker program's, its uses counted (in_use), dropped when the GPU is wanted or after idle_s unused. Its CUDA memory
    is not capped: a cap would hold for every model of the engine's process (torch's allocator is per process).
    drop() forgets the model (blocking, any thread); its cached CUDA blocks then go back to the card."""

    def __init__(self, name: str, drop: Callable[[], None], idle_s: float = 120.0):
        self.name, self._drop, self.idle_s = name, drop, float(idle_s or 0)
        self.lease = HelperLease(name, self.release)
        self.on_gpu = False
        self._uses = 0
        self._lock = threading.Lock()
        self._timer: threading.Timer | None = None

    def placed(self, device: str) -> None:
        """The model was just loaded on `device`: on cuda it holds the GPU now."""
        with self._lock:
            self.on_gpu = device == "cuda"
        self.lease.holding(self.on_gpu)
        self._schedule()

    @contextmanager
    def counted(self) -> Iterator[None]:
        """One request, its load included: a release never drops the model under it (its shared GPU use, once the
        device is known: lease.use / lease.use_async)."""
        with self._lock:
            self._uses += 1
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
        try:
            yield
        finally:
            with self._lock:
                self._uses -= 1
            self._schedule()

    @property
    def in_use(self) -> bool:
        return self._uses > 0

    def release(self) -> int:
        """Drops the model on the GPU unless a request uses it (blocking); 1 when it did."""
        with self._lock:
            if self._uses or not self.on_gpu:
                return 0
            self.on_gpu = False
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
        self.lease.holding(False)
        self._drop()
        import gc
        import sys

        gc.collect()
        torch = sys.modules.get("torch")
        try:
            if torch is not None and torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception as exc:                 # the blocks go back at the process's end then
            logger.debug("CUDA cache not emptied: %s", exc)
        logger.info("GPU: the %s left the GPU", self.name)
        return 1

    def _schedule(self) -> None:
        """On the GPU and unused: dropped after idle_s."""
        with self._lock:
            if not self.on_gpu or self._uses or self.idle_s <= 0:
                return
            if self._timer is not None:
                self._timer.cancel()
            self._timer = threading.Timer(self.idle_s, self.release)
            self._timer.daemon = True
            self._timer.start()


__all__ = ["GpuResident", "HelperLease", "chat_models", "chat_room", "give_way", "holding", "refused", "release_idle",
           "room", "room_here"]
