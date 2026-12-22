"""
Coordination of the GPU among several users.

There is only one VRAM: ComfyUI generations (images, video, music) first
unload the language models from the GPU and then take all of it. With several
people connected two rules are needed:
  - requests to the language models can proceed together (shared access)
  - a generation waits for the requests in progress to finish and then works
    alone (exclusive access); generations queue up one after the other

Generations take precedence: as soon as one is waiting, new requests
to the language models wait until it has finished (otherwise it would never
start with many active chats).

A third, PREEMPTIBLE mode is for background GPU jobs of hours (a fine-tuning run, engine/domains/science/mlresearch/
training/lease_keeper.py): the lease blocks nobody, the chat requests keep running beside it. When a chat turn needs
the VRAM (its model is not loaded whole) or a generation takes the GPU, preempt_background asks every holder to give
the VRAM back (the run checkpoints and pauses) and waits at most the holder's own wait; the holder resumes by itself
later. While a lease is held, background_holders is not empty: other background GPU work waits (one GPU job at a time).
A lease names the GPUs its job uses (BackgroundLease.devices, nvidia-smi's indices; None = unknown, every GPU): a chat
turn whose model can load whole on a GPU no lease uses lets the job run on (FEAT-17, chat_priority.yield_background).

With engines.runtime_coordinator on (engine/llm/engines/coordinator.py) every model request taken through shared_use
is also counted per runtime (ollama, colibri, vllm, strata, rerank, helpers) and per model, so a runtime is never
unloaded or stopped under a running answer; off (runtime None) shared_use is shared() exactly.

The engine binds its coordinator to its event loop at the start (bind, engine/app/main.py): the helper workers driven
from threads or the loop (Granite-Docling, Parakeet, the saved voices...: engine/llm/residency/helper_gpu.py) reach it
through engine_coordinator().

A shared use is re-entrant within one flow: a shared use taken inside another of the same coordinator (the /v1 audio
endpoint's slot around a recognizer that takes its own, a media-studio voice around the saved-voice worker) does not
wait again, it is only counted (holds_shared: a context variable, copied into asyncio.to_thread and the tasks made meanwhile, valid only
while the outer use lasts). Waiting again would deadlock: a generation queued between the two waits for the outer use,
and the inner one waits for that generation.
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
import time
from contextlib import asynccontextmanager

from engine.llm.speeds.inference_metrics import note_wait

logger = logging.getLogger(__name__)

_ENGINE: "tuple[GpuCoordinator, asyncio.AbstractEventLoop] | None" = None
_HELD: contextvars.ContextVar = contextvars.ContextVar("carlegid_gpu_shared_use", default=None)   # [coordinator, live]


def holds_shared(gpu) -> bool:
    """This flow (task or thread) is inside a shared use of gpu now (the module docstring: re-entrant)."""
    held = _HELD.get()
    return held is not None and held[0] is gpu and held[1]


def engine_coordinator() -> "tuple[GpuCoordinator, asyncio.AbstractEventLoop] | None":
    """The engine's coordinator and its event loop while that loop runs; None without a running engine (a script)."""
    found = _ENGINE
    if found is None or found[1].is_closed() or not found[1].is_running():
        return None
    return found


# --------------------------------------------------------------------------- #
# Preemptible lease of a background GPU job
# --------------------------------------------------------------------------- #

class BackgroundLease:
    def __init__(self, holder: str, wait_s: float):
        self.holder = holder
        self.wait_s = max(0.0, float(wait_s))     # how long a preemption waits for this holder to give the VRAM back
        self.reason = ""
        self.devices: frozenset[int] | None = None   # the job's GPUs (nvidia-smi's indices); None = unknown: all
        self._requested = asyncio.Event()
        self._yielded = asyncio.Event()
        self._yielded.set()                       # not holding the VRAM until the holder says so (holding)

    @property
    def requested(self) -> bool:
        """A turn or a generation asked for the VRAM: the holder must pause."""
        return self._requested.is_set()

    def holding(self, value: bool) -> None:
        """Whether the holder's job has the VRAM now (False: paused or not started, a preemption returns at once)."""
        if value:
            self._yielded.clear()
        else:
            self._yielded.set()

    @property
    def holds_vram(self) -> bool:
        """The holder's job has the VRAM now (False: paused, or not started yet)."""
        return not self._yielded.is_set()

    def resume(self) -> None:
        """The holder takes the GPU again: the next preemption asks anew."""
        self.reason = ""
        self._requested.clear()

    async def preempt(self, reason: str) -> bool:
        """Asks the holder to pause; True once it has given way, False when its wait ran out."""
        if not self._requested.is_set():
            self.reason = reason
            self._requested.set()
        if self._yielded.is_set():
            return True
        try:
            await asyncio.wait_for(self._yielded.wait(), timeout=self.wait_s)
        except asyncio.TimeoutError:
            logger.warning("GPU: %s did not give the VRAM back within %.0f s (%s)", self.holder, self.wait_s, reason)
            return False
        return True


# --------------------------------------------------------------------------- #
# The coordinator
# --------------------------------------------------------------------------- #

class GpuCoordinator:
    def __init__(self):
        self._condition = asyncio.Condition()
        self._shared_users = 0            # requests to the language models in progress
        self._exclusive_active = False    # generation in progress
        self._exclusive_waiting = 0       # generations in the queue
        # Other LLM servers holding VRAM (e.g. the optional llama.cpp backend) free it before a generation
        self._release_hooks: list = []
        self._leases: dict[str, BackgroundLease] = {}      # preemptible background jobs by holder
        self.runtime = None               # the runtime coordinator (engines.runtime_coordinator): shared_use counts

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        """This is the engine's coordinator, on that event loop (engine_coordinator())."""
        global _ENGINE
        _ENGINE = (self, loop)

    def add_release_hook(self, hook) -> None:
        """Async callable run when a generation takes the GPU (after the requests in progress have finished)."""
        if hook not in self._release_hooks:
            self._release_hooks.append(hook)

    def remove_release_hook(self, hook) -> None:
        if hook in self._release_hooks:
            self._release_hooks.remove(hook)

    @property
    def generation_busy(self) -> bool:
        """True if a generation is in progress or queued (the chats will have to wait)."""
        return self._exclusive_active or self._exclusive_waiting > 0

    @property
    def queued_generations(self) -> int:
        return self._exclusive_waiting + (1 if self._exclusive_active else 0)

    @property
    def background_holders(self) -> list[str]:
        """The background GPU jobs holding a preemptible lease (paused or not)."""
        return sorted(self._leases)

    def state(self) -> dict:
        """Who holds the GPU now, read from memory (`carlegid monitor`): the language-model requests in progress, a
        generation running or waiting, every background lease (holding the VRAM or paused, asked to pause)."""
        return {"requests": self._shared_users, "generation_running": self._exclusive_active,
                "generations_waiting": self._exclusive_waiting,
                "background": [{"holder": lease.holder, "holding": lease.holds_vram, "asked_to_pause": lease.requested,
                                "reason": lease.reason} for lease in self._leases.values()]}

    def leases(self) -> list[BackgroundLease]:
        """The background leases now (the runtime coordinator pauses those holding VRAM before an engine starts)."""
        return list(self._leases.values())

    def leased_devices(self) -> frozenset[int] | None:
        """The GPUs the background jobs use; None when one of them does not say (then it may use every GPU)."""
        found: set[int] = set()
        for lease in self._leases.values():
            if lease.devices is None:
                return None
            found |= lease.devices
        return frozenset(found)

    @asynccontextmanager
    async def preemptible(self, holder: str, wait_s: float = 120.0):
        """A preemptible lease for a background GPU job: it blocks nobody; preempt_background asks it to pause."""
        lease = BackgroundLease(holder, wait_s)
        self._leases[holder] = lease
        try:
            yield lease
        finally:
            if self._leases.get(holder) is lease:
                del self._leases[holder]

    async def preempt_background(self, reason: str) -> bool:
        """Every background job gives the VRAM back (each waited for at most its own wait); True when all did."""
        leases = list(self._leases.values())
        if not leases:
            return True
        results = await asyncio.gather(*(lease.preempt(reason) for lease in leases))
        return all(results)

    @property
    def requests_in_progress(self) -> int:
        """Requests to the language models running now (shared use)."""
        return self._shared_users

    async def release_all(self) -> int:
        """
        Run every release hook (the other LLM servers free their VRAM): the path a generation takes. Returns how many
        hooks ran without error.
        """
        released = 0
        for hook in list(self._release_hooks):
            try:
                await hook()
                released += 1
            except Exception as exc:                 # a failed release must not block the caller
                logger.warning("GPU release hook failed: %s", exc)
        return released

    @asynccontextmanager
    async def shared(self):
        """Shared use: a request to a language model (its wait counts as the call's queue time: inference_metrics).
        Inside a shared use of this flow it does not wait (the module docstring), it is counted all the same: a task
        made meanwhile may outlive the outer use."""
        began = time.perf_counter()
        nested = holds_shared(self)
        async with self._condition:
            if not nested:
                await self._condition.wait_for(lambda: not self._exclusive_active and self._exclusive_waiting == 0)
            self._shared_users += 1
        if not nested:
            note_wait(time.perf_counter() - began)
        held = [self, True]
        token = _HELD.set(held)
        try:
            yield
        finally:
            held[1] = False                      # a task made meanwhile that outlives the use waits as usual
            try:
                _HELD.reset(token)
            except ValueError:                   # left in another context: its mark is dead already
                pass
            async with self._condition:
                self._shared_users -= 1
                self._condition.notify_all()

    @asynccontextmanager
    async def exclusive(self):
        """Exclusive use: a ComfyUI generation."""
        async with self._condition:
            self._exclusive_waiting += 1
            try:
                await self._condition.wait_for(lambda: not self._exclusive_active and self._shared_users == 0)
            except BaseException:
                # Cancelled while queued: the requests it was holding back must be woken up (they wait for
                # _exclusive_waiting == 0 and nobody else may notify them)
                self._exclusive_waiting -= 1
                self._condition.notify_all()
                raise
            self._exclusive_waiting -= 1
            self._exclusive_active = True
        try:
            await self.preempt_background("a generation needs the whole GPU")
            await self.release_all()
            yield
        finally:
            async with self._condition:
                self._exclusive_active = False
                self._condition.notify_all()


def shared_use(gpu, runtime: str, model: str = ""):
    """gpu.shared(), counted for `runtime` and `model` when the runtime coordinator is attached (module docstring).
    A stand-in GPU of the tests (no runtime attribute of its own) is gpu.shared() as before."""
    found = getattr(gpu, "__dict__", None)
    coordinator = found.get("runtime") if found else None
    if coordinator is None:
        return gpu.shared()
    return coordinator.request(runtime, model, gpu.shared())
