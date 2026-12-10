"""
A whole Model Arena run as a stream of events (the route sends them as Server-Sent Events):

  start    {run_id, blind, together, context, models: {a, b} (not in blind mode)}
  phase    {slot, state}: "unloading" (making room / freeing the first model), "loading", "answering"
  delta    {slot, text, thinking}: throttled pieces of the answer (turns.py)
  result   {slot, metrics} (blind: {slot, stopped} only; the numbers come with the vote)
  error    {slot, text}: that model failed; the other one still answers
  yielded  {}: a chat turn started, the run stopped to leave the GPU to it
  done     {run_id, votable, restored: {unloaded, reloaded, skipped}}

The two answers run one after the other, A then B, each with the GPU to itself (a shared GPU would halve both speeds and
spoil the comparison); on a small GPU the first model is unloaded before the second loads (memory.py). Each answer takes
a ticket of the model queue (engine/llm/catalogue/model_queue.py) like a chat turn, and the residency policy counts the
run as a turn, so background jobs wait for it. Whatever happens (stop, error, closed page), the loaded models are put
back as they were and the chat's chosen model is never touched (no setting is written).
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from engine.core.i18n import localization_fields, msg
from engine.llm.model_arena import turns
from engine.llm.model_arena.memory import EMBEDDING_HINTS, MB, ArenaMemory
from engine.llm.model_arena.request import ArenaRequest, Refused
from engine.llm.model_arena.votes import ArenaVotes

if TYPE_CHECKING:
    from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

QUEUE_PARTY = "model-arena"           # the arena's place in the model queue (its own party, like one more chat)
SLOTS = ("a", "b")


def arena_models(models: list[Any]) -> list[Any]:
    """The models the arena offers: Ollama's local chat models (no embedding model, nothing remote)."""
    return [m for m in models if getattr(m, "source", "") == "ollama" and "embedding" not in (m.capabilities or [])
            and not any(hint in m.name.lower() for hint in EMBEDDING_HINTS)]


async def check(services: "ModelAccess", request: ArenaRequest, chat_running: bool) -> tuple[Any, Any]:
    """The two models' ModelInfo, or Refused before anything is loaded."""
    if chat_running:
        raise Refused(409, msg("A chat turn is running: the Model Arena waits until it ends"))
    holders = getattr(getattr(services.ollama, "gpu", None), "background_holders", None) or []
    if holders:
        raise Refused(409, msg("A training run holds the GPU: stop or finish it first"))
    if request.model_a == request.model_b:
        raise Refused(400, msg("Choose two different models"))
    offered = {m.name: m for m in arena_models(await services.models.list_models())}
    for name in (request.model_a, request.model_b):
        if name not in offered:
            raise Refused(400, msg("Model not available for the Model Arena: {name}", name=name))
    if not await services.ollama.is_available():
        raise Refused(503, msg("Ollama is not running"))
    return offered[request.model_a], offered[request.model_b]


def think_flag(info: Any, wanted: bool) -> bool | None:
    return bool(wanted) if getattr(info, "has_thinking", False) else None


async def ticket(services: "ModelAccess", model: str, user_id: str | None, party: str = QUEUE_PARTY):
    """The model queue's ticket for one answer (the engine's own queue, made as a chat turn would make it; party: the
    caller's place in it, the arena's own by default; PC-5.3's evaluation gate has its own)."""
    queue = getattr(services, "model_queue", None)
    if queue is None and hasattr(services, "settings"):
        from engine.llm.catalogue.model_queue import queue_for
        queue = queue_for(services)
    if queue is None:
        return None, None
    return queue, await queue.acquire(model, user_id, conversation_id=party)


async def run(services: "ModelAccess", request: ArenaRequest, infos: tuple[Any, Any], emit: Callable[[dict], None],
              stop: asyncio.Event, chat_running: Callable[[], bool], *, user_id: str | None = None,
              store: ArenaVotes | None = None, gpu_probe: Callable[[], Awaitable[Any]] | None = None,
              throttle_s: float = turns.THROTTLE_S, sample_s: float = turns.SAMPLE_S,
              memory: ArenaMemory | None = None, clock: Callable[[], float] = time.monotonic) -> dict:
    """Runs the two answers and emits every event; returns the final `done` event."""
    run_id = uuid.uuid4().hex[:12]
    names = {"a": request.model_a, "b": request.model_b}
    info_of = dict(zip(SLOTS, infos))
    memory = memory or ArenaMemory(services)
    residency = getattr(services, "residency", None)
    results: dict[str, dict] = {}
    yielded = False
    if residency is not None:
        residency.turn_started()                   # background jobs wait for the run
    try:
        await memory.snapshot((names["a"], names["b"]))
        together = await memory.together()
        emit({"type": "start", "run_id": run_id, "blind": request.blind, "together": together,
              "context": request.context_tokens(), **({} if request.blind else {"models": dict(names)})})
        previous = ""
        for slot in SLOTS:
            if stop.is_set():
                break
            if chat_running():
                yielded = True
                emit({"type": "yielded"})
                break
            name = names[slot]
            if previous and not together and await memory.free(previous):
                emit({"type": "phase", "slot": slot, "state": "unloading"})
            if await memory.make_room(name):
                emit({"type": "phase", "slot": slot, "state": "unloading"})
            loaded = await memory.entry(name)
            context = max(request.context_tokens(), int(loaded.context or 0)) if loaded else request.context_tokens()
            planned = await memory.planned_mb(info_of[slot], context)
            emit({"type": "phase", "slot": slot, "state": "answering" if loaded else "loading"})
            results[slot] = await _one(services, request, slot, name, info_of[slot], context, emit, stop,
                                       chat_running, user_id, gpu_probe, throttle_s, sample_s, clock)
            results[slot].update({"warm": loaded is not None, "context": context, "planned_mb": planned,
                                  **await _resident_numbers(memory, name)})
            if results[slot].get("stopped") == "chat":
                yielded = True
            emit({"type": "result", "slot": slot,
                  **({"stopped": results[slot].get("stopped", ""), "failed": "error" in results[slot]}
                     if request.blind else {"metrics": results[slot]})})
            previous = name
            if yielded:
                emit({"type": "yielded"})
                break
    finally:
        try:
            restored = await memory.restore(chat_running())
        finally:
            if residency is not None:
                residency.turn_finished()
    votable = all(slot in results and "error" not in results[slot] and not results[slot].get("stopped")
                  for slot in SLOTS)
    if votable and store is not None:
        await asyncio.to_thread(store.save_run, run_id, names["a"], names["b"], request.blind, results)
    done = {"type": "done", "run_id": run_id, "votable": votable and store is not None, "restored": restored}
    emit(done)
    return done


async def _one(services: "ModelAccess", request, slot, name, info, context, emit, stop, chat_running, user_id, gpu_probe,
               throttle_s, sample_s, clock) -> dict:
    """One answer under its model-queue ticket; a failure becomes the slot's error, never the run's."""
    def should_stop() -> str:
        return "owner" if stop.is_set() else "chat" if chat_running() else ""

    queue, held = await ticket(services, name, user_id)
    try:
        return await turns.answer(services.ollama, name, request.messages(), request.options(context),
                                  think_flag(info, request.think), emit, slot, should_stop, gpu_probe,
                                  throttle_s=throttle_s, clock=clock, sample_s=sample_s)
    except Exception as exc:                       # Ollama refused or failed: the other model still answers
        logger.warning("Model Arena: %s failed: %s", name, exc)
        text = str(exc) or type(exc).__name__
        emit({"type": "error", "slot": slot, "text": text, **localization_fields(text)})
        return {"error": text}
    finally:
        if queue is not None:
            await queue.release(held)


async def _resident_numbers(memory: ArenaMemory, name: str) -> dict:
    entry = await memory.entry(name)
    if entry is None or not entry.size:
        return {}
    return {"size_mb": entry.size // MB, "model_vram_mb": entry.size_vram // MB,
            "gpu_percent": round(100 * entry.size_vram / entry.size)}
