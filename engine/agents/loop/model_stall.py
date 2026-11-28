"""
A model that stopped answering, in a chat turn (mixin-free helpers of model_call.py and the first-token watchdog).

Audit 2026-10-31: six error traces, four of the owner's turns unanswered, and 13 turns with no first token for 10-15
minutes. Cause of the 0% placement, from the Ollama journal: after the 09:07 boot of 2026-10-27 GPU discovery found
no device (the NVIDIA device files were not ready, nvidia-persistenced failed the same second), Ollama ran CPU-only
until it stopped at 17:21; the machine's shutdown is also the "Server disconnected" of that evening.

THE ABORT RULE, from the 1 883 calls and 254 slow_first_token events of data/traces (GPU 8 GB):
  - share in GPU <= LOW_SHARE% while at least FREE_SHARE of the GPU memory is free: wrong placement. 12 events, first
    token 584-808 s or never, except one at 140 s (qwen3.5:4b, 3%). The low shares that are healthy had the memory
    full (lfm2.5:24b at 3% with 1.3-1.9 GB free: 100-147 s), and 38-42% in GPU reaches 730 s and is never judged;
  - no first token by agent.first_token_limit_s (600 s): a loaded model read that slowly in 0.5% of the calls.
Checked from agent.first_token_stall_s (120 s) on, once a minute. Never judged: a model not loaded yet, a turn that
chose the CPU (num_gpu 0, the CPU lane), a call waiting for an image generation.

A call is aborted ONLY when it can be retried (retry_allowed): the main chat loop, once per turn, no tool with side
effects run in the turn. The rest of the wait stays as it was. The retry repeats the step: on the same model after a
reload, or on the fast / default model after a timeout. The retried call is never aborted: on a CPU-only Ollama it
still answers, as slowly as before. A second failure ends the turn (engine/agents/chat/failure_note.py).
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any

import httpx

from engine.core.i18n import msg
from engine.llm.backends.interruptions import BackendInterrupted, ModelTimeoutError
from engine.llm.residency import contention
from engine.tools.framework.base import plan_mode_allows

logger = logging.getLogger(__name__)

LOW_SHARE = 10                    # % of the model in GPU memory, at or below: not really on the GPU
FREE_SHARE = 0.5                  # of the GPU's memory free: the model would have fitted
CHECK_EVERY_S = 60.0
SERVER_BACK_S = 30.0              # a server that dropped the connection gets this long to come back
CPU, TIMEOUT, DISCONNECTED = "cpu", "timeout", "disconnected"


class ModelStalled(RuntimeError):
    """The call was aborted while waiting for the first token (kind: CPU or TIMEOUT)."""

    def __init__(self, kind: str, text: str):
        super().__init__(text)
        self.kind = kind


@dataclass
class StallGuard:
    """Lets the watchdog end the wait of the streaming call (a cancellation would read as the user's Stop)."""

    cpu_by_choice: bool = False
    scope: Any = None                 # the asyncio.timeout() around the stream
    stalled: ModelStalled | None = None

    def abort(self, stalled: ModelStalled) -> None:
        self.stalled = stalled
        self.scope.reschedule(asyncio.get_running_loop().time())

    def converted(self, exc: Exception) -> Exception:
        return self.stalled if self.stalled is not None and isinstance(exc, TimeoutError) else exc


def failure_kind(exc: BaseException) -> str:
    """CPU / TIMEOUT / DISCONNECTED for a failure of the model server, "" for anything else (never retried)."""
    if isinstance(exc, ModelStalled):
        return exc.kind
    if isinstance(exc, (ModelTimeoutError, httpx.TimeoutException)):
        return TIMEOUT
    if isinstance(exc, (BackendInterrupted, httpx.TransportError)):
        return DISCONNECTED
    return ""


def wrong_placement(diagnosis: contention.Diagnosis) -> bool:
    """The model is loaded, (almost) nothing of it is on the GPU, and the GPU had the room: see the module docstring."""
    return bool(diagnosis.loaded and diagnosis.vram_percent is not None and diagnosis.vram_percent <= LOW_SHARE
                and diagnosis.gpu_total_mb and (diagnosis.gpu_free_mb or 0) >= FREE_SHARE * diagnosis.gpu_total_mb)


def side_effects_done(loop: Any) -> bool:
    """Files changed, helpers run, or any tool that is not read-only called in this turn, even a failed call."""
    if getattr(loop, "modified_files", None) or getattr(loop, "external_steps", 0):
        return True
    known = {**getattr(loop, "_hidden_tools", {}), **getattr(loop, "_tools", {})}
    return any(not plan_mode_allows(known.get(name)) for name, _ in getattr(loop, "tool_log", ()))


def retry_allowed(loop: Any) -> bool:
    return bool(loop._agent_setting("model_failure_retry", False) and loop._config.stream_to_user
                and not loop._model_retried and not side_effects_done(loop))


async def watch(loop: Any, first_chunk: asyncio.Event, waited: float, guard: StallGuard) -> None:
    """After the warning: the rule above until the first token. `waited`: seconds since the call started."""
    stall_s = float(loop._agent_setting("first_token_stall_s", 0) or 0)
    limit_s = float(loop._agent_setting("first_token_limit_s", 0) or 0)
    if stall_s <= 0 and limit_s <= 0:
        return
    while True:
        wake = limit_s if stall_s <= 0 else stall_s if waited < stall_s else waited + CHECK_EVERY_S
        wake = min(wake, limit_s) if limit_s > 0 else wake
        try:
            await asyncio.wait_for(first_chunk.wait(), max(0.0, wake - waited))
            return
        except asyncio.TimeoutError:
            waited = wake
        stalled = await _verdict(loop, guard, waited, stall_s, limit_s)
        if stalled is not None and not first_chunk.is_set() and retry_allowed(loop):
            logger.warning("Model call aborted: %s", stalled)
            loop._trace.event("model_stalled", str(stalled), failure=stalled.kind, waited_s=round(waited, 1))
            guard.abort(stalled)
            return
        if limit_s > 0 and waited >= limit_s:
            return                                   # no retry possible: it goes on until the server's own timeout


async def _verdict(loop: Any, guard: StallGuard, waited: float, stall_s: float, limit_s: float) -> ModelStalled | None:
    model = loop._config.model.name
    ollama = loop._services.ollama
    if getattr(getattr(ollama, "gpu", None), "generation_busy", False):
        return None                                  # an image generation holds the GPU: the call has not started
    if stall_s > 0 and not guard.cpu_by_choice:
        try:
            diagnosis = await contention.diagnose(ollama, model, waited)
        except Exception as exc:
            logger.debug("GPU/memory diagnosis failed: %s", exc)
        else:
            if wrong_placement(diagnosis):
                return ModelStalled(CPU, f"{model} is {diagnosis.vram_percent}% in GPU memory with "
                                         f"{diagnosis.gpu_free_mb} MB free, no first token after {int(waited)} s")
    if limit_s > 0 and waited >= limit_s:
        return ModelStalled(TIMEOUT, f"{model}: no first token after {int(waited)} s")
    return None


async def _server_back(ollama: Any) -> None:
    available = getattr(ollama, "is_available", None)
    deadline = time.monotonic() + SERVER_BACK_S
    while available is not None and time.monotonic() < deadline and not await available():
        await asyncio.sleep(2.0)


async def _lighter_model(loop: Any) -> Any | None:
    """The fast or the default model when it is another model and it is installed."""
    services = loop._services
    settings = services.settings
    names = (getattr(getattr(services, "router", None), "fast_model", None) or settings.router.fast_model,
             settings.ollama.default_model)
    for name in names:
        if name and name != loop._config.model.name:
            found = await services.models.get(name)
            if found is not None:
                return found
    return None


async def _sized_for(loop: Any, target: Any, options: dict) -> dict:
    """The step's options with the context of the model that takes over (raised to the prompt by the client)."""
    services = loop._services
    try:
        planned = await services.memory_planner.options_for(target, services.context_builder.context_window(target))
        return {**options, "num_ctx": planned["num_ctx"]}
    except Exception as exc:
        logger.debug("Context of %s not planned: %s", target.name, exc)
        return {name: value for name, value in options.items() if name != "num_ctx"}


async def prepare_retry(loop: Any, exc: Exception, message_id: str, options: dict) -> tuple[str, dict] | None:
    """
    The one retry of the turn, or None when `exc` is raised as it is. A second BackendInterrupted is not retried: that
    was already the step's second attempt. Returns (message id of the new segment, options of the call).
    """
    kind = failure_kind(exc)
    if not kind or isinstance(exc, BackendInterrupted) or not retry_allowed(loop):
        return None
    loop._model_retried = True
    services, failed = loop._services, loop._config.model.name
    if kind == DISCONNECTED:
        await _server_back(services.ollama)
    try:
        await services.ollama.unload_model(failed)   # the next call loads it again, or frees the GPU for the other
    except Exception as cause:
        logger.debug("%s not unloaded: %s", failed, cause)
    target = await _lighter_model(loop) if kind == TIMEOUT else None
    if target is not None:
        loop._adopt_model(target)
        options = await _sized_for(loop, target, options)
    detail = f"{failed} ({kind}): retried on {target.name if target else 'the same model, reloaded'}"
    logger.warning("Model failure, step asked again: %s", detail)
    loop._trace.event("model_retry", detail, failure=kind, error=f"{type(exc).__name__}: {exc}"[:300])
    recorder = getattr(loop, "task_recorder", None)
    if recorder is not None:
        recorder.decision("model_retry", detail)
    segment, loop.failed_segment = loop.failed_segment, None
    message_id = await loop._restart_segment(segment[0] if segment else message_id)
    await loop._ctx.status(msg("The model is not answering: trying once more on {model}", model=target.name) if target
                           else msg("The model is not answering: reloading it and trying once more"))
    return message_id, options


__all__ = ["CPU", "DISCONNECTED", "FREE_SHARE", "LOW_SHARE", "TIMEOUT", "ModelStalled", "StallGuard", "failure_kind",
           "prepare_retry", "retry_allowed", "side_effects_done", "watch", "wrong_placement"]
