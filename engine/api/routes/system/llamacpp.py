"""
Routes of the optional llama.cpp backend (Settings > Models): detection status per model, the per-model opt-in and
the llama.cpp switches (UNS-17). Owner only. Nothing is installed or downloaded from here.

  GET /api/llamacpp                                the status of every model
  GET /api/llamacpp/hardware                       the accelerator, every GPU card with its memory, the builds found,
                                                   the one in use and whether the computer needs one (STR-1: the
                                                   first-run guide asks this; no model is looked at)
  PUT /api/llamacpp/models    {model, enabled}     the opt-in of an Ollama model
  GET /api/llamacpp/switches                       mmap, mlock, the RAM prompt cache, context checkpoints, the slot
                                                   save across restarts, vision and each local model's GPU layers,
                                                   context, draft, default adapter and projector, in place of
                                                   hand-written llamacpp.extra_args (still honoured, last):
                                                   switch_settings.page_state
  GET  /api/llamacpp/update                       OWN-2: the latest official release's build for this computer (its
                                                   files, size, licence, whether it is newer); asked when the owner
                                                   presses "Check for an update", or by the first-run guide of a
                                                   computer with no usable build (hardware.computer_offer)
  POST /api/llamacpp/update   {bytes}              downloads and unpacks it after the owner's confirmation of that size
                                                   (engine/llm/backends/llamacpp/updates.py; a build already there is
                                                   never replaced); found at the next detection
  PUT /api/llamacpp/switches  {switches, models}   checked, written into config/settings.local.yaml as text (a backup
                                                   of the old file first, engine/core/settings/local_edit.py); applied
                                                   at the next start (POST /api/system/restart-when-idle)

A value this llama-server has no option for is never passed.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.owner_tools import (LlamaCppHardware, LlamaCppStatus, LlamaCppSwitches, LlamaCppUpdated,
                                              LlamaCppUpdateOffer)
from engine.api.dependencies import get_services, require_owner
from engine.core.i18n import msg
from engine.core.service_views import ModelAccess

router = APIRouter(prefix="/api/llamacpp", tags=["models"], dependencies=[Depends(require_owner)])


class EnableRequest(BaseModel):
    model: str
    enabled: bool


async def _chat_models(services: ModelAccess) -> list[str]:
    return [m.name for m in await services.models.list_models() if m.source == "ollama" and "embed" not in m.name]


@router.get("", **typed(LlamaCppStatus))
async def backend_status(services: ModelAccess = Depends(get_services)):
    if services.llamacpp is None:
        raise HTTPException(status_code=404, detail=msg("The llama.cpp backend is not available"))
    try:
        models = await _chat_models(services)
    except httpx.TransportError:                 # Ollama is off: this backend's own state still shows
        models = []
    return await services.llamacpp.status(models)


class UpdateRequest(BaseModel):
    bytes: int


@router.get("/hardware", **typed(LlamaCppHardware))
async def hardware_view(services: ModelAccess = Depends(get_services)):
    return await _backend(services).hardware_view(True)


async def _update_offer(services: ModelAccess) -> dict[str, Any]:
    from engine.llm.backends.llamacpp import updates
    from engine.llm.backends.llamacpp.hardware import computer_offer
    from engine.llm.backends.llamacpp.host_probe import HostProbe
    if services.llamacpp is None:
        raise HTTPException(status_code=404, detail=msg("The llama.cpp backend is not available"))
    found = await asyncio.to_thread(services.llamacpp.hardware, True)
    backend = found.choice.wanted or "cpu"
    try:
        release = await asyncio.to_thread(updates.latest_release)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=msg("The llama.cpp releases cannot be read: {error}",
                                                        error=str(exc)[:200])) from exc
    offer = await asyncio.to_thread(computer_offer, release, found, HostProbe())
    if offer is None:
        raise HTTPException(status_code=404, detail=msg("The latest llama.cpp release has no build for {backend} on "
                                                        "this system", backend=backend))
    return offer


@router.get("/update", **typed(LlamaCppUpdateOffer))
async def update_offer(services: ModelAccess = Depends(get_services)):
    return await _update_offer(services)


@router.post("/update", **typed(LlamaCppUpdated))
async def install_update(body: UpdateRequest, services: ModelAccess = Depends(get_services)):
    from engine.llm.backends.llamacpp import updates
    offer = await _update_offer(services)
    try:
        folder = await asyncio.to_thread(updates.install, offer, body.bytes)
    except (updates.UpdateError, OSError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await asyncio.to_thread(services.llamacpp.hardware, True)        # the new build is detected now
    return {"installed": offer["tag"], "folder": str(folder), "bytes": offer["bytes"]}


@router.put("/models")
async def set_model_enabled(body: EnableRequest, services: ModelAccess = Depends(get_services)):
    if services.llamacpp is None:
        raise HTTPException(status_code=404, detail=msg("The llama.cpp backend is not available"))
    if body.enabled and body.model not in await _chat_models(services):
        raise HTTPException(status_code=404, detail=msg("Model not found: {name}", name=body.model))
    await services.llamacpp.set_enabled(body.model, body.enabled)
    return {"model": body.model, "enabled": body.enabled}


# --------------------------------------------------------------------------- #
# The switches (UNS-17)
# --------------------------------------------------------------------------- #
BACKUP_TAG = "llamacpp-switches"
_versions: dict[str, str] = {}


class SwitchesBody(BaseModel):
    switches: dict[str, Any] = {}
    models: dict[str, dict[str, Any]] = {}


def _files():
    from engine.app.launch import config_file
    from engine.core.settings.config_files import local_config_path

    base = config_file()
    return base, local_config_path(base)


def _saved() -> dict:
    """The llamacpp section as the files say now (settings.yaml with settings.local.yaml over it)."""
    from engine.core.settings import load_raw_config

    section = load_raw_config(_files()[0]).get("llamacpp")
    return section if isinstance(section, dict) else {}


async def _version(binary: str) -> str:
    """The build of this llama-server ("b12359"), read once per binary file."""
    from engine.llm.backends.llamacpp.process import _mtime, _program_output

    key = f"{binary}:{_mtime(binary)}"
    if key not in _versions:
        try:
            text = (await _program_output([binary, "--version"], 15)).decode(errors="replace")
        except (OSError, asyncio.TimeoutError):
            text = ""
        build = re.search(r"build\s*:?\s*(\d+)", text)
        _versions[key] = f"b{build.group(1)}" if build else (text.strip().splitlines() or [""])[0][:80]
    return _versions[key]


async def _state(services: ModelAccess) -> dict:
    from engine.app import idle_restart
    from engine.llm.backends.llamacpp.server_args import ServerFeatures
    from engine.llm.backends.llamacpp.switch_settings import page_state

    backend = services.llamacpp
    binary = backend.binary()
    features = await backend.features(binary) if binary else ServerFeatures()
    version = await _version(binary) if binary else ""
    state = await asyncio.to_thread(page_state, _saved(), services.settings.llamacpp, features, binary, version,
                                    backend.local_status())
    return {**state, "settings_file": str(_files()[1]),
            "restart": idle_restart.status(services.settings.paths.data_dir)}


@router.get("/switches", **typed(LlamaCppSwitches))
async def switches_state(services: ModelAccess = Depends(get_services)):
    _backend(services)
    return await _state(services)


def _write(found: list, data_dir) -> str | None:
    import yaml

    from engine.core.settings.config_files import merge_config
    from engine.core.settings.local_edit import edited_text, write_local_values
    from engine.llm.backends.llamacpp.switch_settings import loadable

    base_path, local_path = _files()
    unsafe = msg("{file} is not in a shape CarlEgid can edit safely: nothing was written", file=local_path.name)
    try:
        text = local_path.read_text(encoding="utf-8") if local_path.exists() else ""
        base = yaml.safe_load(base_path.read_text(encoding="utf-8")) if base_path.exists() else {}
        merged = merge_config(base or {}, yaml.safe_load(edited_text(text, found)) or {})
    except (OSError, ValueError, yaml.YAMLError):
        raise HTTPException(status_code=409, detail=unsafe) from None
    try:
        loadable(merged.get("llamacpp") or {})              # the engine must still start with it
    except ValueError:
        raise HTTPException(status_code=400, detail=msg("Invalid value for {field}", field="llamacpp")) from None
    try:
        backup = write_local_values(found, local_path, data_dir / "settings_backups", BACKUP_TAG)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return str(backup) if backup else None


@router.put("/switches", **typed(LlamaCppSwitches))
async def save_switches(body: SwitchesBody, services: ModelAccess = Depends(get_services)):
    from engine.llm.backends.llamacpp.switch_settings import changes

    _backend(services)
    try:
        found = changes(body.switches, body.models, _saved())
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=msg("Model not found: {name}", name=str(exc.args[0]))) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=msg("Invalid value for {field}", field=str(exc))) from None
    backup = await asyncio.to_thread(_write, found, services.settings.paths.data_dir) if found else None
    return {**await _state(services), "written": [".".join(keys[1:]) for keys, _ in found], "backup": backup}


def _backend(services: ModelAccess):
    if services.llamacpp is None:
        raise HTTPException(status_code=404, detail=msg("The llama.cpp backend is not available"))
    return services.llamacpp
