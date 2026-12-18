"""
One runtime coordinator for every engine (RT-2; engines.runtime_coordinator, off by default: with it off nothing of
this module is imported and lifecycle.py / routing.py work exactly as before).

Its runtimes: Ollama, llama.cpp, colibrì, vLLM, Strata and the secondary GPU workers (embedding and side-call models,
the reranker, the Docling / Parakeet helpers, background jobs), each with a state and declared capabilities
(runtime_states.py): nothing is asked of a runtime that it does not declare.

  requests      every model request taken through gpu_coordinator.shared_use (Ollama's chat, generate and embed,
                colibrì / vLLM / Strata's requests, the reranker, the helpers) is counted per runtime and per model
                for as long as it runs, its stream included (request()); llama.cpp's own count is its backend's
  turns         the turn's engine is reserved from its routing to its end (the planner's turn_closed), tools included
  make_room     before a start (lifecycle._free_gpu) and when a turn leaves colibrì / vLLM / Strata for Ollama or
                llama.cpp (handover.py): one protocol both ways. The runtimes holding the GPU are listed; one reserved
                by another running turn is never moved (at once: "not released"), one answering a request is DRAINED
                first (waited for until engines.stop_timeout_s, never cut); only then is anything released, each by
                its capability (a Strata unloads, colibrì / vLLM / llama-server stop, CarlEgid's own Ollama models
                unload, idle helpers stop, a background job pauses); the release counts once the runtime confirms it
                (the process gone, Ollama's report clean, the helper gone) AND the measured free VRAM is steady and
                at least the next model's need (Need: its weights, capped by what CarlEgid could free when the engine
                can offload; vLLM's gpu_memory_utilization x the card, strictly, since it fails to start with less).
                Not released: which runtime held what and why; the caller re-plans, never starts or loads anyway
  rollback      the engine each model was last served by is kept (note_served): a new engine that fails before
                serving gives the turn back to it (handover.rollback)

Only memory is read on the turn's common path; Ollama's report and nvidia-smi only when something must be released.
"""

from __future__ import annotations

import logging
import os
import sys
import time
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any

from engine.llm.engines import LABELS, LLAMACPP, OLLAMA, SERVERS, VLLM
from engine.llm.engines import runtime_states as rs
if TYPE_CHECKING:
    from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

MB = 1024 * 1024
POLL_S = 0.5
CONFIRM_WAIT_S = 20.0                  # the runtimes and the VRAM confirm a release within this
SETTLE_MB = 64                         # two free-VRAM readings this close: the memory stopped coming back
MARGIN_MB, MARGIN_SHARE = 512, 0.1     # what may still be settling of what CarlEgid released (gpu_release.py)
TURN_MAX_S = 6 * 3600.0                # a reservation whose turn never closed (a crash) is dropped after this
CALIBRATION_LEASE = "engine calibration"   # calibration.LEASE: the caller's own lease, never paused for itself
LOCAL = (OLLAMA, LLAMACPP)
ORDER = ("llamacpp", "helpers", "server", "hook", "lease", "ollama")
HOOKS = (("reranker_server", rs.RERANK), ("activation_steering", "steering"))   # release hooks the coordinator calls
SELECTOR_MARK = "\x00engine-selector"  # yield_to_chat's model: an idle llama-server of any model stops


@dataclass
class Need:
    """What the next model needs free on the GPU: its weights (MB), or a share of the card (vLLM)."""
    weights_mb: int = 0
    card_share: float = 0.0

    def mb(self, total_mb: int) -> int:
        return max(int(self.weights_mb), int(self.card_share * total_mb) if total_mb else 0)


@dataclass
class Release:
    ok: bool
    target: str
    released: list[str] = field(default_factory=list)     # the runtimes that gave the GPU back
    held: list[str] = field(default_factory=list)         # the runtimes that did not (busy, a turn's, refused)
    reason: str = ""
    free_mb: int | None = None
    need_mb: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class _Holder:
    runtime: str                       # the state machine's name (an engine, rerank, helpers, background ...)
    kind: str                          # server | llamacpp | ollama | helpers | hook | lease
    model: str = ""
    handle: Any = None                 # Owned / the hook / the lease
    vram_mb: int = 0                   # what it holds when known (0 = not known)


class _Counted:
    """RuntimeCoordinator.request as a plain async context (a generator-based one costs ~3 us more per request)."""
    __slots__ = ("owner", "runtime", "model", "inner")

    def __init__(self, owner: "RuntimeCoordinator", runtime: str, model: str, inner: Any):
        self.owner, self.runtime, self.model, self.inner = owner, runtime, model, inner

    async def __aenter__(self) -> None:
        await self.inner.__aenter__()
        self.owner._enter(self.runtime, self.model)

    async def __aexit__(self, *exc: Any) -> Any:
        self.owner._leave(self.runtime, self.model)
        return await self.inner.__aexit__(*exc)


def _variants(name: str) -> set[str]:
    from engine.llm.engines.ollama_owners import variants

    return variants(name)


class RuntimeCoordinator:
    def __init__(self, lifecycle: Any, services: ModelAccess | None = None, *, wall=time.time):
        self.lifecycle, self._services, self._wall = lifecycle, services, wall
        self.states = rs.StateMachine(clock=wall)
        self.requests: dict[str, int] = {}                    # runtime -> requests running
        self._models: dict[tuple[str, str], int] = {}         # (runtime, model) -> requests running
        self._turns: dict[object, tuple[str, str, float]] = {}   # turn -> (engine, model, reserved at)
        self._served: dict[str, tuple[str, str]] = {}         # model -> (engine, target) it was last served by
        self.last: Release | None = None
        self._errors: list[str] = []                         # the Ollama unloads that raised in this make_room

    # ------------------------------------------------------------------ attach
    @property
    def _sleep(self):
        return self.lifecycle._sleep

    @property
    def _clock(self):
        return self.lifecycle._clock

    def _gpu_coordinator(self) -> Any:
        return getattr(getattr(self.lifecycle, "_ollama", None), "gpu", None)

    def attach(self) -> "RuntimeCoordinator":
        """Its hooks in place: the lifecycle asks it, the GPU coordinator counts for it, the planner tells it the turns
        that end."""
        self.lifecycle.coordinator = self
        gpu = self._gpu_coordinator()
        if gpu is not None and hasattr(gpu, "__dict__"):
            gpu.runtime = self
        planner = getattr(self._services, "memory_planner", None)
        if planner is not None:
            try:
                planner.runtime_turns = self
            except AttributeError:                      # a read-only stand-in: no turn reservations
                pass
        return self

    def detach(self) -> None:
        """engines.runtime_coordinator switched off: every hook back as before."""
        if getattr(self.lifecycle, "coordinator", None) is self:
            self.lifecycle.coordinator = None
        gpu = self._gpu_coordinator()
        if gpu is not None and getattr(gpu, "__dict__", {}).get("runtime") is self:
            gpu.runtime = None
        planner = getattr(self._services, "memory_planner", None)
        if getattr(planner, "runtime_turns", None) is self:
            planner.runtime_turns = None

    def _stop_timeout(self) -> float:
        return float(getattr(self.lifecycle._engines_settings(), "stop_timeout_s", 20) or 20)

    # ------------------------------------------------------------------ requests
    def request(self, runtime: str, model: str, inner: Any) -> "_Counted":
        """One model request of `runtime`, counted while it runs (its stream included) inside `inner` (the GPU
        coordinator's shared use: a queued generation is waited for first)."""
        return _Counted(self, runtime, model, inner)

    def _enter(self, runtime: str, model: str) -> None:
        self.requests[runtime] = self.requests.get(runtime, 0) + 1
        key = (runtime, model)
        self._models[key] = self._models.get(key, 0) + 1
        if self.states.state(runtime) != rs.DRAINING:
            self.states.observe(runtime, rs.BUSY, model=model or None)

    def _leave(self, runtime: str, model: str) -> None:
        left = max(0, self.requests.get(runtime, 0) - 1)
        self.requests[runtime] = left
        key = (runtime, model)
        count = self._models.get(key, 0) - 1
        if count > 0:
            self._models[key] = count
        else:
            self._models.pop(key, None)
        if not left and self.states.state(runtime) == rs.BUSY:
            self.states.observe(runtime, rs.READY)

    def active(self, runtime: str, model: str = "") -> int:
        """The requests `runtime` answers now (of `model` only, when given)."""
        if runtime == LLAMACPP:
            return int(getattr(self._llamacpp(), "_active", 0) or 0)
        if not model:
            return self.requests.get(runtime, 0)
        names = _variants(model)
        return sum(count for (name, of), count in self._models.items() if name == runtime and _variants(of) & names)

    # ------------------------------------------------------------------ turns
    @staticmethod
    def _current_turn() -> object | None:
        from engine.llm.context.turn_context_pin import current_turn

        return current_turn()

    def reserve(self, engine: str, model: str) -> bool:
        """The running turn uses `engine` for `model` until it ends (False outside a known turn)."""
        turn = self._current_turn()
        if turn is None:
            return False
        self._turns[turn] = (engine, model, self._wall())
        return True

    def turn_closed(self, turn_id: object | None) -> None:
        self._turns.pop(turn_id, None)

    def reserved_by_others(self, runtime: str, model: str = "") -> int:
        """The running turns other than this task's that reserved `runtime` (for `model`, when given)."""
        me, now = self._current_turn(), self._wall()
        for turn in [turn for turn, (_, _, at) in self._turns.items() if now - at > TURN_MAX_S]:
            self._turns.pop(turn, None)
        names = _variants(model) if model else set()
        found = sum(1 for turn, (engine, of, _) in self._turns.items()
                    if turn != me and engine == runtime and (not names or _variants(of) & names))
        if runtime == LLAMACPP:                         # the backend's own hold: a running turn used its server
            backend = self._llamacpp()
            used = set(getattr(backend, "_turns_used", ()) or ()) - {me}
            found += len(used) if getattr(backend, "held", False) else 0
        return found

    # ------------------------------------------------------------------ drain
    _label = staticmethod(lambda runtime: LABELS.get(runtime, runtime))
    async def drain(self, runtime: str, model: str = "", wait_s: float | None = None, deadline: float | None = None
                    ) -> str:
        """"" once `runtime` (its `model`) answers nothing and no other running turn holds it; else why not. A turn
        is never waited for (it may last minutes); requests are, until the deadline."""
        turns = self.reserved_by_others(runtime, model)
        if turns:
            return f"{self._label(runtime)} is in use by {turns} running turn{'s' if turns > 1 else ''}"
        if not self.active(runtime, model):
            return ""
        if deadline is None:
            deadline = self._clock() + (self._stop_timeout() if wait_s is None else wait_s)
        self.states.observe(runtime, rs.DRAINING, "waiting for its requests to end")
        while self.active(runtime, model) and self._clock() < deadline:
            await self._sleep(POLL_S)
        running = self.active(runtime, model)
        if running:
            self.states.observe(runtime, rs.BUSY, "its requests did not end in time")
            return f"{self._label(runtime)} is answering {running} request{'s' if running > 1 else ''}"
        return ""

    # ------------------------------------------------------------------ holders
    def _llamacpp(self) -> Any:
        return self.lifecycle._llamacpp()

    async def _ollama_entries(self) -> list[dict] | None:
        reader = getattr(self.lifecycle._ollama, "loaded_models", None)
        if reader is None:
            return None
        try:
            return await reader(max_age=0)
        except Exception as exc:                     # Ollama down: nothing of it on the GPU
            logger.debug("Ollama's models not read: %s", exc)
            return None

    async def _holders(self, target: str) -> tuple[list[_Holder], str]:
        """The runtimes holding the GPU that must leave for `target`, or why the GPU is not CarlEgid's to free."""
        life, holders = self.lifecycle, []
        for engine in SERVERS:
            owned = life.owned(engine) if engine != target and engine not in life.released else None
            if owned is not None:
                holders.append(_Holder(engine, "server", owned.model_id, owned))
        if target in LOCAL:                          # Ollama / llama.cpp share the card with what is left, as today
            return holders, ""
        from engine.llm.engines.ollama_owners import classify

        entries = await self._ollama_entries()
        found = classify(life._ollama, entries)
        if found.foreign:
            return holders, found.reason()
        sizes = {str(entry.get("name") or entry.get("model") or ""): int(entry.get("size_vram") or 0)
                 for entry in entries or []}
        holders += [_Holder(OLLAMA, "ollama", name, vram_mb=sizes.get(name, 0) // MB) for name in found.own
                    if sizes.get(name, 0) > 0]
        backend = self._llamacpp()
        if backend is not None and getattr(backend, "_server", None) is not None:
            holder = backend.gpu_holder() if callable(getattr(backend, "gpu_holder", None)) else None
            holders.append(_Holder(LLAMACPP, "llamacpp", getattr(backend._server, "model", ""), backend,
                                   int(holder[1]) if holder else 0))
        helpers = sys.modules.get("engine.llm.residency.helper_gpu")      # loaded at a helper's first request
        if helpers is not None and helpers.holding():
            holders.append(_Holder(rs.HELPERS, "helpers", ", ".join(helpers.holding()), helpers))
        gpu = self._gpu_coordinator()
        for hook in list(getattr(gpu, "_release_hooks", ()) or ()):     # the GPU workers holding VRAM now
            owner = getattr(hook, "__self__", None)
            module = type(owner).__module__ if owner is not None else ""
            name = next((runtime for part, runtime in HOOKS if part in module), "")
            if name:                                 # llama-server and the helpers are above; an unknown hook is left
                holders.append(_Holder(name, "hook", handle=hook))
        for lease in (gpu.leases() if callable(getattr(gpu, "leases", None)) else []):
            if lease.holder != CALIBRATION_LEASE and lease.holds_vram:
                holders.append(_Holder(rs.BACKGROUND, "lease", lease.holder, lease))
        return holders, ""

    def _busy_counter(self, holder: _Holder) -> tuple[str, str]:
        """(runtime, model) whose requests are drained for `holder`."""
        if holder.kind == "ollama":
            return OLLAMA, holder.model
        if holder.kind == "helpers":
            return rs.HELPERS, ""
        return holder.runtime, ""

    # ------------------------------------------------------------------ make room
    async def make_room(self, target: str, need: Need | None = None, drain_s: float | None = None) -> Release:
        """The GPU given to `target` (module docstring): released and confirmed, or not released with the reason."""
        need, self._errors = need or Need(), []
        holders, foreign = await self._holders(target)
        if foreign:
            return self._done(Release(False, target, held=[OLLAMA], reason=foreign))
        if not holders:
            return self._done(Release(True, target))
        deadline = self._clock() + (self._stop_timeout() if drain_s is None else drain_s)
        for holder in holders:                       # nothing moves before every holder is free to
            if holder.kind == "lease":
                continue                             # a background job pauses by itself (its own wait)
            problem = await self.drain(*self._busy_counter(holder), deadline=deadline)
            if problem:
                return self._done(Release(False, target, held=[holder.runtime], reason=problem))
        free0 = await self._measure()
        released, own_ollama = [], []
        holders.sort(key=lambda holder: ORDER.index(holder.kind))   # the ones that may refuse first, Ollama last
        for holder in holders:
            problem = await self._release(holder, own_ollama)
            if problem:                              # one refused: nothing more is moved for nothing
                return self._done(Release(False, target, released, [holder.runtime], problem))
            released.append(holder.runtime)
        return self._done(await self._confirm(target, need, holders, own_ollama, free0, released))

    async def _release(self, holder: _Holder, own_ollama: list[str]) -> str:
        """One holder gives the GPU back by its capability: "" or why not."""
        runtime, states = holder.runtime, self.states
        if holder.kind == "server":
            states.observe(runtime, rs.UNLOADING if rs.capabilities(runtime).unload else rs.DRAINING, "giving the GPU back")
            outcome = await self.lifecycle._release(holder.handle)
            if not outcome.ok:
                states.observe(runtime, rs.FAILED, outcome.reason)
                return outcome.reason
            states.observe(runtime, rs.SUSPENDED if runtime in self.lifecycle.released else rs.STOPPED, "GPU given back")
            return ""
        if holder.kind == "llamacpp":
            await holder.handle.yield_to_chat(SELECTOR_MARK, 0.0)
            if getattr(holder.handle, "_server", None) is not None:
                return "CarlEgid's llama-server is answering a request"
            states.observe(LLAMACPP, rs.STOPPED, "stopped for another engine")
            return ""
        if holder.kind == "ollama":
            states.observe(OLLAMA, rs.UNLOADING, f"{holder.model} leaves the GPU", model=holder.model)
            own_ollama.append(holder.model)
            try:
                await self.lifecycle._ollama.unload_model(holder.model)
            except Exception as exc:                 # not done: Ollama's next report decides (_confirm)
                logger.info("Unload of %s on Ollama failed: %s", holder.model, exc)
                self._errors.append(f"{holder.model}: {type(exc).__name__}: {exc}")
            return ""
        if holder.kind == "helpers":
            await holder.handle.release_idle(0.0)
            still = holder.handle.holding()
            return f"{', '.join(still)} answering a request" if still else ""
        if holder.kind == "hook":
            try:
                await holder.handle()
            except Exception as exc:
                return f"{runtime} did not give the GPU back ({type(exc).__name__}: {exc})"
            states.observe(runtime, rs.STOPPED, "stopped for an engine")
            return ""
        if holder.kind == "lease":
            if await holder.handle.preempt("an engine starts and needs the GPU"):
                states.observe(rs.BACKGROUND, rs.SUSPENDED, f"{holder.model} paused")
                return ""
            return f"{holder.model} did not pause"
        return ""

    async def _measure(self) -> Any:
        gpu = self.lifecycle._gpu
        if gpu is None:
            from engine.llm.engines.gpu_release import measured as gpu
        try:
            found = await gpu()
        except Exception as exc:                      # not measurable: the runtimes' own reports decide
            logger.debug("Free VRAM not measured: %s", exc)
            return None
        return found if getattr(found, "available", False) else None

    async def _confirm(self, target: str, need: Need, holders: list[_Holder], own_ollama: list[str], free0: Any,
                       released: list[str]) -> Release:
        """Every release confirmed by its runtime AND by the free VRAM, steady, at least what `target` needs."""
        known = sum(holder.vram_mb for holder in holders)
        total = int(getattr(free0, "total_mb", 0) or 0)
        need_mb = need.mb(total)
        if free0 is not None:
            margin = max(MARGIN_MB, int(known * MARGIN_SHARE)) if known else 0
            reachable = int(free0.free_mb) + known - margin
            strict = not rs.capabilities(target).offload
            wanted = need_mb if strict and need_mb else (min(need_mb, reachable) if need_mb else
                                                         (reachable if known else 0))
            if strict and total and need_mb > total:
                return Release(False, target, released, [target], f"{self._label(target)} needs {need_mb} MB, more "
                                                                  f"than the card's {total} MB", None, need_mb)
        else:
            wanted = 0
        names = {name for model in own_ollama for name in _variants(model)}
        deadline, last, problem, free = self._clock() + CONFIRM_WAIT_S, None, "", None
        while True:
            problem = await self._runtimes_confirm(holders, names)
            if not problem:
                found = await self._measure() if free0 is not None else None
                free = int(found.free_mb) if found is not None else None
                steady = free is None or (last is not None and abs(free - last) <= SETTLE_MB)
                if free is None or (steady and free >= wanted):
                    for name in {holder.runtime for holder in holders if holder.kind == "ollama"}:
                        self.states.observe(name, rs.STOPPED, "its models left the GPU")
                    return Release(True, target, released, [], "", free, need_mb)
                last = free
                problem = f"the GPU has {free} MB free, {wanted} MB needed" if free < wanted else \
                    "the free VRAM is still changing"
            if self._clock() >= deadline:
                break
            await self._sleep(POLL_S)
        if self._errors:
            problem += f" (the unload failed: {self._errors[0]})"
        logger.warning("GPU not given back for %s after %.0f s: %s", self._label(target), CONFIRM_WAIT_S, problem)
        held = [holder.runtime for holder in holders if holder.kind == "ollama"] if names else []
        return Release(False, target, released, held or [target], f"{problem} after {CONFIRM_WAIT_S:.0f} s", free,
                       need_mb)

    async def _runtimes_confirm(self, holders: list[_Holder], ollama_names: set[str]) -> str:
        """"" when every runtime released reports it (its process gone or its model unloaded); else what is left."""
        for holder in holders:
            if holder.kind == "server" and holder.runtime not in self.lifecycle.released and \
                    self.lifecycle.owned(holder.runtime) is not None:
                return f"{self._label(holder.runtime)} still runs"
            if holder.kind == "llamacpp" and getattr(holder.handle, "_server", None) is not None:
                return "CarlEgid's llama-server still runs"
        if ollama_names:
            reader = getattr(self.lifecycle._ollama, "loaded_models", None)
            try:
                entries = await reader(max_age=0)
            except Exception as exc:
                return f"Ollama did not report its models ({type(exc).__name__}: {exc})"
            still = [str(entry.get("name") or entry.get("model")) for entry in entries or []
                     if int(entry.get("size_vram") or 0) > 0
                     and (_variants(entry.get("name") or "") | _variants(entry.get("model") or "")) & ollama_names]
            if still:
                return f"Ollama still holds {', '.join(still)} on the GPU"
        return ""

    def _done(self, outcome: Release) -> Release:
        self.last = outcome
        if not outcome.ok:
            logger.info("GPU not released for %s: %s", self._label(outcome.target), outcome.reason)
        return outcome

    # ------------------------------------------------------------------ one server leaves (another model, a retire)
    async def retire(self, owned: Any) -> str:
        """A server CarlEgid started leaves (it serves another model): drained, its model unloaded first when it can,
        then stopped. "" or why not (nothing is signalled then)."""
        problem = await self.drain(owned.engine)
        if problem:
            return problem
        if rs.capabilities(owned.engine).unload:
            self.states.observe(owned.engine, rs.UNLOADING, "another model is wanted")
            unloaded = await self.lifecycle._release(owned)   # its VRAM back before the signal ("busy": no signal)
            if not unloaded.ok:
                self.states.observe(owned.engine, rs.FAILED, unloaded.reason)
                return unloaded.reason
            if owned.engine not in self.lifecycle.released:    # it could not unload: _release stopped it
                self.states.observe(owned.engine, rs.STOPPED, "stopped")
                return ""
        stopped = await self.lifecycle._stop(owned)
        self.states.observe(owned.engine, rs.STOPPED if stopped.ok else rs.FAILED, stopped.reason or "stopped")
        return "" if stopped.ok else stopped.reason

    def movable(self, name: str, entries: list[dict] | None) -> str:
        """"" when the residency may unload Ollama's `name` (slow mode's embedding model, chat-first's reload of a split
        chat model): CarlEgid's own (ollama_owners), no request running on it, no other running turn holding it; else
        why not."""
        from engine.llm.engines.ollama_owners import classify

        if not classify(self.lifecycle._ollama, entries).owns(name):
            return f"{name} is not CarlEgid's own model on Ollama"
        return f"{name} is answering a request" if self.active(OLLAMA, name) else \
            ("" if not self.reserved_by_others(OLLAMA, name) else f"{name} is in use by another running turn")

    # ------------------------------------------------------------------ plans
    def note_served(self, model: str, engine: str, target: str) -> None:
        self._served[model] = (engine, target)

    def previous(self, model: str) -> tuple[str, str] | None:
        return self._served.get(model)

    def snapshot(self) -> dict[str, Any]:
        """For GET /api/engines: each runtime's state, capabilities, requests, the turns' reservations, the last
        release. Memory only (no request)."""
        life = self.lifecycle
        for engine in SERVERS:
            if life.peek(engine) is None and self.states.state(engine) not in (rs.UNKNOWN, rs.STOPPED, rs.FAILED):
                self.states.observe(engine, rs.STOPPED, "its process is gone")
        backend = self._llamacpp()
        if backend is not None:
            running = getattr(backend, "_server", None)
            self.states.observe(LLAMACPP, rs.STOPPED if running is None else
                                (rs.BUSY if self.active(LLAMACPP) else rs.READY),
                                model=getattr(running, "model", None) if running is not None else None)
        return {"runtimes": self.states.snapshot(), "requests": {key: value for key, value in self.requests.items()
                                                                if value},
                "turns": [{"engine": engine, "model": model} for engine, model, _ in self._turns.values()],
                "last_release": self.last.to_dict() if self.last is not None else None}


# --------------------------------------------------------------------------- #
# The next model's need
# --------------------------------------------------------------------------- #

_SIZES: dict[tuple[str, int], int] = {}
WEIGHT_FILES_MAX = 5000


def path_mb(path: str) -> int:
    """MB of the weights at `path`: a file, a folder's files, or the model file a Strata run config names (0 =
    unknown). Cached by path and modification time."""
    path = os.path.expanduser(str(path or ""))
    try:
        stamp = os.stat(path)
    except OSError:
        return 0
    key = (path, stamp.st_mtime_ns)
    if key in _SIZES:
        return _SIZES[key]
    if os.path.isdir(path):
        total, seen = 0, 0
        for folder, _, files in os.walk(path):
            for name in files:
                seen += 1
                if seen > WEIGHT_FILES_MAX:
                    break
                try:
                    total += os.path.getsize(os.path.join(folder, name))
                except OSError:
                    pass
        size = total
    elif path.endswith(".json"):
        from engine.llm.engines.identity import strata_config

        found = strata_config(path)
        file = os.path.expanduser(found.model_file) if found is not None and found.model_file else ""
        size = os.path.getsize(file) if file and os.path.isfile(file) else 0
    else:
        size = stamp.st_size
    _SIZES[key] = size // MB
    return size // MB


def need_of(engine: str, argv: list[str] | None, values: dict[str, Any] | None) -> Need:
    """What `engine` started with this command needs free (Need)."""
    if engine == VLLM:
        share = 0.9                                   # vLLM's default gpu_memory_utilization
        for index, part in enumerate(argv or []):
            text = part.split("=", 1)[1] if part.startswith("--gpu-memory-utilization=") else \
                (argv[index + 1] if part == "--gpu-memory-utilization" and index + 1 < len(argv) else "")
            try:
                share = float(text) if text else share
            except ValueError:
                pass
        return Need(card_share=share)
    return Need(weights_mb=path_mb(str((values or {}).get("model_path") or "")))


def attached(services: ModelAccess) -> RuntimeCoordinator | None:
    """The coordinator the services' GPU coordinator counts for (None: off, nothing changes)."""
    gpu = getattr(getattr(services, "ollama", None), "gpu", None)
    found = getattr(gpu, "__dict__", None)
    return found.get("runtime") if found else None


def coordinator_of(selector: Any) -> RuntimeCoordinator | None:
    """The selector's coordinator while engines.runtime_coordinator is on (made and attached at the first use, detached
    when the switch goes off)."""
    on = bool(getattr(selector.lifecycle._engines_settings(), "runtime_coordinator", False))
    found = getattr(selector, "_coordinator", None)
    if on and found is None:
        found = RuntimeCoordinator(selector.lifecycle, selector._services).attach()
        selector._coordinator = found
    elif not on and found is not None:
        found.detach()
        selector._coordinator = found = None
    return found


__all__ = ["Need", "Release", "RuntimeCoordinator", "attached", "coordinator_of", "need_of", "path_mb"]
