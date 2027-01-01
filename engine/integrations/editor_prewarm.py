"""
Pre-warm when an editor panel opens (PC-2.4, docs/research/2026-12-09-editor-first-token.md): VS Code, JetBrains and
the ACP editors call POST /api/editor/prewarm when a chat panel opens, so that the first answer does not wait for its
model to load. OFF by default (residency.prewarm_on_open): the GPU and Ollama are shared with other programs.

No existing route fits: GET /api/conversations/{id}/warm-state only reads (it never loads a model), and the chat bar's
ON switch (POST /api/ollama/power) starts Ollama and may evict the loaded model. This one, when on, loads the model of
the next turn (the one the editor names, else the chat's own, else the one the start-up warms) with the start-up's
loader (engine/app/warm_up.py load_model, evict=False), in the background, and only when nothing is busy:

  - not an installed Ollama model (a remote one, a model of another engine), or the engine selector is on (the model
    may run on another engine): nothing to load here;
  - already loaded: nothing to do (its expiry is not touched);
  - CarlEgid busy: a turn running or ended less than residency.idle_seconds ago, a benchmark holding the quiet mode,
    a generation running or waiting, a background GPU job (a training run's lease), a model request in progress;
  - another program using Ollama right now (its model in /api/ps used by someone else, or a process connected to it);
  - the model does not fit beside the loaded ones (residency.fits_alongside): loading it would evict one;
  - a pre-warm already loading (any model: one at a time, two loads together could evict each other).

It never unloads or evicts a model: a model CarlEgid did not load is never touched. The answer comes at once:
{state: off | loaded | loading | skipped, model, reason}.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from engine.core.service_views import ModelAccess, ModelTools, SettingsView

logger = logging.getLogger(__name__)

AUTO = "auto"
_loading: dict[str, asyncio.Task] = {}          # model -> its background load (at most one)


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "residency", None), "prewarm_on_open", False))


def next_model(services: SettingsView, requested: str | None, conversation: dict | None, messages: list[dict]) -> str:
    """The model the next turn will most likely use."""
    if requested and requested != AUTO:
        return requested
    chosen = (conversation or {}).get("model")
    if chosen and chosen != AUTO:
        return str(chosen)
    answered = next((m.get("model") for m in reversed(messages) if m.get("role") == "assistant" and m.get("model")),
                    None)
    if answered:
        return str(answered)
    from engine.app.warm_up import warm_up_model_name

    return warm_up_model_name(services)


def _busy(services: ModelAccess, residency: Any) -> str:
    """Why CarlEgid or the GPU is busy now ("" = idle)."""
    return gpu_busy(services) if residency.is_idle() else "a chat turn is running or ended a moment ago"


def gpu_busy(services: ModelAccess) -> str:
    """What CarlEgid itself is doing on the GPU now ("" = nothing). Also for engine/app/model_choice.py."""
    gpu = getattr(getattr(services, "ollama", None), "gpu", None)
    if gpu is not None:
        if gpu.generation_busy:
            return "an image, video or music generation holds the GPU"
        if gpu.background_holders:
            return "a background GPU job is running (" + ", ".join(gpu.background_holders) + ")"
        if gpu.requests_in_progress:
            return "a model request is in progress"
    return ""


async def other_program(services: ModelAccess, residency: Any, model: str) -> str:
    """Another program using the same Ollama right now ("" = nobody)."""
    from engine.llm.residency.external_turns import keep_alive_seconds, others_in_use
    from engine.llm.residency.ollama_clients import foreign_requests

    ollama = getattr(services, "ollama", None)
    busy = others_in_use(await residency.loaded(), model, getattr(ollama, "warm", None),
                         keep_alive_s=keep_alive_seconds(getattr(ollama, "_keep_alive", None)))
    if busy:
        return f"another program is using {busy[0]}"
    clients = await asyncio.to_thread(foreign_requests, getattr(ollama, "_base_url", ""))
    return f"another program is using Ollama ({clients[0].name})" if clients else ""


async def _load(services: ModelTools, model: str) -> None:
    from engine.app.warm_up import load_model

    started = time.monotonic()
    residency = services.residency
    try:
        # evict=False: load_model checks again that it fits; a turn that starts meanwhile stops a second load
        loaded = await load_model(services, model, evict=False, still_idle=residency.is_idle)
        logger.info("Pre-warm on panel open: %s %s in %.1f s", model, "loaded" if loaded else "not loaded",
                    time.monotonic() - started)
    except Exception as exc:                       # noqa: BLE001 - a help: the turn loads its model as before
        logger.warning("Pre-warm on panel open: %s not loaded: %r", model, exc)
    finally:
        _loading.pop(model, None)


async def prewarm(services: ModelTools, requested: str | None = None, conversation: dict | None = None,
                  messages: list[dict] | None = None) -> dict[str, str]:
    """The decision (module docstring); a load, when decided, runs in the background. Never raises: Ollama down or
    unreadable is a skip (the turn loads its model as before)."""
    if not enabled(services.settings):
        return {"state": "off", "model": "", "reason": "residency.prewarm_on_open is off"}
    model = ""
    try:
        model = next_model(services, requested, conversation, messages or [])
        return await _decide(services, model)
    except Exception as exc:                       # noqa: BLE001 - a help, never an error for the editor
        logger.debug("Pre-warm on panel open: %s not decided: %r", model, exc)
        return {"state": "skipped", "model": model, "reason": f"the state of Ollama could not be read ({exc})"}


async def _decide(services: ModelTools, model: str) -> dict[str, str]:
    def skipped(reason: str) -> dict[str, str]:
        logger.debug("Pre-warm on panel open: %s skipped (%s)", model, reason)
        return {"state": "skipped", "model": model, "reason": reason}

    if getattr(getattr(services.settings, "engines", None), "selector", False):
        return skipped("the engine selector is on: the model may run on another engine")
    info = await services.models.get(model)
    if info is None or getattr(info, "source", "") != "ollama":
        return skipped("not an installed Ollama model")
    if _loading:                                   # one pre-warm at a time: two loads together could evict each other
        return {"state": "loading", "model": next(iter(_loading)), "reason": "already loading"}
    residency = getattr(services, "residency", None)
    if residency is None or not getattr(residency, "enabled", True):
        return skipped("residency.enabled is off: whether loading would evict a model cannot be told")
    residency.invalidate()                         # /api/ps read again: the decision is on the state of now
    if await residency.is_resident(model):
        return {"state": "loaded", "model": model, "reason": ""}
    reason = _busy(services, residency) or await other_program(services, residency, model)
    if reason:
        return skipped(reason)
    if not await residency.fits_alongside(model):
        return skipped("it does not fit beside the loaded models: loading it would evict one")
    if _loading:                                   # another panel's request decided while this one was checking
        return {"state": "loading", "model": next(iter(_loading)), "reason": "already loading"}
    _loading[model] = asyncio.create_task(_load(services, model))
    return {"state": "loading", "model": model, "reason": ""}
