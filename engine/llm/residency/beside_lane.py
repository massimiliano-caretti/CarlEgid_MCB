"""
The beside lane (TODO.md 3a / AR-17; server.light_lane_beside, off by default): a LIGHT turn that would wait for the
GPU held by another turn's model is answered at once beside that turn, before the CPU lane (cpu_lane.py) is tried,
instead of queueing.

Measured (P2-10's concurrent scenario, 2026-10-25): a one-line question of a second chat waited the whole coding
turn, 320 s against 8.8 s alone: its chat model (lfm2.5:24b) cannot sit beside qwen3-coder:30b on 8 GB.

server.light_lane_beside:
  off    (default; also false) nothing changes.
  slot   (also true; the owner's choice, 2026-10-29) the light turn runs on the SAME model the busy turn holds, in a
         parallel request slot of the server (parallel_slot.py: same model name, same options, its KV reserved at the
         load; never another model, never a load, never an eviction). No spare slot (one slot per model, every slot
         busy, turns waiting, the model not loaded, a slot context below the light budget): the turn queues as before.
  model  SWITCHED OFF by the owner (2026-10-29: "do not use a second model": RAM/VRAM are always saturated, the memory
         is better spent on a larger main model), kept, not deleted: a small SECOND model known to stay loaded on the
         GPU beside the running ones replaces the turn's model. The candidates, in order: server.light_lane_beside_models,
         or else the router's fast model and server.light_lane_model; each one installed, not the turn's own model; the
         first one the model queue says fits beside every other running turn's model (ModelQueue.fits_beside: the
         residency policy's can_coexist True; "cannot tell" is a no).
WHAT IS LIGHT: cpu_lane.light (a short conversation question, nothing else); a conversation turn of a chat in fast
mode (engine/agents/strategy/fast_mode.py) too, whatever its length (the slot's context still has to hold it). Either way the turn then takes the queue as
any turn (it starts at once, and the turns after it see it running).
Whether it is faster than waiting is MEASURED with the concurrent scenario before it is switched on (L2.2: p90 of a
light question with the GPU busy at most 3x its idle time; eval/off_status.yaml names the A/B of the slot).
"""

from __future__ import annotations

import logging
from typing import Any

from engine.llm.residency import cpu_lane, parallel_slot
from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

OFF, SLOT, MODEL = "off", "slot", "model"
SLOT_VALUES = ("slot", "true", "on", "auto", "yes")


def mode(settings: Any) -> str:
    """server.light_lane_beside: off (also false and anything unknown) | slot (also true) | model (switched off)."""
    value = getattr(getattr(settings, "server", None), "light_lane_beside", OFF)
    if isinstance(value, bool):
        return SLOT if value else OFF
    value = str(value or OFF).strip().lower()
    return SLOT if value in SLOT_VALUES else MODEL if value == MODEL else OFF


def enabled(settings: Any) -> bool:
    return mode(settings) != OFF


def candidates(settings: Any, own: str) -> list[str]:
    """The models tried, in order (see the module docstring), without the turn's own model."""
    server = getattr(settings, "server", None)
    named = [str(name) for name in (getattr(server, "light_lane_beside_models", None) or []) if name]
    if not named:
        named = [str(getattr(getattr(settings, "router", None), "fast_model", "") or ""),
                 str(getattr(server, "light_lane_model", "") or "")]
    return [name for name in dict.fromkeys(named) if name and name != own]


async def reroute(services: ModelAccess, turn: Any, request: Any, *, coding: bool, project: bool) -> bool:
    """
    Before the CPU lane and the model queue: a light turn that would wait for another model runs beside it, in a
    parallel slot of that model (slot) or on a small model that fits beside it (model, switched off); turn.model
    replaced, turn.beside_lane = the models it runs beside. False: nothing changed.
    """
    if not enabled(services.settings) or not (cpu_lane.light(
            turn.user_text, request, coding=coding, project=project, complex_task=bool(turn.complex_task),
            agent=turn.agent_def is not None) or _fast_conversation(request, turn, coding=coding, project=project)):
        return False
    from engine.llm.catalogue.model_queue import queue_for

    queue = queue_for(services)
    blocking = await queue.would_wait(turn.model.name, request.user_id, turn.conversation_id)
    if not blocking or blocking == turn.model.name:
        return False                                  # nothing to wait for, or the same model busy: no lane
    if mode(services.settings) == SLOT:
        return await _parallel_slot(services, queue, turn, blocking)
    for name in candidates(services.settings, turn.model.name):
        model = await services.models.get(name)
        if model is None or getattr(model, "source", "ollama") not in ("ollama", "steered"):
            continue
        beside = await queue.fits_beside(name, request.user_id, turn.conversation_id)
        if not beside:
            continue
        logger.info("Beside lane: a light turn on %s beside %s instead of waiting for it (was %s)", name, beside,
                    turn.model.name)
        if turn.recorder is not None:
            turn.recorder.decision("beside_lane", f"answered beside {beside} instead of waiting with "
                                                  f"{turn.model.name}", model=name)
        turn.model, turn.beside_lane = model, beside
        return True
    return False


def _fast_conversation(request: Any, turn: Any, *, coding: bool, project: bool) -> bool:
    """A conversation turn of a chat in fast mode: it may take a spare slot like a light one (any length)."""
    return bool(getattr(request, "fast_mode", False)) and not (
        coding or project or turn.complex_task or turn.agent_def is not None or getattr(request, "plan_mode", False))


async def _parallel_slot(services: ModelAccess, queue: Any, turn: Any, blocking: str) -> bool:
    """slot: the light turn on the busy model itself, in a spare slot (parallel_slot.admit), else nothing changes."""
    if queue.has_waiting():                           # "earlier turns": first come, first served
        return False
    model = await services.models.get(blocking)
    if model is None or getattr(model, "source", "ollama") not in ("ollama", "steered"):
        return False
    admission = await parallel_slot.admit(services, queue, blocking,
                                          parallel_slot.light_budget(services, turn.model.name))
    if not admission.ok:
        return False
    logger.info("Beside lane: a light turn in a parallel slot of %s instead of waiting for it (was %s; %s)", blocking,
                turn.model.name, admission.describe())
    if turn.recorder is not None:
        turn.recorder.decision("beside_lane", f"answered in a parallel slot of {blocking} instead of waiting for it "
                                              f"with {turn.model.name}", model=blocking, slots=admission.slots,
                               slot_ctx=admission.slot_ctx, light_ctx=admission.light_ctx,
                               slot_kv_mb=round(admission.slot_kv_bytes / parallel_slot.MB),
                               extra_kv_mb=round(admission.extra_bytes / parallel_slot.MB))
    turn.model, turn.beside_lane = model, blocking
    # Never a reload for this turn: its context is capped to the slot's (the planner reads the cap; the context phase
    # trims its tools or sends it back to the queue when its prompt does not fit: leave_slot)
    turn.beside_slot_ctx = int(admission.slot_ctx)
    turn.slot_cap_token = parallel_slot.cap_turn(admission.slot_ctx)
    return True


async def leave_slot(runner: Any, turn: Any, request: Any, emit: Any) -> None:
    """
    A light slot turn whose prompt does not fit the slot (parallel_slot.fit_light_tools): it gives up the slot and
    waits in the queue until the model has no other turn running, then runs as any turn (never a reload under the busy
    turn). The cap is lifted: alone on the model, its context is planned as usual.
    """
    parallel_slot.uncap_turn(turn.slot_cap_token)
    turn.slot_cap_token, turn.beside_slot_ctx = None, 0
    await runner._release_model(turn.model_ticket)
    turn.model_ticket = None
    if turn.recorder is not None:
        turn.recorder.decision("beside_lane", f"prompt larger than the parallel slot of {turn.model.name}: queued",
                               model=turn.model.name)
    # the queue's own "waiting for the model" status tells the user (ChatRunner._wait_for_model)
    turn.model_ticket = await runner._wait_for_model(turn.model.name, request, emit, turn.recorder,
                                                     turn.conversation_id, alone=True)
