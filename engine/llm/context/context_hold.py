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

The hold never takes a fresh load past the context the memory allows the model (MemoryAllowanceMixin, below:
performance.prompt_within_memory), the hard limit of every prompt a turn sends.
"""

from __future__ import annotations

import logging
from typing import Any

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
        ceiling = self.history_ceiling(model, within_memory=False)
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
        allowed = self.memory_allowance(model) if hasattr(self, "memory_allowance") else 0
        if allowed and floor > allowed:
            # a fresh load starts within what the memory allows (MemoryAllowanceMixin); a model loaded larger keeps its
            # size (no reload), and a turn whose fixed part needs more still grows it
            floor = allowed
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


# --------------------------------------------------------------------------- #
# The context the memory allows each model (a hard limit for the prompt a turn sends)
# --------------------------------------------------------------------------- #

MIN_HISTORY_TOKENS = 8192          # history a turn always has room for beyond its fixed part (below)


class MemoryAllowanceMixin:
    """
    The context the memory allows each model: a hard limit for the prompt a turn sends (memory planner side).

    Found live 2026-12-19 (a chat of 170 messages on Inkling-2-Mini, 8 GB of VRAM): the planner said "memory allows
    53248", yet the history grew to the model's recommended maximum (history_ceiling, 64k: grow before compaction),
    the hold raised the fresh load to the largest past need (65536), the prompt's need times its token factor and
    headroom planned 114688, and llama-server started at 77824 tokens with the experts of 20 of 24 layers in RAM: no
    first token in 600 s. Nothing compacted the history to what the memory allows, because every history budget was
    the recommended maximum, never the memory's limit.

    The rule. The prompt sent to a model fits the context the memory allows it on this machine (the reply's room
    included), by compacting older history (older tool outputs first, then older turns into the summary and the
    virtual context: the context builder's block policy), never by starting the model with a bigger context that
    spills to RAM.
      memory_allowance(model)  the largest context the memory allows the model: its last reliable plan (memory alone,
                               not the speed limit; the VRAM of idle Ollama models and of the companion models counted
                               as reclaimable, since a load evicts them). Kept for the running turn: a compaction moves
                               at the start of a turn, never in the middle (the prompt-cache contract). 0 = no limit
                               known (no plan yet, a manual choice of the model menu, a remote model, adaptive
                               planning off): as before.
      not reliable             a plan made while CarlEgid's own llama-server holds the model: /api/ps does not list
                               the server, so its VRAM is not seen as the model's own (the log's "memory allows 16384"
                               at every step of a turn): the earlier value is kept.
      room to work             never below the turn's fixed part (its first request's need: system prompt, tools,
                               turn note, reply room) plus MIN_HISTORY_TOKENS of history: a model split between GPU
                               and CPU at any context (a 30B MoE on 8 GB: "memory allows" 8-12k) still keeps its
                               recent messages.
    The history budget (ContextBuilder.history_budget), the history ceiling and the hold never pass it; the headroom
    of a plan stops at it (context_plan.plan_context). Only the fixed part of a prompt (system prompt, tool
    definitions, turn note) can still need more: then the planner grows as before (the alternative is a truncated
    prompt).

    Off (performance.prompt_within_memory: false): every allowance is 0, the budgets as before. Part of MemoryPlanner
    (engine/llm/residency/memory_planner/), after ContextHoldMixin.
    """

    def _allowances_of(self) -> tuple[dict[str, int], dict[str, int]]:
        """(model -> latest reliable allowance, model -> allowance pinned for the running turns), made on first use."""
        state = self.__dict__
        return state.setdefault("_allowances", {}), state.setdefault("_turn_allowances", {})

    def _note_allowance(self, model: Any, plan: Any, roomy: Any) -> None:
        """A fresh plan of `model` (roomy: the same plan with the reclaimable VRAM counted): its allowance is kept."""
        if self._own_server_holds(model.name):
            return                                       # the server's own VRAM looks taken: not a reliable plan
        fit = int(getattr(roomy, "fit_ctx", 0) or getattr(roomy, "memory_ctx", 0) or 0)
        native = int(getattr(model, "context_length", 0) or 0)
        yarn = self._active_yarn(model.name)
        native = native * yarn.factor if yarn and native else native
        allowed = min(fit, native) if native and fit else fit
        latest, _ = self._allowances_of()
        if allowed > 0:
            latest[model.name] = allowed

    def _own_server_holds(self, name: str) -> bool:
        """CarlEgid's own llama-server is running and serves `name` (or the local model of its alias)."""
        backend = getattr(self, "yarn_backend", None)
        server = getattr(backend, "_server", None)
        if server is None or not getattr(server, "alive", True):
            return False
        served = getattr(backend, "served_name", None)
        return getattr(server, "model", None) in {name, served(name) if callable(served) else name}

    def memory_allowance(self, model: Any) -> int:
        """The context the memory allows the model (0 = none known: no limit), the same for the whole running turn."""
        name = str(getattr(model, "name", model) or "")
        policy = self.policy
        if not name or not getattr(policy, "within_memory", True) or not getattr(policy, "adaptive", True) \
                or getattr(model, "source", "") == "remote" or self.context_override(name) is not None:
            return 0
        latest, pinned = self._allowances_of()
        if not self.turn_running:
            return int(latest.get(name, 0))
        if name not in pinned and name in latest:
            first = int(self.__dict__.get("_turn_first", {}).get(name) or 0)     # the turn's fixed part (turn pin)
            room = round_context(first * token_factor(name) + MIN_HISTORY_TOKENS) if first else 0
            pinned[name] = max(int(latest[name]), room)
        return int(pinned.get(name, 0))

    def memory_freed(self) -> None:
        """CarlEgid stopped something that held memory (a stalled model's own server): the next plan asks the GPU and
        Ollama again instead of a cached answer (engine/agents/loop/model_stall.py)."""
        self.__dict__["_gpu_cache"] = None
        self.__dict__["_running_cache"] = None

    def _turn_allowances_closed(self) -> None:
        """The last running turn ended (TurnPinMixin.turn_closed): the next turn reads the latest allowances."""
        self._allowances_of()[1].clear()


__all__ = ["MIN_HISTORY_TOKENS", "ContextHoldMixin", "MemoryAllowanceMixin", "held_context", "held_options",
           "need_floor"]
