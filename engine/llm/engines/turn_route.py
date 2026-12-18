"""
The engine a chat turn chose for its model (routing.py), as a context variable: the turn's requests, and the tasks the
turn starts, see it; another chat's turn does not.

Only the choices that change WHICH local program serves an Ollama model are bound here: "ollama" (never CarlEgid's
llama-server for this model in this turn, even when it is switched on for llama.cpp) and "llamacpp" (the llama-server,
even when it is not switched on). colibrì, vLLM and Strata need no binding: the turn's model becomes "<id>@colibri"
/ "<id>@vllm" / "<id>@strata", which only their backend serves. Nothing bound = today's choice (the llama.cpp
backend's own opt-in).

The llama.cpp backend reads current() only once a route was ever bound (LlamaCppBackend.routed), so a CarlEgid with
the selector off never imports this module.

The turn's attribution (RT-3): with the selector on, every turn records what it asked for (attribute: the logical
model, the engine requested, the runtime id and the weights identity of the stable mapping, registry.py; the reason
when the engine could not serve it). Every model request of the turn reads it when it ends (attribution(): the call
meter, engine/llm/backends/call_metering.py, looks this module up in sys.modules, so nothing is imported for it) and
its live-metrics record says engine requested, engine used, real model, fallback and reason; a request served by
another engine than the one requested is a fallback, with the reason the route or the llama.cpp backend gave.

With engines.total_time_selector on (RT-6) the turn also notes its kind of task and a turn number (note_workload:
each record then carries "task_kind" and "turn", from which turn_workload.py learns how much a turn of each kind
writes), and the total-time decision with its numbers (note_selection: the "engine" decision's "selection" in the
turn's trace). With it off neither is set and the attribution is exactly RT-3's.
"""

from __future__ import annotations

import asyncio
import contextvars
import itertools
import logging
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

logger = logging.getLogger(__name__)


@dataclass
class Binding:
    model: str
    engine: str                                          # "ollama" | "llamacpp"
    on_fallback: Callable[[str], Awaitable[None]] | None = None   # told once why the engine did not serve the turn
    told: set[str] = field(default_factory=set)


_PENDING: set[asyncio.Task] = set()                   # the status tasks started by fell_back (kept until done)
_ROUTES: contextvars.ContextVar[dict[str, Binding] | None] = contextvars.ContextVar("carlegid_engine_route",
                                                                                   default=None)
AUTO = "auto"
USED = {"llama-server": "llamacpp", "": "ollama"}        # the call meter's engine names -> the selector's


@dataclass
class Attribution:
    """What the turn asked for (one per turn and model name, attribute())."""
    model: str                                           # the logical model the turn asked for
    engine: str                                          # the engine requested: a manual or calibrated choice, or
                                                         # "auto" (today's engine, whichever it is)
    target: str = ""                                     # the runtime id that engine serves these weights as
    weights: str = ""                                    # the identity of the file it reads ("" = not known)
    reason: str = ""                                     # why the requested engine does not serve the turn
    task: str = ""                                       # RT-6: the turn's kind of task ("" = not noted)
    turn: int = 0                                        # RT-6: the turn's number (its records are grouped by it)
    selection: dict[str, Any] | None = None              # RT-6: the total-time decision and its numbers

    def to_dict(self) -> dict[str, Any]:
        found = {"requested_model": self.model, "requested_engine": self.engine, "target": self.target or self.model,
                 "weights": self.weights, "fallback": bool(self.reason), "fallback_reason": self.reason}
        if self.task:
            found["task_kind"] = self.task
        if self.selection is not None:
            found["selection"] = self.selection
        return found

    def text(self) -> str:
        """One line for the turn's trace."""
        asked = f"{self.model}: {self.engine} requested"
        if self.reason:
            asked = f"{asked}, not used ({self.reason})"
        elif self.engine != AUTO:
            asked = f"{asked}, served as {self.target or self.model}"
        chosen = self.selection or {}
        if chosen.get("chosen"):
            asked = f"{asked}; total time: {chosen['chosen']} ({chosen.get('reason', '')})"
        return asked


_ATTRIBUTION: contextvars.ContextVar[dict[str, Attribution] | None] = contextvars.ContextVar(
    "carlegid_engine_attribution", default=None)
_WORKLOAD: contextvars.ContextVar[tuple[str, int, dict | None] | None] = contextvars.ContextVar(
    "carlegid_engine_workload", default=None)            # RT-6: (task, turn, selection) of this turn
_TURNS = itertools.count(1)


def bind(binding: Binding) -> None:
    """From here on (this task and the tasks it starts), `binding.model` is served by `binding.engine`."""
    routes = dict(_ROUTES.get() or {})
    routes[binding.model] = binding
    _ROUTES.set(routes)


def clear() -> None:
    _ROUTES.set(None)
    _ATTRIBUTION.set(None)
    _WORKLOAD.set(None)


def note_workload(task: str) -> int:
    """RT-6: this turn's kind of task; its number is returned (each of its records carries both)."""
    number = next(_TURNS)
    _WORKLOAD.set((task, number, None))
    return number


def note_selection(selection: dict[str, Any]) -> None:
    """RT-6: the total-time decision of this turn, for its trace (the next attribute() carries it)."""
    task, number, _ = _WORKLOAD.get() or ("", 0, None)
    _WORKLOAD.set((task, number, selection))


def attribute(found: Attribution) -> None:
    """The turn's attribution of `found.model`, under its logical name and its runtime id (a request names either)."""
    noted = _WORKLOAD.get()
    if noted is not None and not found.task:
        found.task, found.turn = noted[0], noted[1]
        found.selection = found.selection if found.selection is not None else noted[2]
    known = dict(_ATTRIBUTION.get() or {})
    for name in {found.model, found.target or found.model}:
        known[name] = found
    _ATTRIBUTION.set(known)


def attributed(model: str) -> Attribution | None:
    """The turn's attribution of `model` (None = none bound: the selector off, or another model)."""
    return (_ATTRIBUTION.get() or {}).get(model)


def attribution(model: str, used: str) -> dict[str, Any] | None:
    """The fields a request of `model` served by `used` (the call meter's engine name) records: engine requested,
    fallback and why, the weights when it was served as requested; None = nothing bound for it in this turn."""
    found = attributed(model)
    if found is None:
        return None
    engine = USED.get(used, used)
    other = found.engine != AUTO and used != "unknown" and engine != found.engine
    binding = (_ROUTES.get() or {}).get(model)
    told = "; ".join(sorted(binding.told)) if binding is not None and binding.told else ""
    reason = found.reason or told or (f"{found.engine} requested, {engine} answered" if other else "")
    row = {"requested_model": found.model, "requested_engine": found.engine, "fallback": bool(reason) or other,
           "fallback_reason": reason or None, "weights": None}
    if found.task:                                       # RT-6: the record's turn and kind (turn_workload.output)
        row.update(task_kind=found.task, turn=found.turn)
    if not row["fallback"] and model == (found.target or found.model):
        row["weights"] = found.weights or None          # the file of the engine that answered, as mapped
    return row


def current(model: str) -> str | None:
    """The engine bound for `model` in this turn, None = today's choice."""
    binding = (_ROUTES.get() or {}).get(model)
    return binding.engine if binding is not None else None


def fell_back(model: str, reason: str) -> None:
    """The bound engine did not serve `model` (the call went to Ollama): the turn is told once per reason."""
    binding = (_ROUTES.get() or {}).get(model)
    if binding is None or binding.on_fallback is None or reason in binding.told:
        return
    binding.told.add(reason)
    try:
        task = asyncio.get_running_loop().create_task(binding.on_fallback(reason))
    except RuntimeError:                                 # no running loop (a synchronous caller): logged only
        logger.info("Engine %s not used for %s: %s", binding.engine, model, reason)
        return
    _PENDING.add(task)
    task.add_done_callback(_PENDING.discard)


def snapshot() -> dict[str, Any]:
    """The bound routes ({model: engine}), for the turn's trace and the tests."""
    return {model: binding.engine for model, binding in (_ROUTES.get() or {}).items()}


__all__ = ["Attribution", "Binding", "attribute", "attributed", "attribution", "bind", "clear", "current",
           "fell_back", "note_selection", "note_workload", "snapshot"]
