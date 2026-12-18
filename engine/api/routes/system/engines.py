"""
The engine selector's routes (engines.selector, engine/llm/engines/): the engines, each model's engine per user, and
the colibrì / vLLM / Strata servers CarlEgid starts and stops itself. Nothing of the selector is imported until a
route is called; with the selector off the routes read (the engines, a model's options) and never change anything
(409).

  GET  /api/engines                  owner: each engine (installed, switched on, running, VRAM, the process CarlEgid
                                     owns) and whether "auto" is calibrated on this machine; with
                                     engines.runtime_coordinator on, "runtime": every runtime's state (RT-2);
                                     "loads" (RT-5): per model, the starts measured (load seconds, the causes the
                                     measures show, the advice, the newest profile) and the page-cache warmer's state
  POST /api/engines/{name}/start     owner: colibrì / vLLM / Strata started with remote_models.<name>.start_command
  POST /api/engines/{name}/stop      (CarlEgid's other GPU models leave first; another program's model on Ollama: not
                                     started); stopped only when CarlEgid started it
  GET  /api/models/{model}/engine    the signed-in user's (or the local owner's) own choice for the model, today's
  PUT  /api/models/{model}/engine    engine and every engine's option with the reason when it cannot serve these
                                     weights ("other_file": what differs when the engine reads another file of the
                                     model, a twin or a Strata pack; "target" and "weights": the stable mapping of
                                     RT-3, the runtime id and the identity of the file each engine reads), and where
                                     the model stands ("state": configured / startable / loaded / ready); PUT {engine: auto | ollama | llamacpp | colibri |
                                     vllm | strata}, refused (409) when the selector is off or that engine cannot serve
                                     the model. A user connected from the network gets colibrì, vLLM and Strata as
                                     unavailable (never theirs)
  GET  /api/engines/proposals        owner: the calibration (block E2: running, last run, why it stopped) and its
                                     proposals ("this engine is faster for these weights: use it?"), the open first;
                                     a proposal back to the engine an accepted one replaced, when the accepted engine
                                     now measures slower, names that accepted proposal ("replaces")
  POST /api/engines/proposals/{id}/accept    owner: the proposal's engine written as his choice for the model (the
  POST /api/engines/proposals/{id}/dismiss   same check as PUT .../engine); dismissed = not proposed again until an
                                     engine's build changes. 409 with the selector off or a proposal already decided
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from engine.api.contracts import Contract, typed
from engine.api.dependencies import get_access, get_services, require_owner
from engine.core.service_views import ModelAccess, ModelJobs

router = APIRouter(tags=["models"])


class EngineRow(Contract):
    name: str
    label: str
    installed: bool
    enabled: bool
    running: bool
    models: list[str]
    vram_mb: int | None
    owned: dict[str, Any] | None    # the process CarlEgid started (pid, model_id ...); None = not CarlEgid's
    reason: str


class Engines(Contract):
    selector: bool                  # engines.selector
    calibrated: bool                # "auto" reads a calibration of this machine (False = today's choice)
    engines: list[EngineRow]
    runtime: dict[str, Any] | None = None   # engines.runtime_coordinator on: each runtime's state, capabilities,
                                            # requests, the turns' reservations, the last release (None = off)
    loads: dict[str, Any] | None = None     # RT-5: {"enabled", "models": per model load_s / causes / advice / last,
                                            # "page_cache_warm": the warmer's state} (engine/llm/engines/load_causes.py)


class EngineOptionRow(Contract):
    engine: str
    label: str
    available: bool
    reason: str
    target: str                     # the model name these weights have on that engine
    running: bool | None
    startable: bool
    other_file: str = ""            # it reads another file of the model (a twin, a Strata pack): what differs
    weights: str = ""               # the identity of the file it reads (gguf:<fingerprint> | hf:<folder>; "" = not read)


class ModelEngine(Contract):
    model: str
    selector: bool
    preference: str                 # auto | ollama | llamacpp | colibri | vllm | strata
    today: str                      # the engine today's code uses for it ("" = not one of the selector's)
    options: list[EngineOptionRow]
    state: str = ""                 # configured | startable | loaded | ready ("" = none of them; model_states.py)
    state_reason: str = ""          # why it is not further along ("" = ready)


class EngineChange(BaseModel):
    engine: str = Field(max_length=20)


class EngineOutcome(Contract):
    ok: bool
    engine: str
    reason: str
    started: bool
    model_id: str
    cold: bool = False                 # its model loads at the next request (started now, or a Strata unloaded)


class Proposal(Contract):
    id: str
    model: str                      # the model the proposal is for
    engine: str                     # the faster engine
    target: str                     # the name these weights have on it
    today: str                      # the engine used today
    status: str                     # open | accepted | dismissed
    created_at: float
    gain: dict[str, Any]            # decode_pct, ttft_delta_s, prompt_pct, turn_gain_s, extra_load_s, break_even_turns
    measured: dict[str, Any]        # engine -> ttft_s, decode_tps, prompt_tps, load_s, measured_at, build


class Proposals(Contract):
    selector: bool
    calibration: dict[str, Any]     # enabled, running, model, engine, last_run_at, last_outcome, stopped_because ...
    proposals: list[Proposal]


def _selector(services: ModelAccess):
    from engine.llm.engines.registry import selector_of

    return selector_of(services)


@router.get("/api/engines", dependencies=[Depends(require_owner)], **typed(Engines))
async def engines(services: ModelAccess = Depends(get_services)):
    from engine.llm.engines.routing import calibrated
    from engine.llm.speeds import inference_metrics

    selector = _selector(services)
    coordinator = getattr(selector, "_coordinator", None)            # RT-2 (None: off, nothing imported)
    return {"selector": selector.on, "calibrated": calibrated(), "engines": await selector.engines(),
            "runtime": coordinator.snapshot() if coordinator is not None else None,
            "loads": await asyncio.to_thread(_loads, services, list(inference_metrics.metrics().loads))}


def _loads(services: ModelAccess, live: list[dict]) -> dict[str, Any]:
    """RT-5: the measured starts per model (this machine's when its key is known) and the page-cache warmer."""
    import sys

    from engine.llm.engines import load_causes, load_profile
    from engine.llm.speeds import machine

    engines = getattr(services.settings, "engines", None)
    profiles = load_profile.recent(services.settings.paths.data_dir, machine._MACHINE[0] if machine._MACHINE else "",
                                   live)
    warm = sys.modules.get("engine.llm.engines.page_cache_warm")
    warmer = warm.warmer() if warm is not None else None
    return {"enabled": load_profile.enabled(engines),
            "models": load_causes.summary(profiles, getattr(engines, "page_cache_budget_mb", None)),
            "page_cache_warm": warmer.state() if warmer is not None else
            {"enabled": bool(getattr(engines, "page_cache_warm", False)), "running": False, "last": None}}


async def _server_action(services: ModelAccess, name: str, start: bool) -> dict:
    from engine.llm.engines import SERVERS

    if name not in SERVERS:
        raise HTTPException(status_code=404, detail=f"{name}: only colibri, vllm and strata are started and stopped "
                                                    f"here")
    selector = _selector(services)
    if not selector.on:
        raise HTTPException(status_code=409, detail="The engine selector is off (engines.selector)")
    outcome = await (selector.lifecycle.ensure(name) if start else selector.lifecycle.stop(name))
    if outcome.ok and start:
        from engine.api.routes.system.model_providers import ensure_backend

        backend = ensure_backend(services)              # its models listed now (remote_models.<name> switched on)
        if backend is not None and name in backend.endpoints:
            await backend.probe(name)
            services.models.sync_extra()
    return outcome.to_dict()


@router.post("/api/engines/{name}/start", dependencies=[Depends(require_owner)], **typed(EngineOutcome))
async def start_engine(name: str, services: ModelAccess = Depends(get_services)):
    return await _server_action(services, name, True)


@router.post("/api/engines/{name}/stop", dependencies=[Depends(require_owner)], **typed(EngineOutcome))
async def stop_engine(name: str, services: ModelAccess = Depends(get_services)):
    return await _server_action(services, name, False)


def _permitted(services: ModelAccess, access: Any, model: str) -> None:
    """FEAT-19: a user who is not the owner reaches only the models his groups allow (as in the model list)."""
    if access.restricted:
        from engine.security.auth.user_groups import allowed

        permitted = allowed(services, access.user_id, "model")
        if permitted is not None and model not in permitted:
            raise HTTPException(status_code=404, detail=f"Model not available: {model}")


async def _model_engine(services: ModelAccess, access: Any, model: str) -> dict:
    selector = _selector(services)
    _permitted(services, access, model)
    kind = await selector.kind(model)
    if not kind and await services.models.get(model) is None:
        raise HTTPException(status_code=404, detail=f"Model not available: {model}")
    options = await selector.options(model, restricted=access.restricted)
    from engine.llm.engines.model_states import state

    where = await state(selector, model, kind)
    return {"model": model, "selector": selector.on, "preference": selector.preferences.get(access.user_id, model),
            "today": selector.today(model, kind) if kind else "", "options": [option.to_dict() for option in options],
            "state": where.state, "state_reason": where.reason}


@router.get("/api/models/{model:path}/engine", **typed(ModelEngine))
async def model_engine(model: str, services: ModelAccess = Depends(get_services), access: Any = Depends(get_access)):
    return await _model_engine(services, access, model)


@router.put("/api/models/{model:path}/engine", **typed(ModelEngine))
async def set_model_engine(model: str, body: EngineChange, services: ModelAccess = Depends(get_services),
                           access: Any = Depends(get_access)):
    from engine.llm.engines import AUTO, CHOICES

    selector = _selector(services)
    if not selector.on:
        raise HTTPException(status_code=409, detail="The engine selector is off (engines.selector)")
    if body.engine not in CHOICES:
        raise HTTPException(status_code=400, detail=f"Unknown engine {body.engine}: one of {', '.join(CHOICES)}")
    _permitted(services, access, model)
    if body.engine != AUTO:
        option = await selector.option(model, body.engine, restricted=access.restricted)
        if not option.available:
            raise HTTPException(status_code=409, detail=f"{option.label} cannot serve {model}: {option.reason}")
    try:
        await asyncio.to_thread(selector.preferences.set, access.user_id, model, body.engine)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return await _model_engine(services, access, model)


def _proposals(services: ModelJobs) -> dict:
    from engine.llm.engines.calibration import calibrator_of

    calibrator = calibrator_of(services)
    return {"selector": _selector(services).on, "calibration": calibrator.status(), "proposals": calibrator.listing()}


@router.get("/api/engines/proposals", dependencies=[Depends(require_owner)], **typed(Proposals))
async def engine_proposals(services: ModelJobs = Depends(get_services)):
    return _proposals(services)                 # a small file read (its mtime cached)


async def _decide(services: ModelJobs, access: Any, proposal_id: str, accept: bool) -> dict:
    from engine.llm.engines.calibration import calibrator_of

    if not _selector(services).on:
        raise HTTPException(status_code=409, detail="The engine selector is off (engines.selector)")
    try:
        await calibrator_of(services).decide(proposal_id, accept, access.user_id)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"No such proposal: {proposal_id}") from None
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return _proposals(services)                 # a small file read (its mtime cached)


@router.post("/api/engines/proposals/{proposal_id}/accept", dependencies=[Depends(require_owner)],
             **typed(Proposals))
async def accept_proposal(proposal_id: str, services: ModelJobs = Depends(get_services),
                          access: Any = Depends(get_access)):
    return await _decide(services, access, proposal_id, True)


@router.post("/api/engines/proposals/{proposal_id}/dismiss", dependencies=[Depends(require_owner)],
             **typed(Proposals))
async def dismiss_proposal(proposal_id: str, services: ModelJobs = Depends(get_services),
                           access: Any = Depends(get_access)):
    return await _decide(services, access, proposal_id, False)
