"""
The GPU lease of the helper workers: Granite-Docling (engine/knowledge/granite_docling.py) and Parakeet
(engine/assistant/speech/parakeet_worker.py), programs in their own environments driven from worker threads, both off
by default. Imported at their first request only: a switched-off feature costs nothing at start-up.

Like the reranker's llama-server with GPU layers (engine/knowledge/reranker_server.py) they take part in the engine's
GPU coordination (engine/llm/residency/gpu_coordinator.py):
  start      refused()     a worker never loads on the GPU while a background job (a fine-tuning run, an engine
                           calibration) holds a lease, nor, with device "auto", while a ComfyUI generation holds or
                           awaits the GPU: the CPU then ("cuda" waits for the generation instead: use())
  requests   use()         on the GPU each request, its start included, is a shared GPU use taken from the worker's
                           thread: a generation waits for it, it waits for a generation (it never loads under one);
                           a stopped turn or indexing ends the wait (ProcessCancelled)
  release    holding()     while a worker runs on the GPU it is a release hook: a generation that takes the GPU stops
                           it first (no request runs then: each holds a shared use); release_idle() stops those unused
                           for a while when a chat turn's model is not whole in VRAM (chat_priority.make_room)
Without a running engine (a script, the tests) nothing is coordinated: as before.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from contextlib import contextmanager
from typing import Callable, Iterator

from engine.core.platform import processes
from engine.llm.residency.gpu_coordinator import engine_coordinator, shared_use

logger = logging.getLogger(__name__)

WAIT_POLL_S = 0.25                  # a thread waiting for the GPU looks this often whether its work was stopped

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
        if time.monotonic() - lease.last_used >= min_idle_s and await asyncio.to_thread(lease.release):
            stopped.append(lease.name)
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
        self.release = release              # blocking: stops the worker unless a request uses it; 1 when it did
        self.last_used = time.monotonic()
        self._hooked = None                 # (coordinator, loop) its release hook is registered with
        self._lock = threading.Lock()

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

    def holding(self, on_gpu: bool) -> None:
        """The worker runs on the GPU now (a generation stops it first) or not any more."""
        with self._lock:
            if on_gpu:
                found = engine_coordinator()
                if found is None or self._hooked is not None:
                    return
                self._hooked = found
                _call_on(found[1], found[0].add_release_hook, self._for_generation)
                with _HOLDING_LOCK:
                    _HOLDING.add(self)
                return
            hooked, self._hooked = self._hooked, None
        if hooked is not None:
            _call_on(hooked[1], hooked[0].remove_release_hook, self._for_generation)
        with _HOLDING_LOCK:
            _HOLDING.discard(self)

    async def _for_generation(self) -> None:
        """The release hook: a generation takes the whole GPU (no request of the worker runs now)."""
        if await asyncio.to_thread(self.release):
            logger.info("GPU: the %s stopped for a generation", self.name)


__all__ = ["HelperLease", "holding", "refused", "release_idle"]
