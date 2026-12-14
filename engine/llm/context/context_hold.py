"""
One context per loaded model (performance.one_context_per_model, on; the owner 2026-11-25, INF-2 of
docs/research/2026-11-25-inference-speed-study.md).

Why. Ollama reloads a model whenever a request asks for another num_ctx, and the reload throws its prompt cache away.
November's traces of the 9B chat model: 120 loads over 1 s (0.66 h), each about 6.8 s plus a cold re-read of 11-17k
tokens. The turn pin (turn_context_pin.py) kept the context inside a turn, but between turns the context moved:
  - a load left partly on the CPU was decided again at the next turn and SHRANK (57344 -> 36864), then the same turn's
    prompt did not fit and it GREW back (36864 -> 57344): two reloads for nothing;
  - a side or background job (titles, summaries, talks, an editor completion) loaded the evicted model at its own
    small size (4096, 8192) and the next chat turn reloaded it at its own;
  - a model evicted between turns was planned again from the free VRAM of that moment: a size the turn then outgrew.

The rule. Every call to a model uses one context for as long as it stays loaded, and a fresh load starts at the
largest need seen for that model on this machine. Never below what the plan of today gives: the context is never
capped, only held.
  - need floor: the largest context a turn of the model needed among the last NEEDS_KEPT turns (data/context_needs.json,
    persisted by the turn pin), scaled by the model's learned token factor and the planner's headroom, never above the
    model's recommended maximum (its history ceiling) or its own maximum. It follows the machine's real use: a need
    that no turn of the last NEEDS_KEPT asked for ages out;
  - planner (hold): the decided context is raised to the larger of that floor and the context the model is loaded
    with (/api/ps). It grows when a turn really needs more (the planner's one jump), and never shrinks back while the
    model stays loaded. One exception, the planner's measured re-decision of a load left partly on the CPU (at most
    MAX_RECALIBRATIONS a session, at the start of a turn): it may go down to the need floor, never below it, so the
    turn that follows does not grow it back (the shrink-then-grow pair above). A manual choice of the model menu (and
    the call right after it changed) and a model served by llama-server (YaRN) are left as decided;
  - Ollama client (held_context, every call that reaches Ollama, also those that plan nothing): a request asking a
    smaller num_ctx than the planner's decision for the model (else the context the model is loaded with, else the
    need floor when it is not loaded) gets that size: background jobs reuse the loaded size instead of reloading it.

Off (performance.one_context_per_model: false): the planner and the client decide as before.
"""

from __future__ import annotations

import logging

from engine.llm.context.context_builder import token_factor
from engine.llm.context.context_plan import HEADROOM_RATIO, round_context

logger = logging.getLogger(__name__)


def need_floor(largest_need: int | None, factor: float, ceiling: int, headroom: bool = True) -> int:
    """The context a fresh load of the model starts at: its largest recent need with the planner's headroom (0 = none).
    headroom False (ollama.context_whole_on_gpu, a model whose last plan found a context that keeps it whole on the
    GPU): the need alone, so the hold never adds back the headroom the plan dropped to keep the model on the GPU."""
    if not largest_need or largest_need <= 0:
        return 0
    floor = round_context(largest_need * max(1.0, factor) * (HEADROOM_RATIO if headroom else 1.0))
    return min(floor, ceiling) if ceiling else floor


def held_context(asked: int, floor: int, ceiling: int = 0) -> int:
    """The context a call is sent with: what it asked, raised to the held floor, never above the ceiling (0 = none)
    unless it asked more itself."""
    held = max(int(asked or 0), int(floor or 0))
    if ceiling and held > ceiling:
        held = max(int(asked or 0), ceiling)
    return held


class ContextHoldMixin:
    """The planner side of the rule (see the module docstring); part of MemoryPlanner, after TurnPinMixin."""

    def need_floor_for(self, name: str, ceiling: int = 0) -> int:
        """The need floor of a model by name (0 while off or not learned). ceiling: its maximum (0 = the one seen at
        the planner's last decision for it, else none)."""
        if not getattr(self.policy, "one_context", True):
            return 0
        ceiling = ceiling or self.__dict__.get("_hold_ceilings", {}).get(name, 0)
        limit = getattr(self, "_whole_limit", None)
        whole = getattr(self.policy, "whole_on_gpu", False) and (
            (limit(name) if limit is not None else self.__dict__.get("_whole_fit", {}).get(name, 0)) > 0)
        return need_floor(self.context_needs.largest(name), token_factor(name), ceiling, headroom=not whole)

    def _hold_ceiling(self, model) -> int:
        """The most the hold raises a model to: its recommended maximum (history ceiling), never above its own."""
        native = int(model.context_length or 0)
        ceiling = self.history_ceiling(model)
        ceiling = min(ceiling, native) if ceiling and native else (ceiling or native)
        self.__dict__.setdefault("_hold_ceilings", {})[model.name] = ceiling
        return ceiling

    async def _held(self, model, options: dict, redecided: bool, measured: bool = False) -> dict:
        """The options of the call with the context held (module docstring). redecided: a manual choice just changed;
        measured: a measured re-decision of a load left partly on the CPU, which may go down to the need floor."""
        asked = int(options.get("num_ctx") or 0)
        name = model.name
        if (not getattr(self.policy, "one_context", True) or not asked or redecided
                or self.context_override(name) is not None or self._active_yarn(name)):
            self._tell_client(name, asked)
            return options
        ceiling = self._hold_ceiling(model)
        loaded = await self._running_entry(name)
        # a size decided while it is loaded with another one (Ollama reloads it at the next call) is the one it holds
        loaded_ctx = int(self._reload_to.get(name) or (loaded or {}).get("context_length") or 0)
        floor = self.need_floor_for(name, ceiling)
        held = held_context(asked, floor if measured else max(floor, loaded_ctx), ceiling)
        if held != asked:
            logger.info("Context of %s held at %d (planned now: %d; loaded with %s)", name, held, asked,
                        loaded_ctx or "nothing")
            options = {**options, "num_ctx": held}
            if name in self._decisions:
                self._decisions[name] = {**self._decisions[name], "num_ctx": held}
            if name in self._plans:
                self._plans[name] = {**self._plans[name], "num_ctx": held}
            self._decide_while_loaded(name, loaded, held)
            if self.turn_running:
                self._turn_pins[name] = max(self._turn_pins.get(name, 0), held)
        self._tell_client(name, held)
        return options

    def _tell_client(self, name: str, num_ctx: int) -> None:
        """The client holds the planner's decision for the calls that plan nothing (held_options)."""
        planned = getattr(self._client, "planned_context", None)
        if isinstance(planned, dict) and num_ctx:
            planned[name] = int(num_ctx)


async def held_options(client, model: str, options: dict) -> dict:
    """
    The options of a call that reaches Ollama with num_ctx held (module docstring): never below the planner's
    decision for the model, else the context it is loaded with, else its need floor. client.context_floor: name ->
    need floor (None = the rule is off).
    """
    floor_of = getattr(client, "context_floor", None)
    asked = int(options.get("num_ctx") or 0)
    if floor_of is None or not asked:
        return options
    floor = client.planned_context.get(model)
    if floor is None:
        loaded = await client._loaded_ctx(model)
        try:
            floor = loaded or int(floor_of(model) or 0)
        except Exception as exc:                     # a help: the call goes as asked
            logger.debug("Need floor of %s not known: %s", model, exc)
            floor = 0
    held = held_context(asked, floor, client.max_context(model) or 0)
    if held == asked:
        return options
    logger.debug("num_ctx of a call to %s held at %d (asked %d): the model keeps its context", model, held, asked)
    return {**options, "num_ctx": held}


__all__ = ["ContextHoldMixin", "held_context", "held_options", "need_floor"]
