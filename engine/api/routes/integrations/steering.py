"""
Routes of the optional directional steering backend (engine/llm/activation_steering).

Owner only (Settings > Steering): worker environment, steered models (HF folder, direction file,
scales, layers, quantization, device), available direction files, and the research lab: build a
direction from prompts (POST /build) and compare scales (POST /sweep), both streamed as Server-Sent
Events; closing the stream stops the job. Nothing is installed or downloaded.
Chat toolbar (live_router): read / change the live scale of a steered model, applied from the next
token of a running answer (like ds4's /steer F).
"""

import asyncio
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.integrations import SteeredModelView, SteeringScale, SteeringStatus
from engine.api.dependencies import get_services, require_owner
from engine.security.auth.access_policy import Access
from engine.core import stream_events
from engine.core.i18n import msg
from engine.llm.activation_steering.backend import SteeringError
from engine.llm.activation_steering.model_files import ModelFolderError
from engine.core.service_views import ModelAccess

router = APIRouter(prefix="/api/steering", tags=["models"], dependencies=[Depends(require_owner)])
live_router = APIRouter(prefix="/api/steering", tags=["models"])


class SteeredModelRequest(BaseModel):
    name: str
    path: str
    direction: str = ""
    ffn_scale: float = 1.0
    attn_scale: float = 0.0
    quantization: str = "none"
    device: str = "auto"
    dtype: str = "auto"
    max_context: int = 8192
    schedule: Any = None
    layers: str = ""
    previous_name: str | None = None


class BuildRequest(BaseModel):
    model: str
    name: str
    targets: list[str]
    contrasts: list[str]
    component: str = "ffn"
    pair_normalize: bool = False
    orthogonalize: bool = True
    overwrite: bool = False


class SweepRequest(BaseModel):
    model: str
    prompts: list[str]
    scales: list[float] | str = "-1,-0.5,0,0.5,1,2"
    tokens: int = 160
    layers: str | None = None


class ScaleRequest(BaseModel):
    model: str
    ffn: float | None = None
    attn: float | None = None
    reset: bool = False


def _backend(services: ModelAccess):
    if services.steering is None:
        raise HTTPException(status_code=404, detail=msg("The steering backend is not available"))
    return services.steering


def free_plain_name(name: str, taken: set[str]) -> str:
    """A plain model's name (no direction, FEAT-3) that no other source lists: '<name>', else '<name>-hf', '-hf2'...

    Ollama lists its models with their tag, so '<name>' is taken by '<name>' or '<name>:latest' of another source.
    """
    def used(candidate: str) -> bool:
        return candidate in taken or f"{candidate}:latest" in taken

    if not used(name):
        return name
    for number in range(1, 100):
        candidate = f"{name}-hf" if number == 1 else f"{name}-hf{number}"
        if not used(candidate):
            return candidate
    return f"{name}-hf{len(taken)}"


def _describe(backend, item) -> dict:
    data = {**item.to_dict(), "scales": backend.scales(item.name), "error": None, "folder": None, "vram": None}
    try:
        folder = backend.folder(item.path)
        data["folder"] = folder.to_dict()
        data["vram"] = backend.vram_estimate(item, folder)   # INF-9: with the layers kept in bf16 (when free)
        backend.validate(item)
    except (ModelFolderError, ValueError) as exc:
        data["error"] = str(exc)
    return data


@router.get("", **typed(SteeringStatus))
async def steering_status(services: ModelAccess = Depends(get_services)):
    backend = _backend(services)
    return {
        "environment": await backend.probe(),
        "models": [_describe(backend, item) for item in backend.models()],
        "directions": backend.list_directions(),
        "directions_dir": str(backend.directions_dir),
        "worker": backend.status(),
    }


@router.post("/probe")
async def probe_environment(services: ModelAccess = Depends(get_services)):
    return await _backend(services).probe(refresh=True)


@router.put("/models", **typed(SteeredModelView))
async def save_model(body: SteeredModelRequest, services: ModelAccess = Depends(get_services)):
    backend = _backend(services)
    data = body.model_dump(exclude={"previous_name"})
    if not body.direction.strip():
        # Listed under its plain name (no ':steered' without a direction): never the name of a model another source
        # lists, so a chat that names an Ollama / llama.cpp model is never routed to this folder
        from engine.llm.activation_steering.backend import model_name
        known = services.models.known_names() or set()
        data["name"] = free_plain_name(model_name(body.name or Path(body.path).name),
                                       known - {item.name for item in backend.models()})
    # The folder's files are read before the worker ever loads it (security review gap #4): a pickle that would run
    # code is refused here; the worker never passes trust_remote_code, so a repository's own code never runs
    from engine.security.model_scan import before_load
    refusal = (await asyncio.to_thread(before_load, body.path, None))["refusal"] if Path(body.path).is_dir() else ""
    if refusal:
        raise HTTPException(status_code=400, detail=refusal)
    try:
        item = await backend.save_model(data, previous_name=body.previous_name)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=exc.args[0] if exc.args else str(exc)) from exc
    services.models.sync_extra()
    return _describe(backend, item)


@router.delete("/models/{name}")
async def delete_model(name: str, services: ModelAccess = Depends(get_services)):
    backend = _backend(services)
    if not await backend.delete_model(name):
        raise HTTPException(status_code=404, detail=msg("Model not found: {name}", name=name))
    services.models.sync_extra()
    return {"deleted": name}


def _lab_response(start) -> StreamingResponse:
    """Runs the checks of a lab job now (clear HTTP errors), then streams its events as Server-Sent Events."""
    try:
        events: AsyncIterator[dict] = start()
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=msg("Model not found: {name}", name=exc.args[0])) from exc
    except SteeringError as exc:
        raise HTTPException(status_code=409, detail=exc.args[0]) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0] if exc.args else str(exc)) from exc

    async def stream():
        try:
            async for event in events:
                kind = event.pop("type", "event")                   # the worker's "done" carries the result
                yield stream_events.StreamEvent("complete" if kind == "done" else kind, event).to_sse()
        except SteeringError as exc:
            yield stream_events.error(exc.args[0]).to_sse()
        yield stream_events.done().to_sse()

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/build")
async def build_direction(body: BuildRequest, services: ModelAccess = Depends(get_services)):
    """Builds a direction with the steered model ("progress" events, then "complete" with path and shape)."""
    backend = _backend(services)
    return _lab_response(lambda: backend.build_direction(
        body.model, body.name, body.targets, body.contrasts, body.component, body.pair_normalize,
        body.orthogonalize, body.overwrite))


@router.post("/sweep")
async def sweep_scales(body: SweepRequest, services: ModelAccess = Depends(get_services)):
    """Greedy answers of every prompt at every scale: one "result" event per (prompt, scale), then "complete"."""
    backend = _backend(services)
    return _lab_response(lambda: backend.sweep(body.model, body.prompts, body.scales, body.tokens, body.layers))


@live_router.get("/scale", **typed(SteeringScale))
async def get_scale(model: str, services: ModelAccess = Depends(get_services)):
    scales = _backend(services).scales(model)
    if not scales:
        raise HTTPException(status_code=404, detail=msg("Model not found: {name}", name=model))
    return {"model": model, **scales}


@live_router.post("/scale", **typed(SteeringScale))
async def set_scale(body: ScaleRequest, _: Access = Depends(require_owner), services: ModelAccess = Depends(get_services)):
    """The live scale is shared by every chat using the model: only the owner changes it."""
    try:
        scales = await _backend(services).set_live_scale(body.model, body.ffn, body.attn, reset=body.reset)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=msg("Model not found: {name}", name=body.model)) from exc
    return {"model": body.model, **scales}
