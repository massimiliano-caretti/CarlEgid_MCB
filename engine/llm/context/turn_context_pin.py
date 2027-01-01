"""
One context size per turn, and a warm-up at the size the turns really need (memory planner side).

Why. A different num_ctx makes Ollama reload the model and re-read the whole prompt. While a model stays loaded the
planner already keeps its context, but a model evicted between two steps of a turn (a side job, another model, the
embedding model) was planned again from the free VRAM of that moment: the traced turns went 44k -> 32k -> 40k -> 44k
-> 36k with a reload and a full re-read at every step.

Turn pin (performance.pin_context_per_turn, on by default). While at least one turn is running (ChatRunner calls
turn_opened / turn_closed around every turn), the first context the planner gives a model is pinned: every later
plan for that model in the turn keeps it or grows it (the prompt does not fit: one jump, as before), never shrinks
it. The pins are dropped when the last running turn ends: the next turn is planned from the memory of that moment
(the start of a turn is the safe point where a context may change).

Learned warm-up (performance.warm_up_learned_context, on by default). At the end of every turn the largest context
the turn asked for on each model (prompt + tools + reply reserve, before the per-model token correction) is kept in
data/context_needs.json (the last NEEDS_KEPT turns per model). The warm-up plans with the 90th percentile of those
needs instead of a typical first prompt, so the first turn after a start does not find the model loaded too small
(the log showed a warm-up at 28672 followed by a reload at 45056 in three sessions).

Learned growth. Alongside, how much each turn grew past its first prompt on each model (largest need - first need,
0 for a turn of one step) is kept in data/context_growth.json: `typical_growth` is its 90th percentile. CarlEgid's own
llama-server, whose context follows the request (llamacpp.context_for_speed), starts inside a turn with the request's
need plus that growth so the turn does not restart it with a cold re-read (engine/llm/backends/llamacpp/turn_context.py).
The same backend, attached to the planner (yarn_backend), is told of every turn_opened / turn_closed: it holds its
server while a turn uses it.

TurnPinMixin is part of MemoryPlanner (engine/llm/residency/memory_planner/) and uses the state its __init__ sets up.
"""

from __future__ import annotations

import contextvars
import json
import logging
import math
import os
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

# The running turn of this task (set by turn_opened in the turn's own task, inherited by its child tasks): the runtime
# coordinator (engines.runtime_coordinator, engine/llm/engines/coordinator.py) reserves the turn's engine under it
_TURN: contextvars.ContextVar[object | None] = contextvars.ContextVar("carlegid_running_turn", default=None)


def current_turn() -> object | None:
    """The identity of the turn this task runs for (None outside a turn)."""
    return _TURN.get()

NEEDS_FILE = "context_needs.json"
GROWTH_FILE = "context_growth.json"
NEEDS_KEPT = 40                    # turns per model whose need is kept (older ones are dropped)
NEEDS_MIN_SAMPLES = 3              # turns measured before the warm-up uses the learned need
NEEDS_PERCENTILE = 0.9


def percentile(values: list[float], share: float) -> float | None:
    """The `share` percentile of `values` (nearest rank; None when empty)."""
    ordered = sorted(v for v in values if v is not None)
    if not ordered:
        return None
    index = min(len(ordered) - 1, max(0, math.ceil(share * len(ordered)) - 1))
    return ordered[index]


class ContextNeeds:
    """
    One measurement per model and turn (a need, a growth), persisted in a small JSON file (thread-safe). Values below
    `minimum` are not samples: a need is always positive, a growth of 0 (a turn of one step) counts.
    """

    def __init__(self, path: Path | None, minimum: int = 1):
        self.path = Path(path) if path else None
        self._minimum = int(minimum)
        self._lock = threading.Lock()
        self._needs: dict[str, list[int]] = self._load()

    def _load(self) -> dict[str, list[int]]:
        if self.path is None:
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        needs = {}
        for name, values in (data if isinstance(data, dict) else {}).items():
            if isinstance(values, list):
                needs[str(name)] = [int(v) for v in values
                                    if isinstance(v, (int, float)) and v >= self._minimum][-NEEDS_KEPT:]
        return needs

    def add(self, values: dict[str, int]) -> None:
        """The measurement of each model in one finished turn."""
        if not values:
            return
        with self._lock:
            for name, need in values.items():
                if need >= self._minimum:
                    self._needs[name] = (self._needs.get(name, []) + [int(need)])[-NEEDS_KEPT:]
            text = json.dumps(self._needs, indent=1, sort_keys=True)
            if self.path is None:
                return
            try:
                # a measurement cache: a temporary file and a rename (atomic), no fsync (atomic_write's two fsyncs
                # stalled the end of a turn by ~240 ms on a busy disk, 2026-10-26); a crash keeps the old file or one
                # _load reads as empty, never a half-written one read as data
                self.path.parent.mkdir(parents=True, exist_ok=True)
                temporary = self.path.with_name(f".{self.path.name}.tmp")
                temporary.write_text(text, encoding="utf-8")
                os.replace(temporary, self.path)
            except OSError as exc:
                logger.warning("Context needs not saved: %s", exc)

    def largest(self, name: str) -> int | None:
        """The largest of the model's recent measurements (None when there is none)."""
        with self._lock:
            values = list(self._needs.get(name, []))
        return max(values) if values else None

    def typical(self, name: str) -> int | None:
        """The 90th percentile of the model's recent measurements (None until NEEDS_MIN_SAMPLES turns were measured)."""
        with self._lock:
            values = list(self._needs.get(name, []))
        if len(values) < NEEDS_MIN_SAMPLES:
            return None
        value = percentile(values, NEEDS_PERCENTILE)
        return int(value) if value is not None else None


class TurnPinMixin:
    """Turn pin, learned warm-up need and learned growth of the memory planner (see the module docstring)."""

    def _init_turn_pin(self, overrides_file: Path | None) -> None:
        self._turns_active = 0
        self._turn_pins: dict[str, int] = {}        # model -> context given in the running turn(s): never smaller
        self._turn_needs: dict[str, int] = {}       # model -> largest need asked in the running turn(s)
        self._turn_first: dict[str, int] = {}       # model -> need of its first call in the running turn(s)
        folder = overrides_file.parent if overrides_file else None
        self.context_needs = ContextNeeds(folder / NEEDS_FILE if folder else None)
        self.context_growth = ContextNeeds(folder / GROWTH_FILE if folder else None, minimum=0)

    def turn_opened(self, turn_id: object | None = None) -> None:
        """A turn starts (ChatRunner): from now on a model's context only keeps or grows until the turns end. turn_id:
        the turn's identity, forwarded to the backend (it counts its hold per turn) (review 2026-10-29)."""
        self._turns_active += 1
        if turn_id is not None:
            _TURN.set(turn_id)
        self._backend_turn("turn_opened", turn_id)

    def turn_closed(self, turn_id: object | None = None) -> None:
        """A turn ended: when no other turn runs, the pins are dropped and the turn's needs and growth are recorded."""
        self._turns_active = max(0, self._turns_active - 1)
        self._backend_turn("turn_closed", turn_id)
        runtime = getattr(self, "runtime_turns", None)          # the runtime coordinator: the turn's reservation ends
        if runtime is not None:
            runtime.turn_closed(turn_id)
        if self._turns_active:
            return
        needs, self._turn_needs = self._turn_needs, {}
        first, self._turn_first = self._turn_first, {}
        self._turn_pins.clear()
        closed = getattr(self, "_turn_allowances_closed", None)     # the memory's allowances pinned for the turns
        if closed is not None:
            closed()
        try:
            self.context_needs.add(needs)
            self.context_growth.add({name: need - first.get(name, need) for name, need in needs.items()})
        except Exception as exc:                    # a measurement: never breaks the end of a turn
            logger.debug("Context needs not recorded: %s", exc)

    def _backend_turn(self, event: str, turn_id: object | None = None) -> None:
        """CarlEgid's llama-server backend, when attached, follows the turns (it holds its server while one uses it)."""
        hook = getattr(getattr(self, "yarn_backend", None), event, None)
        if hook is None:
            return
        try:
            hook() if turn_id is None else hook(turn_id)
        except Exception as exc:                    # the backend's bookkeeping: never the turn's failure
            logger.debug("llama-server backend not told of %s: %s", event, exc)

    @property
    def turn_running(self) -> bool:
        return self._turns_active > 0

    def typical_need(self, name: str) -> int | None:
        """Context the turns of this model usually need (90th percentile), None while not learned or turned off."""
        if not getattr(self.policy, "learned_warm_up", True):
            return None
        return self.context_needs.typical(name)

    def typical_growth(self, name: str) -> int | None:
        """How much the turns of this model usually grow past their first prompt (90th percentile), None until learned."""
        return self.context_growth.typical(name)

    def _note_need(self, name: str, min_ctx: int) -> None:
        if self._turns_active and min_ctx > 0:
            self._turn_first.setdefault(name, int(min_ctx))
            self._turn_needs[name] = max(self._turn_needs.get(name, 0), int(min_ctx))

    async def _pinned(self, name: str, options: dict) -> dict:
        """The options of the next call: the turn pin, then num_gpu 0 while the CPU lane holds the model (3a)."""
        from engine.llm.residency import cpu_lane

        return cpu_lane.applied(name, await self._turn_pinned(name, options))

    async def _turn_pinned(self, name: str, options: dict) -> dict:
        """The options of a call inside a running turn: the context never below the one pinned for the turn."""
        if not self._turns_active or not getattr(self.policy, "pin_turn", True) or "num_ctx" not in options:
            return options
        pinned = self._turn_pins.get(name, 0)
        decided = int(options["num_ctx"] or 0)
        if pinned and decided < pinned and await self._pin_released(name, decided):
            logger.info("Context of %s: %d for the rest of the turn instead of %d, it is loaded again anyway", name,
                        decided, pinned)
            pinned = 0
        if pinned and decided < pinned:
            logger.info("Context of %s kept at %d for the rest of the turn (planned now: %d)", name, pinned, decided)
            options = {**options, "num_ctx": pinned}
            if name in self._decisions:
                self._decisions[name] = {**self._decisions[name], "num_ctx": pinned}
            self._remember(name, pinned, "turn")
            # Loaded with another context (a reload at the plan's size): Ollama reloads it once at the pinned size,
            # and the calls that still see the old /api/ps entry must not send the old size back (ping-pong)
            self._decide_while_loaded(name, await self._running_entry(name), pinned)
        self._turn_pins[name] = max(pinned, int(options["num_ctx"] or 0))
        return options
