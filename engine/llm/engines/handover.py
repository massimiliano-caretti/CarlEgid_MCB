"""
A chat turn's side of the runtime coordinator (RT-2, engines.runtime_coordinator; routing.apply calls it only with
the switch on, else routing._give_back runs as before).

  settle     after the turn's engine is chosen: the engine is reserved for the turn (coordinator.reserve: nothing moves
             it until the turn ends, tools included). A turn on Ollama or llama.cpp first makes room through the same
             protocol as a start (coordinator.make_room): the colibrì / vLLM / Strata servers CarlEgid started give
             the GPU back, drained, never cut, confirmed. One that does not (it answers another request, another
             turn holds it) is a "not released" result and the turn RE-PLANS: when that server serves this model's
             weights too, the turn uses it (no second copy on the card); otherwise the turn goes on where it was
             going and says so (Ollama places what fits and keeps the rest in RAM, as it always does) - CarlEgid
             itself never starts or unloads anything beside a busy runtime
  rollback   colibrì / vLLM / Strata failed before serving the turn (a start, a readiness check, a model not listed):
             the engine that served this model last time takes the turn back (started again when needed), else the
             default path as before
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from engine.llm.engines import LABELS, LLAMACPP, OLLAMA, SERVERS, turn_route
from engine.llm.engines import runtime_states as rs
from engine.llm.engines.coordinator import MB, Need, RuntimeCoordinator
if TYPE_CHECKING:
    from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)


def _status(text: str):
    from engine.core import stream_events

    return stream_events.status(text)


def engine_of(selector: Any, model: Any) -> str:
    """The engine that serves the turn's model: a server's name ("<id>@colibri"), the turn's binding, the llama.cpp
    backend when it serves the model, else Ollama."""
    name = str(getattr(model, "name", model) or "")
    server = selector.server_of(name)
    if server:
        return server
    bound = turn_route.current(name)
    if bound:
        return bound
    backend = getattr(selector, "_llamacpp", None)
    local = getattr(backend, "local_model", None)
    handles = getattr(backend, "handles", None)
    if (callable(local) and local(name) is not None) or (callable(handles) and handles(name)):
        return LLAMACPP
    return OLLAMA


def _kept(coordinator: RuntimeCoordinator, info: Any, engine: str, chosen: Any) -> Any:
    coordinator.reserve(engine, chosen.name)
    coordinator.note_served(info.name, engine, chosen.name)
    return chosen


async def settle(services: ModelAccess, selector: Any, coordinator: RuntimeCoordinator, info: Any, chosen: Any, request: Any,
                 emit) -> Any:
    """The turn's model after the handover (module docstring): `chosen`, or the busy server that serves it too."""
    engine = engine_of(selector, chosen)
    if engine in SERVERS:
        return _kept(coordinator, info, engine, chosen)
    life = selector.lifecycle
    if getattr(chosen, "source", "") == "remote" or life.busy or not life.holding():
        return _kept(coordinator, info, engine, chosen)        # nothing of a server to give back (or a start runs)
    need = Need(weights_mb=int(getattr(chosen, "size_bytes", 0) or 0) // MB)
    async with life._lock:
        release = await coordinator.make_room(engine, need, drain_s=0.0)
    if release.ok:
        return _kept(coordinator, info, engine, chosen)
    for holder in release.held:                                # re-plan: the busy server, when it serves the model
        if holder not in SERVERS:
            continue
        option = await selector.option(info.name, holder, restricted=bool(getattr(request, "restricted", False)),
                                       probe=False)
        found = await services.models.get(option.target) if option.available else None
        if found is not None:
            await emit(_status(f"{LABELS[holder]} is still answering another request ({release.reason}): this turn "
                               f"uses it too ({found.name}), no second copy of the model is loaded."))
            turn_route.clear()                                 # the server's name is served by its own backend
            return _kept(coordinator, info, holder, found)
    await emit(_status(f"{', '.join(LABELS.get(name, name) for name in release.held)} did not give the GPU back "
                       f"({release.reason}): {chosen.name} may load partly outside the GPU this turn."))
    return _kept(coordinator, info, engine, chosen)


async def rollback(services: ModelAccess, selector: Any, coordinator: RuntimeCoordinator, info: Any, failed: str, reason: str,
                   emit) -> Any:
    """The model's previous engine takes the turn back after `failed` failed before serving it (None = no previous
    server plan, or it failed too: the default path)."""
    coordinator.states.observe(failed, rs.FAILED, reason)
    previous = coordinator.previous(info.name)
    if previous is None or previous[0] == failed or previous[0] not in SERVERS:
        return None
    engine, target = previous
    coordinator.states.observe(engine, rs.RECOVERING, f"{LABELS[failed]} failed before serving {info.name}")
    outcome = await selector.lifecycle.ensure(engine, target.rpartition("@")[0])
    if not outcome.ok:
        coordinator.states.observe(engine, rs.FAILED, outcome.reason)
        logger.info("Rollback of %s to %s failed: %s", info.name, engine, outcome.reason)
        return None
    remote = getattr(services, "remote_models", None)
    if remote is not None and engine in getattr(remote, "endpoints", {}):
        await remote.probe(engine)
        services.models.sync_extra()
    found = await services.models.get(target)
    if found is None:
        return None
    await emit(_status(f"{LABELS[failed]} did not serve {info.name} ({reason}): back to {LABELS[engine]} "
                       f"({found.name}), the engine that served it last."))
    return found


__all__ = ["engine_of", "rollback", "settle"]
