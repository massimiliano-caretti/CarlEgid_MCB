"""
The model chosen in the page is loaded at once (residency.prepare_on_choice), not at the next message.

Choosing a model only stored a preference: its load began after the message was sent, behind the request's embedding,
and the embedding model just put on the GPU was thrown out by the chat model that needed the room (measured
2026-12-28: 15 s for the embedding, then 37 s for the model before the first word). Now the page tells the engine
(POST /api/ollama/power/prepare, owner only) and this module loads the model with the start-up's loader; the embedding
model follows beside it in the background, so the next turn finds both and the answer does not wait for it (10 s).

"ready" is read, not assumed: a request of another program that waited in Ollama's queue behind the load throws the
model out as soon as it ends (measured 2026-12-28: 2 s later). So the model must still be there SETTLE_S after its
load; when it is not, the choice waits for that program and loads it once more, then says what happened.

It may replace the chat model CarlEgid holds: that is what the user asked for. It waits, WAIT_S at most, while
something is busy (a turn, a generation, a background GPU job, a model request, another program on Ollama) and then
gives up: the next turn loads the model as before. The last choice wins: an earlier one still under way is dropped.
A model another engine will answer with (colibrì, vLLM, Strata: the engine selector) or a remote one is left to the
turn. Never raises, never starts Ollama, never touches a benchmark's quiet mode.

The answer comes when it is over: {state: ready | skipped | replaced | off, model, reason}.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from engine.core.service_views import ModelAccess, ModelTools
from engine.integrations.editor_prewarm import gpu_busy, other_program

logger = logging.getLogger(__name__)

WAIT_S = 120.0                 # how long a choice waits for what is busy before leaving the load to the turn
POLL_S = 1.0
SETTLE_S = 3.0                 # after a load: time for a request queued behind it to take the model's place
ATTEMPTS = 2
OLLAMA, LLAMACPP = "ollama", "llamacpp"
LOADED, THERE = "loaded", "there"

_current: tuple[str, asyncio.Task] | None = None       # the choice being prepared (at most one)
_beside: set[asyncio.Task] = set()                     # the embedding model on its way (a reference keeps it alive)


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "residency", None), "prepare_on_choice", True))


def _answer(state: str, model: str, reason: str = "") -> dict[str, str]:
    return {"state": state, "model": model, "reason": reason}


async def prepare(services: ModelTools, model: str, user_id: str | None = None) -> dict[str, str]:
    """Loads `model` for the next turn (module docstring)."""
    global _current
    if not enabled(services.settings):
        return _answer("off", model, "residency.prepare_on_choice is off")
    if _current is not None and not _current[1].done():
        if _current[0] != model:
            _current[1].cancel()                     # the last choice wins
            _current = None
    else:
        _current = None
    if _current is None:
        _current = (model, asyncio.create_task(_prepare(services, model, user_id)))
    task = _current[1]
    try:
        return await asyncio.shield(task)            # a page closed meanwhile does not stop the load
    except asyncio.CancelledError:
        if task.cancelled():
            return _answer("replaced", model, "another model was chosen")
        raise


async def _prepare(services: ModelTools, model: str, user_id: str | None) -> dict[str, str]:
    started = time.monotonic()
    try:
        engine, target, reason = await _engine_for(services, model, user_id)
        reason = reason or await _load_and_keep(services, engine, target)
        if reason:
            logger.info("Chosen model %s not loaded in advance: %s", model, reason)
            return _answer("skipped", model, reason)
        task = asyncio.create_task(_embedding_beside(services))
        _beside.add(task)
        task.add_done_callback(_beside.discard)
        logger.info("Chosen model %s ready in %.1f s", target, time.monotonic() - started)
        return _answer("ready", model)
    except Exception as exc:                         # noqa: BLE001 - a help: the turn loads its model as before
        logger.warning("Chosen model %s not loaded in advance: %r", model, exc)
        return _answer("skipped", model, str(exc) or type(exc).__name__)


async def _load_and_keep(services: ModelTools, engine: str, model: str) -> str:
    """Loads the model and makes sure it stays: "" when it is there, else why it is not."""
    for attempt in range(1, ATTEMPTS + 1):
        if reason := await _wait_until_free(services, model):
            return reason
        done = await _load(services, engine, model)
        if not done:
            return "the model was not loaded"
        if done == THERE or engine != OLLAMA:        # nothing was loaded, or no other program shares that queue
            return ""
        await asyncio.sleep(SETTLE_S)
        services.residency.invalidate()
        if await services.residency.is_resident(model):
            return ""
        logger.info("Chosen model %s was thrown out right after its load (attempt %d of %d)", model, attempt, ATTEMPTS)
    return "another program took its place in memory"


async def _engine_for(services: ModelAccess, model: str, user_id: str | None) -> tuple[str, str, str]:
    """(engine, the model's name there, why it is left to the turn or "") as the next turn would choose it."""
    info = await services.models.get(model)
    if info is None:
        return "", model, "not an installed model"
    if getattr(getattr(services.settings, "engines", None), "selector", False):
        from engine.llm.engines.registry import selector_of
        from engine.llm.engines.routing import resolve

        selector = selector_of(services)
        route = await resolve(selector, model, user_id=user_id, restricted=False)
        if route is not None and not route.fallback and route.engine not in (OLLAMA, LLAMACPP):
            return "", model, f"{route.engine} answers with it"
        if selector.lifecycle.busy or list(selector.lifecycle.holding()):
            return "", model, "another engine holds the GPU"
        if route is not None and not route.fallback and route.engine == LLAMACPP:
            return LLAMACPP, route.target, "" if _served(services, route.target) else "llama.cpp starts with the turn"
    if _served(services, model):
        return LLAMACPP, model, ""
    if getattr(info, "source", "") != "ollama":
        return "", model, "its engine loads it with the turn"
    return OLLAMA, model, ""


def _served(services: ModelAccess, model: str) -> bool:
    backend = getattr(services, "llamacpp", None)
    return backend is not None and hasattr(backend, "load_for_switch") and bool(backend.handles(model))


async def _wait_until_free(services: ModelAccess, model: str) -> str:
    """"" once nothing is busy, else what still was after WAIT_S (a benchmark's quiet mode is not waited for)."""
    from engine.llm.residency import quiet

    residency = services.residency
    deadline = time.monotonic() + WAIT_S
    while True:
        if quiet.active():
            return "the quiet benchmark mode is on"
        residency.invalidate()                       # /api/ps read again: the decision is on the state of now
        reason = "a chat turn is running" if residency.turn_active else gpu_busy(services)
        reason = reason or await other_program(services, residency, model)
        if not reason or time.monotonic() >= deadline:
            return reason
        await asyncio.sleep(POLL_S)


async def _load(services: ModelTools, engine: str, model: str) -> str:
    """LOADED, THERE (it was in memory already) or ""."""
    from engine.app.warm_up import load_model
    from engine.llm.residency.chat_priority import make_room

    residency = services.residency
    await make_room(services, model)                 # an idle llama-server or helper out, a split model whole
    if engine == LLAMACPP:
        try:
            loaded, why = await services.llamacpp.load_for_switch(model), "it does not serve it now"
        except Exception as exc:                     # noqa: BLE001 - its reason; raised when only it has the model
            if services.llamacpp.handles(model):
                raise
            loaded, why = False, str(exc)
        residency.invalidate()
        if loaded or services.llamacpp.handles(model):
            return LOADED if loaded else ""
        logger.info("Chosen model %s goes to Ollama, not to llama-server: %s", model, why)
    residency.invalidate()
    if await residency.is_resident(model):
        return THERE
    loaded = await load_model(services, model, evict=True, still_idle=lambda: not residency.turn_active)
    return LOADED if loaded else ""


async def _embedding_beside(services: ModelAccess) -> None:
    """The embedding model of the next request, after the chat model: placed where that one leaves room."""
    from engine.llm.backends.embed_guard import load_ahead

    try:
        await load_ahead(services.ollama, str(getattr(getattr(services.settings, "memory", None), "embedding_model", "")))
    except Exception as exc:                         # noqa: BLE001 - a help: the next request loads it
        logger.info("Embedding model not loaded beside the chosen one: %r", exc)


__all__ = ["enabled", "prepare"]
