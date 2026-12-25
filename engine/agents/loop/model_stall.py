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

A slow read is not a stall (live 2026-12-19: Inkling-2-Mini with its experts in RAM read ~48 prompt tokens/s, a 55k
prompt needed ~19 minutes and was aborted at 600 s, ten minutes wasted):
  - the limit is at least STALL_MARGIN x the call's estimated time to first token (loop.prefill_estimate_s, measured
    prefill speed: engine/agents/loop/prefill_budget.py);
  - at the limit, a backend that tells its progress (CarlEgid's llama-server, GET /slots) and has read more of the
    prompt since the last check is still reading: the wait goes on by CHECK_EVERY_S, checked again then.
Before the retry on another model, CarlEgid's OWN server of the failed model is stopped (never another program's:
OllamaClient.unload_model -> LlamaCppBackend.unload, alias names included) and the planner forgets its cached memory
reading, so the fallback's context is planned on the freed VRAM (the same day: the stalled server kept 6.1 GB and
qwen3.5:4b ran 77% on the CPU at 3.3 tokens/s).
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import httpx

from engine.core.i18n import msg
from engine.llm.backends.interruptions import BackendInterrupted, ModelTimeoutError
from engine.llm.residency import contention
from engine.tools.framework.base import plan_mode_allows

if TYPE_CHECKING:
    from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

LOW_SHARE = 10                    # % of the model in GPU memory, at or below: not really on the GPU
FREE_SHARE = 0.5                  # of the GPU's memory free: the model would have fitted
CHECK_EVERY_S = 60.0
STALL_MARGIN = 1.5                # a call estimated to read its prompt for E s is not judged stalled before E x this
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
    read_tokens: int | None = None    # prompt tokens the backend said it had read at the last check (None = unknown)
    probed: bool = False              # the limit was once extended to compare a first reading with a second

    def abort(self, stalled: ModelStalled) -> None:
        self.stalled = stalled
        self.scope.reschedule(asyncio.get_running_loop().time())

    def converted(self, exc: Exception) -> Exception:
        if not isinstance(exc, TimeoutError):
            return exc
        if self.stalled is None and getattr(self.scope, "expired", bool)():    # the scope's own time: the turn's end
            from engine.agents.loop.chat_budget import DeadlineCut
            return DeadlineCut("model step stopped at the time limit of the turn")
        return self.stalled if self.stalled is not None else exc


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


def first_token_limit(loop: Any, limit_s: float) -> float:
    """agent.first_token_limit_s, raised to STALL_MARGIN x the call's estimated time to first token (0 = off)."""
    estimate = float(getattr(loop, "prefill_estimate_s", 0) or 0)
    if limit_s <= 0 or estimate * STALL_MARGIN <= limit_s:
        return limit_s
    logger.info("First-token limit of %s raised to %d s: reading its prompt is estimated at %d s",
                loop._config.model.name, int(estimate * STALL_MARGIN), int(estimate))
    return estimate * STALL_MARGIN


async def still_reading(loop: Any, guard: StallGuard) -> bool:
    """The backend has read more of the prompt since the last check (False when it cannot tell: as before)."""
    dispatch = getattr(loop._services.ollama, "dispatch", None)
    progress = getattr(dispatch, "prefill_progress", None)
    if progress is None:
        return False
    try:
        tokens = await progress(loop._config.model.name)
    except Exception as exc:                          # a help: the rule as before
        logger.debug("Prefill progress not read: %s", exc)
        return False
    before, guard.read_tokens = guard.read_tokens, tokens
    return tokens is not None and before is not None and tokens > before


async def watch(loop: Any, first_chunk: asyncio.Event, waited: float, guard: StallGuard) -> None:
    """After the warning: the rule above until the first token. `waited`: seconds since the call started."""
    stall_s = float(loop._agent_setting("first_token_stall_s", 0) or 0)
    limit_s = first_token_limit(loop, float(loop._agent_setting("first_token_limit_s", 0) or 0))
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
        before = guard.read_tokens
        reading = await still_reading(loop, guard)
        first_look = before is None and guard.read_tokens is not None and not guard.probed
        if limit_s > 0 and waited >= limit_s and (reading or first_look):
            # still reading (or a first reading to compare with): not a stall, checked again in CHECK_EVERY_S
            guard.probed = True
            logger.info("%s is still reading its prompt after %d s (%s tokens so far): not a stall",
                        loop._config.model.name, int(waited), guard.read_tokens)
            limit_s = waited + CHECK_EVERY_S
            continue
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


async def lighter_model(loop: Any) -> Any | None:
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


async def free_own_memory(services: ModelAccess, model: str) -> None:
    """
    The memory CarlEgid's own copy of `model` holds is freed (its llama-server stopped, also under an alias; Ollama
    asked to unload it) and the planner reads the memory again, so the next plan sees the freed VRAM. Never a process
    CarlEgid did not start: the backend stops only the server it runs.
    """
    try:
        await services.ollama.unload_model(model)
    except Exception as cause:
        logger.debug("%s not unloaded: %s", model, cause)
    freed = getattr(getattr(services, "memory_planner", None), "memory_freed", None)
    if freed is not None:
        freed()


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
    await free_own_memory(services, failed)        # the next call loads it again, or the GPU is free for the other
    target = await lighter_model(loop) if kind == TIMEOUT else None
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


__all__ = ["CPU", "DISCONNECTED", "FREE_SHARE", "LOW_SHARE", "STALL_MARGIN", "TIMEOUT", "ModelStalled", "StallGuard",
           "failure_kind", "first_token_limit", "free_own_memory", "lighter_model", "prepare_retry", "retry_allowed",
           "side_effects_done", "still_reading", "watch", "wrong_placement"]
