"""
Where a chat model stands with the engine that serves it (RT-3): configured, startable, loaded, ready. The model list
(engine/llm/catalogue/model_registry.py) knows only what is listed NOW, and a colibrì / vLLM / Strata server lists its
models only while it runs: a vLLM model whose server is stopped was refused before the engine selector could start
it (the 2026-12-12 trial: "Model not available: qwen3-1.7b@vllm"). The states keep the two apart:

  configured   a "<id>@<server>" name the settings give a server for (remote_models.<server> on, and its model_path
               / model_id, a colibrì import or a Strata run config serves that id), or a model of the list
  startable    configured, and CarlEgid can start its server with these weights now (lifecycle.plan: the selector
               on, the start command and the files there)
  loaded       its engine lists it now (the model list; a server's GET /v1/models)
  ready        loaded, and for a server CarlEgid started the checks after the start passed (readiness.py: served
               model, weights identity, tools, one real answer); a server another program started is ready as soon
               as it lists the model (as before)

The chat turn (engine/agents/chat/turn_phases/prepare.py) reads the model list first, exactly as before; only a name
the list does not hold is asked here (stand_in), with the selector on, and a startable server model becomes a
stand-in (startable_only) that the selector starts (routing._own_server). Nothing is read on a turn whose model is
listed. state() answers GET /api/models/{model}/engine. missing() is what a server's model lacks for the turn.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any

from engine.llm.engines import LABELS, LLAMACPP, OLLAMA, SERVERS
if TYPE_CHECKING:
    from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

CONFIGURED, STARTABLE, LOADED, READY = "configured", "startable", "loaded", "ready"
STATES = (CONFIGURED, STARTABLE, LOADED, READY)
NEEDED = ("tools",)                      # what a chat turn always needs of a server's model it moves to


@dataclass
class ModelState:
    model: str
    engine: str                          # the engine the model natively belongs to ("" = none of the selector's)
    state: str                           # one of STATES; "" = not a model of any configured engine
    reason: str = ""                     # why it is not further along ("" = it is ready)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _server_model(selector: Any, model: str) -> tuple[str, str]:
    """(server, id) of a "<id>@<server>" name of a server switched on; ("", "") otherwise."""
    engine = selector.server_of(model)
    return (engine, model.rpartition("@")[0]) if engine else ("", "")


def startable(selector: Any, model: str) -> tuple[bool, str]:
    """A server model CarlEgid can start now with the weights its name stands for: (True, "") or (False, why)."""
    engine, model_id = _server_model(selector, model)
    if not engine:
        return False, "not a model of colibrì, vLLM or Strata"
    if not selector.lifecycle.config(engine).enabled:
        return False, f"{LABELS[engine]} is off (remote_models.{engine}.enabled)"
    plan = selector.lifecycle.plan(engine, model_id)
    if isinstance(plan, str):
        return False, plan
    if not selector._configured_for(engine, model):
        return False, f"remote_models.{engine}.model_path does not serve {model_id}"
    return True, ""


def stand_in(services: ModelAccess, model: str) -> Any:
    """The ModelInfo a startable server model has before its server lists it (None = the selector off, or not
    startable): the capabilities its endpoint declares, marked startable_only. The chat turn asks it only for a name
    the model list does not hold (prepare.py)."""
    if not getattr(getattr(services.settings, "engines", None), "selector", False):
        return None
    from engine.llm.engines.registry import selector_of

    selector = selector_of(services)
    ok, reason = startable(selector, model)
    endpoint = getattr(getattr(services, "remote_models", None), "endpoints", {}).get(selector.server_of(model))
    if not ok or endpoint is None:
        logger.debug("%s is not startable: %s", model, reason or "its server is not attached")
        return None
    from engine.llm.backends.openai_compatible.endpoints import PROVIDER, REMOTE_SOURCE
    from engine.llm.catalogue.model_registry import ModelInfo

    capabilities = ((["tools"] if endpoint.tools else []) + (["vision"] if endpoint.vision else [])
                    + (["thinking"] if endpoint.reasoning else []))
    info = ModelInfo(name=model, source=REMOTE_SOURCE, provider=PROVIDER, stays_local=True, capabilities=capabilities,
                     context_length=int(endpoint.context_window or 0) or None)
    info.startable_only = True           # routing._own_server: its own server is started for the turn
    return info


async def state(selector: Any, model: str, kind: str) -> ModelState:
    """Where `model` stands (GET /api/models/{model}/engine; it asks the server's /health and /v1/models)."""
    listed = await selector._services.models.get(model)
    if kind in (OLLAMA, LLAMACPP):       # they load a listed model at its first request
        return ModelState(model, kind, READY if listed is not None else "",
                          "" if listed is not None else "not in the model list")
    if kind not in SERVERS:
        return ModelState(model, kind, READY if listed is not None else "",
                          "" if listed is not None else "not a model of the engine selector")
    life, model_id = selector.lifecycle, model.rpartition("@")[0]
    up = await life.probe.healthy(life.url(kind))
    served = await life.probe.served(life.url(kind), life._key(kind)) if up else []
    if up and (model_id in served or (not served and listed is not None)):
        owned = life.state(kind)
        check = (owned or {}).get("ready") if (owned or {}).get("model_id") == model_id else None
        if owned is not None and check is not None and not check.get("ok"):
            return ModelState(model, kind, LOADED, str(check.get("reason") or "not checked after its start"))
        return ModelState(model, kind, READY)
    can, why = startable(selector, model)
    if can:
        now = f"serves {', '.join(served)}" if served else "is not running" if not up else "does not list it"
        return ModelState(model, kind, STARTABLE, f"{LABELS[kind]} {now}: started at its first turn")
    if life.config(kind).enabled and selector._configured_for(kind, model):
        return ModelState(model, kind, CONFIGURED, why)
    return ModelState(model, kind, "", why)


def missing(info: Any, found: Any, attachments: bool = False) -> str:
    """What the server's model `found` lacks for the turn asked of `info`: its tools, or the pictures of a message
    with attachments; "" = nothing."""
    have = set(getattr(found, "capabilities", None) or [])
    wanted = set(getattr(info, "capabilities", None) or [])
    lacking = [name for name in NEEDED if name in wanted and name not in have]
    if attachments and "vision" in wanted and "vision" not in have:
        lacking.append("vision")
    return f"lacks {' and '.join(lacking)}" if lacking else ""


__all__ = ["CONFIGURED", "LOADED", "ModelState", "READY", "STARTABLE", "STATES", "missing", "stand_in", "startable",
           "state"]
