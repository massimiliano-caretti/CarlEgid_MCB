"""
Hugging Face and MLX folders of the models folder (UNS-27, Settings > Models > Model folders): owner only. Nothing is
installed or downloaded from here; nothing runs without the owner's consent to the exact plan.

  GET  /api/models/folders                  the folders (exact parameters, dtype, size, chat or why not, converted),
                                            the tools this computer has, the types each route makes, MLX's status
                                            ("not available here" off Apple silicon), the conversions in memory
  GET  /api/models/folders/plan             ?folder=&route=gguf|ollama&type=: commands, output beside the source, its
                                            size, the disk needed and free, the estimated time, problems, a token
  POST /api/models/folders/convert          {folder, route, type, token, consent: true}: the plan runs (low priority)
  GET  /api/models/folders/stream           the conversions as an event stream (at most one event a second)
  POST /api/models/folders/jobs/{id}/stop   ends a conversion; its partial file goes to the Trash
  POST /api/models/folders/serve            {gguf}: the converted GGUF as llamacpp.local_models.<name>, written into
                                            config/settings.local.yaml (a backup first), served after a restart
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from engine.api.contracts import Contract, typed
from engine.api.contracts.chat import Ok
from engine.api.dependencies import get_services, require_owner
from engine.core.i18n import localization_fields, msg
from engine.core.service_views import ModelAccess

router = APIRouter(prefix="/api/models/folders", tags=["models"], dependencies=[Depends(require_owner)])
THROTTLE_S, KEEPALIVE_S = 1.0, 20.0
BACKUP_TAG = "model-folders"


class ConvertBody(BaseModel):
    folder: str = Field(max_length=300)
    route: str = Field(max_length=20)
    type: str = Field(max_length=20)
    token: str = Field(max_length=64)
    consent: bool = False


class ServeBody(BaseModel):
    gguf: str = Field(max_length=4000)


class FoldersView(Contract):
    models_dir: str
    folders: list[dict[str, Any]]           # hf_folder.HfFolder + chat + problem {text, key, params}
    tools: dict[str, Any]                   # tools.ConversionTools
    types: dict[str, list[str]]             # route -> the types it makes here
    default_type: str
    listed_in_menu: bool
    mlx: dict[str, Any]                     # {available, python, reason}
    jobs: list[dict[str, Any]]              # jobs.ConversionJob.public()


class Served(Contract):
    name: str
    written: bool
    backup: str | None


def localized(text: Any) -> dict:
    return {"text": str(text), **localization_fields(text)}


def _folder_row(found) -> dict:
    data = found.to_dict()
    data["problem"] = localized(found.problem) if found.problem else None
    data["chat"] = found.chat
    return data


def _find_tools(settings: Any, server_binary: str | None = None):
    from engine.llm.loaders.tools import find_tools

    try:
        from engine.domains.science.mlresearch import load_train_lora
        lora = load_train_lora()                        # the training export's llama.cpp search, reused
    except Exception:                                   # the training scripts missing: the PATH and the setting only
        lora = None
    return find_tools(settings, lora, server_binary=server_binary)


def _server_binary(services: ModelAccess) -> str | None:
    """The llama-server CarlEgid runs (llamacpp.binary, else the build it picked): llama-quantize ships beside it."""
    backend = getattr(services, "llamacpp", None)
    try:
        return backend.binary() if backend is not None else None
    except Exception:                                   # no build found: the PATH and the settings only
        return None


async def _tools(services: ModelAccess):
    return await asyncio.to_thread(lambda: _find_tools(services.settings, _server_binary(services)))


_jobs: Any = None


def jobs_for(services: ModelAccess):
    """The engine's conversion jobs (made on first use): partial files to the Trash, the model list refreshed."""
    global _jobs
    from engine.llm.loaders.jobs import ConversionJobs
    from engine.storage.trash import Trash

    data_dir = Path(services.settings.paths.data_dir)
    if _jobs is None or _jobs.speeds_file.parent != data_dir / "model_conversions":
        trash = Trash.for_services(services)

        def to_trash(path: Path) -> bool:
            return trash.keep(path, reason="partial model conversion stopped", source="model_folders") is not None

        async def refreshed() -> None:
            await services.models.refresh()

        _jobs = ConversionJobs(data_dir / "model_conversions" / "speeds.json", trash=to_trash, on_done=refreshed,
                               low_priority=bool(services.settings.model_folders.low_priority))
    return _jobs


@router.get("", **typed(FoldersView))
async def folders(services: ModelAccess = Depends(get_services)):
    from engine.llm.loaders.folders import folders_of
    from engine.llm.loaders.mlx import mlx_status
    from engine.llm.loaders.plan import GGUF, OLLAMA, types_for

    found = await asyncio.to_thread(folders_of(services).scan)
    tools = await _tools(services)
    status = mlx_status(services.settings)
    return {"models_dir": str(services.settings.paths.models_dir), "folders": [_folder_row(item) for item in found],
            "tools": tools.to_dict(), "types": {GGUF: types_for(GGUF, tools), OLLAMA: types_for(OLLAMA, tools)},
            "default_type": services.settings.model_folders.gguf_type,
            "listed_in_menu": bool(services.settings.model_folders.scan),
            "mlx": {**status, "reason": localized(status["reason"]) if status["reason"] else None},
            "jobs": jobs_for(services).listed()}


async def _plan(services: ModelAccess, folder: str, route: str, kind: str) -> dict:
    from engine.llm.loaders.folders import folders_of
    from engine.llm.loaders.plan import make_plan, read_speeds

    found = await asyncio.to_thread(folders_of(services).folder, folder)
    if found is None:
        raise HTTPException(status_code=404, detail=msg("Model folder not found: {name}", name=folder))
    tools = await _tools(services)
    speeds = read_speeds(Path(services.settings.paths.data_dir) / "model_conversions" / "speeds.json")
    return await asyncio.to_thread(make_plan, found, tools, route, kind, speeds)


def _public(plan: dict) -> dict:
    return {**plan, "problems": [localized(item) for item in plan["problems"]],
            "notes": [localized(item) for item in plan["notes"]]}


@router.get("/plan", **typed(dict[str, Any]))
async def plan(folder: str = Query(max_length=300), route: str = Query("gguf", max_length=20),
               type: str = Query("", max_length=20), services: ModelAccess = Depends(get_services)):
    return _public(await _plan(services, folder, route, type or services.settings.model_folders.gguf_type))


@router.post("/convert", **typed(dict[str, Any]))
async def convert(body: ConvertBody, services: ModelAccess = Depends(get_services)):
    if not body.consent:
        raise HTTPException(status_code=400, detail=msg("A conversion runs only with your consent to its plan"))
    found = await _plan(services, body.folder, body.route, body.type)
    if found["token"] != body.token:
        raise HTTPException(status_code=409, detail=msg("The plan changed since you read it: read it again"))
    if found["problems"]:
        raise HTTPException(status_code=409, detail=found["problems"][0])
    try:
        return jobs_for(services).start(found).public()
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=exc.args[0]) from None


async def updates(jobs: Any, throttle_s: float = THROTTLE_S, keepalive_s: float = KEEPALIVE_S):
    """The conversions' events of one listener (ends when the client goes: Starlette cancels it)."""
    while True:
        changed = jobs.changed()                        # taken before the list: no change is missed
        yield f"data: {json.dumps({'jobs': jobs.listed()}, ensure_ascii=False)}\n\n"
        while True:
            try:
                await asyncio.wait_for(changed.wait(), timeout=keepalive_s)
                break
            except asyncio.TimeoutError:
                yield ": keepalive\n\n"
        await asyncio.sleep(throttle_s)                 # progress lines coming together make one event


@router.get("/stream")
async def stream(services: ModelAccess = Depends(get_services)):
    return StreamingResponse(updates(jobs_for(services)), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/jobs/{job_id}/stop", **typed(Ok))
async def stop(job_id: str, services: ModelAccess = Depends(get_services)):
    if not jobs_for(services).stop(job_id):
        raise HTTPException(status_code=404, detail=msg("No conversion to stop"))
    return {"ok": True}


def _local_name(gguf: Path) -> str:
    return re.sub(r"[^a-z0-9._-]+", "-", gguf.stem.lower()).strip("-")


def _write_local_model(name: str, gguf: str, data_dir: Path) -> str | None:
    from engine.app.launch import config_file
    from engine.core.settings.config_files import local_config_path
    from engine.core.settings.local_edit import write_local_values

    try:
        backup = write_local_values([(("llamacpp", "local_models", name), {"gguf": gguf})],
                                    local_config_path(config_file()), data_dir / "settings_backups", BACKUP_TAG)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return str(backup) if backup else None


@router.post("/serve", **typed(Served))
async def serve(body: ServeBody, services: ModelAccess = Depends(get_services)):
    """A GGUF a conversion made (in a <folder>-GGUF folder of the models folder) as a local model of llama-server."""
    from engine.llm.catalogue.gguf_import import is_model
    from engine.llm.loaders.hf_folder import OUTPUT_SUFFIX

    gguf = Path(os.path.realpath(os.path.expanduser(body.gguf)))
    root = Path(os.path.realpath(services.settings.paths.models_dir))
    if (gguf.suffix != ".gguf" or not gguf.is_file() or gguf.parent.parent != root
            or not gguf.parent.name.endswith(OUTPUT_SUFFIX) or not is_model(gguf)):
        raise HTTPException(status_code=400, detail=msg("Not a GGUF a conversion made in the models folder"))
    name = _local_name(gguf)
    if name in (getattr(services.settings.llamacpp, "local_models", None) or {}):
        return {"name": name, "written": False, "backup": None}
    backup = await asyncio.to_thread(_write_local_model, name, str(gguf), Path(services.settings.paths.data_dir))
    return {"name": name, "written": True, "backup": backup}
