"""
The CPU lane (TODO.md 3a / LAUNCH PLAN L2.2; server.light_lane, off by default): a LIGHT turn that would wait for
the GPU held by another turn's model it cannot share it with is answered at once on the CPU instead of queueing.

Measured (P2-10's concurrent scenario, 2026-10-25): a one-line question of a second chat waited the whole coding
turn, 320 s, against 8.8 s alone; the owner's own turn waited 280-330 s behind a qwen3-coder:30b coding turn on 8 GB.
Nothing else fits beside a 30B MoE on an 8 GB GPU, so the lane is the CPU (Ollama's num_gpu 0, the model in RAM).

WHAT IS LIGHT (all of it): a conversation turn (no project open in the chat, not a coding request, not plan mode, not
a custom agent, not autonomous), not complex, a message of at most LIGHT_WORDS words, no attachment. Its lane model: the turn's own model when its file
is at most LANE_MAX_GB (a small model reads fine on the CPU), else server.light_lane_model if it is installed and
small enough; else no lane (the turn queues as before).
NEVER A MODEL ON THE GPU: num_gpu 0 goes with the model's NAME (every call on it, while the lane holds it) and Ollama
keeps one copy of a model, so the lane never takes a model a running turn uses: the turn's own model busy with another
chat's turn (one model, two chats: the beside lane's case, server.light_lane_beside) or a light_lane_model another
turn runs on the GPU. Each refusal of a light turn that would wait is logged with its reason ("CPU lane: not used").
A LANE TURN IS LEAN: no tools (on the CPU the prompt's reading dominates: 19 tool definitions are ~8 000 tokens,
minutes of CPU prefill), and the user sees why ("answering on the CPU while <model> is busy: slower, no tools").
The model runs with num_gpu 0 for as long as the lane holds it (on_cpu, read by memory_planner.options_for); the
lane ends with the turn (release). Whether the lane is faster than waiting is MEASURED by the whole-request
benchmark before it is switched on (the target: p90 at most 3x the idle time).
"""

from __future__ import annotations

import logging
import threading
from typing import Any

from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

LIGHT_WORDS = 40
LANE_MAX_GB = 6.0
OFF_VALUES = ("off", "false", "no", "0", "")

_lock = threading.Lock()
_held: dict[str, int] = {}               # model -> lane turns using it now


def enabled(settings: Any) -> bool:
    value = getattr(getattr(settings, "server", None), "light_lane", "off")
    if isinstance(value, bool):
        return value
    return str(value or "off").strip().lower() not in OFF_VALUES


def light(text: str, request: Any, *, coding: bool, project: bool, complex_task: bool, agent: bool) -> bool:
    """A light conversation turn (see the module docstring); every signal known before the model is waited for."""
    if coding or project or complex_task or agent or getattr(request, "plan_mode", False):
        return False
    if getattr(request, "autonomous", False) or getattr(request, "attachments", None):
        return False
    return 0 < len(str(text or "").split()) <= LIGHT_WORDS


def _small(model: Any) -> bool:
    size = float(getattr(model, "size_bytes", 0) or 0)
    return 0 < size <= LANE_MAX_GB * 1024 ** 3


async def lane_model(services: ModelAccess, turn_model: Any) -> Any | None:
    """The model the lane answers with (the turn's own when small, else server.light_lane_model), or None."""
    if _small(turn_model):
        return turn_model
    name = str(getattr(services.settings.server, "light_lane_model", "") or "")
    if not name:
        return None
    found = await services.models.get(name)
    return found if found is not None and _small(found) else None


def hold(model: str) -> None:
    with _lock:
        _held[model] = _held.get(model, 0) + 1


def release(model: str | None) -> None:
    if not model:
        return
    with _lock:
        left = _held.get(model, 0) - 1
        if left > 0:
            _held[model] = left
        else:
            _held.pop(model, None)


def on_cpu(model: str) -> bool:
    return _held.get(model, 0) > 0


def _running(queue: Any, model: str) -> bool:
    """A turn runs on `model` now (its num_gpu 0 would move that turn to the CPU too); False when it cannot tell."""
    running_on = getattr(queue, "running_on", None)
    return bool(running_on is not None and running_on(model))


def applied(model: str, options: dict) -> dict:
    """memory_planner.options_for's result with num_gpu 0 while a lane turn holds the model (else as it is)."""
    return {**options, "num_gpu": 0} if on_cpu(model) else options


async def reroute(services: ModelAccess, turn: Any, request: Any, *, coding: bool, project: bool) -> bool:
    """
    Before the model queue: a light turn that would wait for another model goes to the CPU lane (turn.model replaced
    by the lane model, held on the CPU, turn.cpu_lane set; the caller skips the queue). False: nothing changed.
    """
    if not enabled(services.settings) or not light(turn.user_text, request, coding=coding, project=project,
                                                   complex_task=bool(turn.complex_task), agent=turn.agent_def is not None):
        return False
    from engine.llm.catalogue.model_queue import queue_for

    queue = queue_for(services)
    blocking = await queue.would_wait(turn.model.name, request.user_id, turn.conversation_id)
    if not blocking:
        return False                                  # nothing to wait for
    if blocking == turn.model.name:
        logger.info("CPU lane: not used: %s is busy with another chat's turn on the GPU (the lane never takes a "
                    "running model)", blocking)
        return False
    model = await lane_model(services, turn.model)
    if model is None:
        logger.info("CPU lane: not used: %s is too big for the CPU and no small server.light_lane_model is "
                    "installed", turn.model.name)
        return False
    if _running(queue, model.name):
        logger.info("CPU lane: not used: %s is running another turn on the GPU", model.name)
        return False
    hold(model.name)
    turn.model, turn.cpu_lane = model, True
    logger.info("CPU lane: a light turn on %s instead of waiting for %s", model.name, blocking)
    if turn.recorder is not None:
        turn.recorder.decision("cpu_lane", f"answered on the CPU instead of waiting for {blocking}", model=model.name)
    return True
