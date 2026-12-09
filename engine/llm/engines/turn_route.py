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
"""

from __future__ import annotations

import asyncio
import contextvars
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


def bind(binding: Binding) -> None:
    """From here on (this task and the tasks it starts), `binding.model` is served by `binding.engine`."""
    routes = dict(_ROUTES.get() or {})
    routes[binding.model] = binding
    _ROUTES.set(routes)


def clear() -> None:
    _ROUTES.set(None)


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


__all__ = ["Binding", "bind", "clear", "current", "fell_back", "snapshot"]
