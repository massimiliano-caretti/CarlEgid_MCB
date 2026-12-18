"""
Native suspend and wake (RT-8, engines.native_suspend, off by default; with engines.runtime_coordinator on). Off:
nothing of this module is imported, the lifecycle, the coordinator and llama-server's command line are as before.

The engines can give the GPU back without stopping (suspend_adapters.py, each engine's capability table):
llama-server sleeps by itself after --sleep-idle-seconds, vLLM sleeps on POST /sleep (its weights to RAM) and wakes on
POST /wake_up, Strata unloads on POST /unload; each reloads by itself (llama-server, Strata) or on request (vLLM). When
CarlEgid must give the GPU back (the coordinator's make_room, a release, llama-server's idle stop), the coordinator
picks, per engine and model, the cheapest action its adapter declares:

  suspend   now: the suspend measured (0 for a llama-server already asleep)   later: its wake measured
  unload    now: the unload measured                                          later: its reload measured
  stop      now: the stop measured                                            later: RT-5's measured cold start

An action whose numbers are not ALL measured is never chosen over what CarlEgid did before (Strata unloads, the
others stop), and that one is also kept when its own cost is not known: nothing is assumed to cost 0. Another action
replaces it only when it is clearly cheaper (MARGIN and MARGIN_S). It acts only when no request runs (the
coordinator's count; llama.cpp's own), and a suspend counts only once the process's own GPU memory is measured down
to its residue (nvidia-smi, per process; not measurable = stopped as before); a suspend that still leaves too little
for the next model is stopped after all (escalate) and remembered (short_mb). vLLM must also fit its weights in the
free RAM (MemAvailable). Every action and every wake is timed into suspend_costs.py, so the choice follows what
happened on this machine.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from typing import Any, Awaitable, Callable

from engine.llm.engines import LLAMACPP, STRATA, VLLM
from engine.llm.engines import suspend_adapters as sa
from engine.llm.engines.suspend_costs import Costs, costs_in

logger = logging.getLogger(__name__)

MARGIN, MARGIN_S = 0.10, 0.5           # another action: at least 10% and 0.5 s cheaper than the action of before
RESIDUAL_MAX_MB = 1024                 # a suspended process holding more than this on the GPU did not suspend
RAM_RESERVE_MB = 4096                  # vLLM's sleep moves its weights to RAM: they and this much must be free
WAKE_POLL_S = 0.25                     # an automatic wake (llama-server, Strata) polled this often
WAKE_MAX_S = 600.0                     # ... at most this long
GRACE_S = 30.0                         # llama-server: its own sleep awaited this long past the idle limit
ASLEEP_MAX_S = 3600.0                  # llama-server kept asleep at most this long, then stopped as before
NOT_KNOWN = "its measured cost is not known yet"

Vram = Callable[[], Awaitable[dict[int, int] | None]]


async def vram_by_pid() -> dict[int, int] | None:
    """MB of GPU memory per process (nvidia-smi); None when it cannot be read."""
    from engine.core.platform.os_support import nvidia_smi
    from engine.core.platform.probes import run_quick
    from engine.llm.residency.contention import NVIDIA_TIMEOUT_S, parse_compute_apps

    try:
        code, text = await run_quick([nvidia_smi(), "--query-compute-apps=pid,process_name,used_memory",
                                      "--format=csv,noheader,nounits"], timeout=NVIDIA_TIMEOUT_S)
    except Exception as exc:
        logger.debug("GPU memory per process not read: %s", exc)
        return None
    return {program.pid: program.used_mb for program in parse_compute_apps(text)} if code == 0 else None


def mem_available_mb() -> int | None:
    from engine.llm.residency.contention import read_meminfo

    found = read_meminfo()
    return int(found[1]) if found else None


@dataclass
class Choice:
    engine: str
    model: str
    action: str
    reason: str
    today: str
    totals: dict[str, float | None] = field(default_factory=dict)    # each action's now + later (None: not known)
    excluded: dict[str, str] = field(default_factory=dict)            # an action left out, and why

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class Chooser:
    """The cost model (module docstring), shared by the coordinator's side and the llama.cpp backend's."""

    def __init__(self, costs: Costs, memory: Callable[[], int | None] = mem_available_mb):
        self.costs, self._memory = costs, memory
        self.decisions: deque = deque(maxlen=20)

    def total(self, engine: str, model: str, action: str, asleep: bool = False) -> float | None:
        median = self.costs.median
        if action == sa.SUSPEND:
            now, later = (0.0 if asleep else median(engine, model, "suspend_s")), median(engine, model, "wake_suspend_s")
        elif action == sa.UNLOAD:
            now, later = median(engine, model, "unload_s"), median(engine, model, "wake_unload_s")
        else:
            now, later = median(engine, model, "stop_s"), self.costs.cold(engine, model)
        return None if now is None or later is None else round(now + later, 3)

    def choose(self, engine: str, model: str, *, asleep: bool = False, need_mb: int = 0, weights_mb: int = 0,
               busy: int = 0) -> Choice:
        found = sa.native(engine)
        today, options = found.today, found.actions()
        totals = {action: self.total(engine, model, action, asleep) for action in options}
        excluded: dict[str, str] = {}
        if sa.SUSPEND in options:
            short = self.costs.samples(engine, model, "short_mb")
            if found.self_timed and not asleep:
                excluded[sa.SUSPEND] = "it suspends only by its own idle timer, and it is not asleep"
            elif need_mb and short and need_mb >= min(short):
                excluded[sa.SUSPEND] = f"its suspend left too little GPU memory for {int(min(short))} MB before"
            elif engine == VLLM:
                free = self._memory()
                if free is None or free < weights_mb + RAM_RESERVE_MB:
                    excluded[sa.SUSPEND] = f"not enough free RAM for its weights ({free} MB free, " \
                                           f"{weights_mb + RAM_RESERVE_MB} MB needed)"
        if busy:
            reason, best = f"{today} as before: {busy} request(s) running", today
        elif totals.get(today) is None:
            reason, best = f"{today} as before: {NOT_KNOWN}", today
        else:
            best = today
            for action in options:
                cost = totals.get(action)
                if action == today or action in excluded or cost is None:
                    continue
                if cost <= totals[best] * (1 - MARGIN) and totals[best] - cost >= MARGIN_S:
                    best = action
            reason = f"{best}: {totals[best]:.1f} s with its way back" + \
                ("" if best == today else f", {today} {totals[today]:.1f} s")
        choice = Choice(engine, model, best, reason, today, totals, excluded)
        self.decisions.append({"at": round(time.time(), 1), **choice.to_dict()})
        return choice


# --------------------------------------------------------------------------- #
# colibrì / vLLM / Strata: the coordinator's side (lifecycle.suspender)
# --------------------------------------------------------------------------- #

class NativeSuspend:
    def __init__(self, lifecycle: Any, coordinator: Any = None, *, costs: Costs | None = None,
                 http: sa.Http | None = None, vram: Vram = vram_by_pid,
                 memory: Callable[[], int | None] = mem_available_mb):
        self.life, self.coordinator = lifecycle, coordinator
        self.costs = costs or costs_in(lifecycle.folder)
        self.chooser = Chooser(self.costs, memory)
        self.adapters: dict[str, sa.Adapter] = {LLAMACPP: sa.LlamaServer(http), VLLM: sa.Vllm(http),
                                                STRATA: sa.Strata(http, lifecycle.probe)}
        self._vram = vram
        self.suspended: set[str] = set()            # the engines suspended natively now (escalate)
        self.need_mb = 0                            # the need of the make_room running now (0: none)
        self._tasks: set[asyncio.Task] = set()

    # ------------------------------------------------------------------ the start (lifecycle.plan / _spawned)
    def start_args(self, engine: str, argv: list[str]) -> list[str]:
        adapter = self.adapters.get(engine)
        return adapter.start_args(argv) if adapter is not None else argv

    def spawn_env(self, engine: str) -> dict[str, Any]:
        """host.spawn's extra keyword ({} = the call as before)."""
        adapter = self.adapters.get(engine)
        env = adapter.start_env() if adapter is not None else {}
        return {"env": env} if env else {}

    # ------------------------------------------------------------------ release (lifecycle._release)
    async def release(self, life: Any, owned: Any, drain: bool = True, force: str = "") -> Any:
        """The GPU given back by the cheapest action (module docstring); force: RT-10's measure of one action."""
        from engine.llm.engines.lifecycle import Outcome
        from engine.llm.engines.need import path_mb

        engine, model = owned.engine, owned.model_id
        if engine in life.released:
            return Outcome(True, engine)
        wait = float(getattr(life._engines_settings(), "stop_timeout_s", 20) or 20) if drain else 0.0
        if self.coordinator is not None:              # its requests waited for (never cut), else nothing is done
            problem = await self.coordinator.drain(engine, wait_s=wait)
            if problem:
                return Outcome(False, engine, f"{problem}: nothing released")
        weights = path_mb(owned.model_path) if engine == VLLM else 0
        choice = self.chooser.choose(engine, model, need_mb=self.need_mb, weights_mb=weights)
        action, began = force or choice.action, life._clock()
        if action == sa.SUSPEND and engine in self.adapters:
            answer = await self.adapters[engine].suspend(owned.url, life._key(engine), wait)
            if answer == sa.SUSPENDED and await self._released(owned, model):
                self.costs.record(engine, model, "suspend_s", life._clock() - began)
                life.released.add(engine)
                self.suspended.add(engine)
                logger.info("%s (pid %s) suspended: its GPU memory is free, the process keeps running", engine,
                            owned.pid)
                return Outcome(True, engine)
            logger.info("%s (pid %s) did not suspend (%s): stopped", engine, owned.pid,
                        answer if answer != sa.SUSPENDED else "its GPU memory stayed")
            began = life._clock()
        elif action == sa.UNLOAD:
            outcome = await life._release_today(owned, drain)          # Strata's POST /unload, as before
            if outcome.ok:
                self.costs.record(engine, model, "unload_s" if engine in life.released else "stop_s",
                                  life._clock() - began)
            return outcome
        outcome = await life._stop(owned)
        if outcome.ok:
            self.costs.record(engine, model, "stop_s", life._clock() - began)
        return outcome

    async def _released(self, owned: Any, model: str) -> bool:
        """The suspended process's own GPU memory (and its children's) measured down to its residue."""
        identity = self.life.identity
        pids = identity.family(owned.pid) if identity is not None else {owned.pid}
        used = await self._vram()
        if used is None:
            return False                              # not measurable: never assumed released
        held = sum(used.get(pid, 0) for pid in pids)
        self.costs.record(owned.engine, model, "residual_mb", held)
        return held <= RESIDUAL_MAX_MB

    # ------------------------------------------------------------------ back (lifecycle._ready)
    async def ready(self, life: Any, engine: str, url: str, model_id: str) -> Any:
        """A running server that serves the model: as before, unless its model is off the GPU (a Strata unloaded, a
        vLLM asleep): the GPU is made free first, then vLLM is woken (timed), Strata's reload at the next request is
        timed (polled)."""
        from engine.llm.engines.lifecycle import Outcome

        key, adapter = life._key(engine), self.adapters.get(engine)
        if engine == STRATA:
            ours = engine in life.released
            cold = ours or await life.probe.loaded(url, key) is False
            if cold:
                problem = await life._free_gpu(engine, life.plan(engine, model_id))
                if problem:
                    return Outcome(False, engine, problem)
                life.released.discard(engine)
                self.suspended.discard(engine)
                if ours:
                    self._watch_wake(engine, model_id, url, key, "wake_unload_s")
            return Outcome(True, engine, model_id=model_id, cold=cold)
        owned = life.owned(engine) if engine == VLLM else None
        if owned is None or not (engine in life.released or await adapter.asleep(url, key) is True):
            return Outcome(True, engine, model_id=model_id)
        problem = await life._free_gpu(engine, life.plan(engine, model_id))
        if problem:
            return Outcome(False, engine, problem)
        began = life._clock()
        problem = await adapter.resume(url, key, float(getattr(life._engines_settings(), "start_timeout_s", 600)
                                                       or 600))
        if not problem:
            self.costs.record(engine, owned.model_id, "wake_suspend_s", life._clock() - began)
            life.released.discard(engine)
            self.suspended.discard(engine)
            if self.coordinator is not None:
                self.coordinator.states.observe(engine, "ready", "woken (POST /wake_up)", model=owned.model_id)
            return Outcome(True, engine, model_id=model_id)
        logger.warning("%s (pid %s) did not wake (%s): stopped and started again", engine, owned.pid, problem)
        stopped = await life._stop(owned)
        return await life._ensure(engine, model_id) if stopped.ok else stopped

    def _watch_wake(self, engine: str, model: str, url: str, key: str, kind: str) -> None:
        """An automatic reload (the next request loads the model) timed from here until the engine reports it."""
        adapter, life = self.adapters[engine], self.life

        async def watch() -> None:
            began = life._clock()
            while life._clock() - began < WAKE_MAX_S:
                await life._sleep(WAKE_POLL_S)
                if await adapter.asleep(url, key) is False:
                    self.costs.record(engine, model, kind, life._clock() - began)
                    return
        task = asyncio.get_running_loop().create_task(watch())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def settled(self) -> None:
        """Every wake still watched has ended (tests, shutdown)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    # ------------------------------------------------------------------ the coordinator's make_room
    async def left_asleep(self, backend: Any) -> bool:
        """CarlEgid's llama-server asleep (its own timer): left running when that is the cheapest way, its GPU
        memory measured free; else False (stopped as before)."""
        server = getattr(backend, "_server", None)
        if server is None or getattr(backend, "_active", 0):
            return False
        adapter = self.adapters[LLAMACPP]
        if not getattr(server, "asleep", False) and await adapter.asleep(server.base_url) is not True:
            return False
        choice = self.chooser.choose(LLAMACPP, server.model, asleep=True, need_mb=self.need_mb)
        if choice.action != sa.SUSPEND:
            return False
        server.asleep = await _confirmed(self._vram, self.costs, server)
        return server.asleep

    async def escalate(self, coordinator: Any, target: str, need: Any, holders: list, own_ollama: list[str],
                       free0: Any, released: list[str], outcome: Any) -> Any:
        """After make_room's confirmation: when the GPU was not given back although every holder was released, the ones
        only suspended are stopped (as before RT-8) and the release confirmed again; their short need remembered."""
        self.need_mb = 0
        if outcome.ok:
            return outcome
        life, stopped = self.life, False
        for holder in holders:
            if holder.kind == "server" and holder.runtime in self.suspended:
                owned = life.owned(holder.runtime)
                self.costs.record(holder.runtime, holder.model, "short_mb", outcome.need_mb)
                self.suspended.discard(holder.runtime)
                if owned is not None and (await life._stop(owned)).ok:
                    stopped = True
            elif holder.kind == "llamacpp" and getattr(getattr(holder.handle, "_server", None), "asleep", False):
                self.costs.record(LLAMACPP, holder.model, "short_mb", outcome.need_mb)
                await holder.handle.yield_to_chat("\x00engine-selector", 0.0)
                stopped = stopped or getattr(holder.handle, "_server", None) is None
        if not stopped:
            return outcome
        logger.info("A suspended engine left too little GPU memory for %s: stopped", target)
        return await coordinator._confirm(target, need, holders, own_ollama, free0, released)

    def snapshot(self) -> dict[str, Any]:
        return {"table": sa.table(), "costs": self.costs.snapshot(), "suspended": sorted(self.suspended),
                "decisions": list(self.chooser.decisions)[-5:]}

    # ------------------------------------------------------------------ RT-10's measure
    async def measure(self, engine: str) -> dict[str, Any]:
        """One suspend (or Strata's unload) and its way back on the running server CarlEgid started, timed and
        recorded (RT-10, with the owner's GPU go: it moves a real model; no model request is made: vLLM's wake is
        its POST /wake_up, Strata's reload and llama-server's wake are timed at the next real request)."""
        life = self.life
        if engine not in (VLLM, STRATA):
            return {"engine": engine, "measured": False, "reason": "no native suspend of its own to measure here"}
        owned = life.owned(engine)
        if owned is None:
            return {"engine": engine, "measured": False, "reason": "not started by CarlEgid"}
        action = sa.SUSPEND if sa.native(engine).suspend and not sa.native(engine).self_timed else sa.UNLOAD
        async with life._lock:
            released = await self.release(life, owned, force=action)
            back = await self.ready(life, engine, owned.url, owned.model_id) if released.ok else released
        return {"engine": engine, "measured": released.ok and back.ok, "action": action,
                "released": released.to_dict(), "back": back.to_dict(),
                "costs": self.costs.snapshot().get(f"{engine}|{owned.model_id}", {})}


async def _confirmed(vram: Vram, costs: Costs, server: Any) -> bool:
    used = await vram()
    if used is None:
        return False
    held = int(used.get(int(getattr(server, "pid", 0) or 0), 0))
    costs.record(LLAMACPP, server.model, "residual_mb", held)
    return held <= RESIDUAL_MAX_MB


# --------------------------------------------------------------------------- #
# llama.cpp: the backend's side (backend.native_sleep, memory_reuse.attach)
# --------------------------------------------------------------------------- #

class LlamaSleep:
    def __init__(self, costs: Costs, *, http: sa.Http | None = None, vram: Vram = vram_by_pid,
                 clock: Callable[[], float] = time.monotonic, wall: Callable[[], float] = time.time,
                 sleep: Callable = asyncio.sleep):
        self.costs, self.chooser = costs, Chooser(costs)
        self.adapter = sa.LlamaServer(http)
        self._vram, self._clock, self._wall, self._sleep = vram, clock, wall, sleep
        self._tasks: set[asyncio.Task] = set()

    def start_args(self, backend: Any, features: Any, model: str, extra_args: list[str] | None = None) -> list[str]:
        """--sleep-idle-seconds <the server's idle stop> when the build lists it (none when the user set it)."""
        if sa.LLAMA_SLEEP_FLAG in (extra_args or []):
            return []
        configured = float(getattr(backend._settings, "idle_timeout_s", 600) or 0)
        policy = getattr(backend, "keep_alive_policy", None)
        idle = policy.idle_s(model, configured, None) if policy is not None and configured else configured
        return sa.LlamaServer.sleep_args(features, idle)

    async def at_idle(self, backend: Any, server: Any) -> bool:
        """The idle limit passed: True = left asleep (no VRAM held, cheaper than a stop and a cold start), False =
        stopped as before."""
        if not getattr(server, "sleep_s", 0) or getattr(backend, "_active", 0):
            return False
        asleep = bool(getattr(server, "asleep", False)) or await self.adapter.asleep(server.base_url) is True
        if asleep and not getattr(server, "asleep_since", 0):
            server.asleep_since = self._wall()
        choice = self.chooser.choose(LLAMACPP, server.model, asleep=True)
        if choice.action != sa.SUSPEND:
            server.asleep = asleep                       # its KV is gone: no slot to keep (slot_keep.py)
            return False
        if not asleep:                                   # its own timer: awaited a little past the idle limit
            return self._wall() - float(getattr(backend, "_last_used", 0) or 0) < float(server.sleep_s) + GRACE_S
        if self._wall() - float(server.asleep_since) > ASLEEP_MAX_S:
            return False
        if not getattr(server, "asleep", False):
            server.asleep = await _confirmed(self._vram, self.costs, server)
        return bool(server.asleep)

    def note_request(self, backend: Any, server: Any) -> None:
        """A request goes to the server (called before the backend notes the use): one that may be asleep is woken
        by it, and its wake is timed."""
        if server is None or not getattr(server, "sleep_s", 0):
            return
        maybe = getattr(server, "asleep", False) or \
            self._wall() - float(getattr(backend, "_last_used", 0) or 0) >= float(server.sleep_s)
        server.asleep, server.asleep_since = False, 0
        if maybe:
            task = asyncio.get_running_loop().create_task(self._time_wake(server))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def _time_wake(self, server: Any) -> None:
        began = self._clock()
        if await self.adapter.asleep(server.base_url) is not True:
            return                                       # it was awake: nothing to time
        while self._clock() - began < WAKE_MAX_S:
            await self._sleep(WAKE_POLL_S)
            if await self.adapter.asleep(server.base_url) is False:
                self.costs.record(LLAMACPP, server.model, "wake_suspend_s", self._clock() - began)
                return

    def stopped(self, model: str, seconds: float) -> None:
        self.costs.record(LLAMACPP, model, "stop_s", seconds)

    async def settled(self) -> None:
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)


# --------------------------------------------------------------------------- #
# Wiring
# --------------------------------------------------------------------------- #

def attach(coordinator: Any) -> NativeSuspend:
    """The coordinator's native choice in place (coordinator.attach, engines.native_suspend on)."""
    found = NativeSuspend(coordinator.lifecycle, coordinator)
    coordinator.suspend = coordinator.lifecycle.suspender = found
    return found


def detach(coordinator: Any) -> None:
    if getattr(coordinator.lifecycle, "suspender", None) is coordinator.suspend:
        coordinator.lifecycle.suspender = None
    coordinator.suspend = None


def attach_backend(backend: Any, data_dir: Any) -> LlamaSleep:
    """The llama.cpp backend's side (memory_reuse.attach at the engine's start)."""
    from pathlib import Path

    backend.native_sleep = LlamaSleep(costs_in(Path(data_dir) / "engines"))
    return backend.native_sleep


__all__ = ["Choice", "Chooser", "LlamaSleep", "NativeSuspend", "attach", "attach_backend", "detach", "mem_available_mb",
           "vram_by_pid"]
