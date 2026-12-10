"""
The Training page (UNS-1, interface/js/components/training_page.js), owner only. Every action calls the SAME tool
operations as the chat (training/page_bridge.py: finetune_read plan / status, finetune_run start / resume / stop /
export through invoke_tool), so their safety holds here unchanged; start, resume and an export run need the page's
explicit confirmation (`confirm: true`, else 428 with what would be asked). A start while a run holds the GPU (or
others wait) joins the queue (training/run_queue.py): one run on the GPU at a time. The fine-tuning modules are
imported at the first call (_Later), never at the engine's start.

  GET    /api/training/catalog                 local models, datasets (rows), saved configurations, the fields,
                                               the kinds of run (UNS-28: embedding models, voice checkpoints and
                                               recordings, the TTS engines that can be trained; vision on hold),
                                               PC-5.2 the Devices choice (engine/llm/training/devices.py)
  GET    /api/training/state                   the runs newest first (status, step, loss, ETA, checkpoints), the
                                               active run, the queue (polled by the page only while a run is active)
  POST   /api/training/plan       {args}       finetune_read plan
  POST   /api/training/start      {args, confirm}       now, or queued when the GPU is busy
  GET    /api/training/runs/compare?ids=a,b    CA-7: the runs' recorded fields side by side and those that differ
  GET    /api/training/runs/{handle}           finetune_read status (with the result links)
  GET    /api/training/runs/{handle}/checkpoints   finetune_read checkpoints (UNS-7: export sources, GGUF types)
  POST   /api/training/runs/{handle}/stop      finetune_run stop (a checkpoint first)
  POST   /api/training/runs/{handle}/resume    {confirm}
  POST   /api/training/runs/{handle}/export    {route, ollama_base, name, quantize, base_model, checkpoint, imatrix,
                                               calibration, run, confirm, anyway}; PC-5.3: an export that runs
                                               needs the run's evaluation gate verdict "better" (training_gate.py),
                                               else 423 with the reason, unless `anyway` (the page asked first)
  GET    /api/training/runs/{handle}/config    the run's own run_config.yaml
  GET    /api/training/runs/{handle}/logs      UNS-10: its training-log folders and the tensorboard command
  POST   /api/training/runs/{handle}/repeat    {field, value, name}   CA-7: a NEW saved configuration, the run's own
                                               with one field changed (nothing starts: the page loads it in the form)
  DELETE /api/training/queue/{entry_id}        out of the queue (never a run)
  POST   /api/training/config/parse  {text}    a YAML text (an uploaded file) checked like the arguments
  POST   /api/training/config/dump   {args}    the YAML text of a configuration (download)
  POST   /api/training/config/save   {name, args, overwrite}   a new file; 409 when it exists and overwrite is false
  GET    /api/training/config/{name}           a saved configuration
"""

from __future__ import annotations

import asyncio
import importlib
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.training import (TrainingCatalog, TrainingComparison, TrainingConfig, TrainingConfigSaved,
                                           TrainingHistory, TrainingLogs, TrainingRemoved, TrainingRepeat,
                                           TrainingResult, TrainingStart, TrainingState)
from engine.api.dependencies import get_services, require_owner
from engine.core.service_views import SettingsView, ToolTurn
from engine.security.auth.access_policy import Access

router = APIRouter(prefix="/api/training", tags=["training"], dependencies=[Depends(require_owner)])
DEFAULTS = {"rank": 16, "epochs": 2, "max_seq": 0, "seed": 42}


class TrainingArgsBody(BaseModel):
    args: dict[str, Any] = {}
    confirm: bool = False


class TrainingConfirmBody(BaseModel):
    confirm: bool = False


class TrainingExportBody(BaseModel):
    route: str | None = None
    ollama_base: str | None = None
    name: str | None = None
    quantize: str | None = None
    base_model: str | None = None
    checkpoint: str | None = None              # UNS-7: final (default), latest, best or a checkpoint's name
    imatrix: bool = False
    calibration: str | None = None
    run: bool = False
    confirm: bool = False
    anyway: bool = False                       # PC-5.3: past the evaluation gate's lock, after the page's confirmation


class TrainingTextBody(BaseModel):
    text: str


class TrainingSaveBody(BaseModel):
    name: str
    args: dict[str, Any] = {}
    overwrite: bool = False


class TrainingRepeatBody(BaseModel):
    field: str
    value: Any = None
    name: str = ""


# --------------------------------------------------------------------------- #
# Calling the tools
# --------------------------------------------------------------------------- #

class _Later:
    """A module imported at its first attribute read: the fine-tuning code is not loaded at the engine's start."""

    def __init__(self, name: str):
        self._name, self._module = name, None

    def __getattr__(self, attribute: str):
        if self._module is None:
            self._module = importlib.import_module(f"engine.domains.science.mlresearch.training.{self._name}")
        return getattr(self._module, attribute)


bridge, page_catalog, run_config = _Later("page_bridge"), _Later("page_catalog"), _Later("run_config")
run_queue, run_record, hyperparams = _Later("run_queue"), _Later("run_record"), _Later("hyperparams")
run_logging, kind_catalog = _Later("run_logging"), _Later("kinds.kind_catalog")
run_compare = _Later("run_compare")


def _clean(args: dict) -> dict:
    """The form's arguments without the empty fields (an empty field = the plan's own choice)."""
    return {key: value for key, value in args.items() if value not in (None, "", [])}


async def _operation(services: ToolTurn, access: Access, tool: str, operation: str, args: dict,
                     confirmed: bool = False) -> dict:
    try:
        result = await bridge.call(services, access.user_id, tool, operation, args, confirmed)
    except bridge.NeedsConsent as asked:
        raise HTTPException(status_code=428, detail=f"confirm first: {asked.summary}") from None
    if not result.ok:
        raise HTTPException(status_code=409, detail=bridge.failure_text(result))
    return result.structured or {"operation": operation, "output": result.output}


def _queue_root(services: SettingsView) -> Any:
    return run_record.training_root(services.settings)


def _ensure_queue(services: ToolTurn) -> bool:
    """The queue's worker (started when something waits and none runs)."""
    root = run_record.runs_root(services.settings)

    async def busy() -> bool:
        return await asyncio.to_thread(run_record.active_run, root) is not None

    async def start(entry: dict) -> tuple[bool, str]:
        result = await bridge.call(services, entry.get("user_id"), "finetune_run", "start", entry["args"], True)
        return result.ok, "" if result.ok else bridge.failure_text(result)

    return run_queue.ensure_worker(_queue_root(services), busy, start)


# --------------------------------------------------------------------------- #
# The page
# --------------------------------------------------------------------------- #

@router.get("/catalog", **typed(TrainingCatalog))
async def catalog(services: SettingsView = Depends(get_services)):
    settings = services.settings
    models, datasets, configs = await asyncio.gather(asyncio.to_thread(page_catalog.models, settings),
                                                     asyncio.to_thread(page_catalog.datasets, settings),
                                                     asyncio.to_thread(page_catalog.configs, settings))
    kinds = await asyncio.to_thread(kind_catalog.describe, settings, models)        # UNS-28
    return {"models": models, "datasets": datasets, "configs": configs, "fields": hyperparams.describe(),
            "defaults": DEFAULTS, "kinds": kinds, "devices": await _devices(settings)}


async def _devices(settings: Any) -> dict:
    """PC-5.2: the Devices choice: this computer's GPUs (nvidia-smi, never torch) and what each choice needs."""
    from engine.llm.training import devices

    return devices.offer(await devices.detect_gpus(), settings.mlresearch)


@router.get("/state", **typed(TrainingState))
async def state(services: ToolTurn = Depends(get_services)):
    rows, active, queue = await asyncio.gather(asyncio.to_thread(bridge.run_rows, services),
                                               asyncio.to_thread(bridge.active_handle, services),
                                               asyncio.to_thread(run_queue.entries, _queue_root(services)))
    return {"runs": rows, "active": active, "queue": run_queue.public(queue), "queue_running": _ensure_queue(services)}


@router.post("/plan", **typed(TrainingResult))
async def plan(body: TrainingArgsBody, access: Access = Depends(require_owner),
               services: ToolTurn = Depends(get_services)):
    return await _operation(services, access, "finetune_read", "plan", _clean(body.args))


@router.post("/start", **typed(TrainingStart))
async def start(body: TrainingArgsBody, access: Access = Depends(require_owner),
                services: ToolTurn = Depends(get_services)):
    args = _clean(body.args)
    if not body.confirm:
        await _operation(services, access, "finetune_run", "start", args)          # 428: what would be asked
    _checked(run_config.validate_flat, args)              # a queued start is checked now, not when its turn comes
    if not (args.get("base_model") and args.get("data")):
        raise HTTPException(status_code=400, detail="choose the base model folder and the data folder")
    root = _queue_root(services)
    busy = await asyncio.to_thread(bridge.active_handle, services)
    waiting = run_queue.pending(await asyncio.to_thread(run_queue.entries, root))
    if busy or waiting:
        entry = await asyncio.to_thread(run_queue.add, root, args, access.user_id)
        _ensure_queue(services)
        return {"queued": run_queue.public([entry])[0]}
    return {"started": await _operation(services, access, "finetune_run", "start", args, True)}


@router.get("/runs/compare", **typed(TrainingComparison))
async def compare_runs(ids: str = "", services: SettingsView = Depends(get_services)):
    """CA-7: before /runs/{handle}, which would take "compare" for a run's name."""
    handles = list(dict.fromkeys(part.strip() for part in ids.split(",") if part.strip()))
    if not handles or len(handles) > run_compare.MAX_RUNS:
        raise HTTPException(status_code=400, detail=f"name 1 to {run_compare.MAX_RUNS} runs (ids=a,b)")
    folders = []
    for handle in handles:
        run_dir, refusal = await asyncio.to_thread(_run_dir, services, handle)
        if run_dir is None:
            raise HTTPException(status_code=404, detail=refusal)
        folders.append(run_dir)
    return await asyncio.to_thread(_checked, run_compare.compare, folders)


@router.get("/runs/{handle}", **typed(TrainingResult))
async def run_status(handle: str, access: Access = Depends(require_owner), services: ToolTurn = Depends(get_services)):
    return await _operation(services, access, "finetune_read", "status", {"handle": handle})


@router.get("/runs/{handle}/checkpoints", **typed(TrainingResult))
async def run_checkpoints(handle: str, access: Access = Depends(require_owner),
                          services: ToolTurn = Depends(get_services)):
    return await _operation(services, access, "finetune_read", "checkpoints", {"handle": handle})


@router.post("/runs/{handle}/stop", **typed(TrainingResult))
async def stop(handle: str, access: Access = Depends(require_owner), services: ToolTurn = Depends(get_services)):
    return await _operation(services, access, "finetune_run", "stop", {"handle": handle})


@router.post("/runs/{handle}/resume", **typed(TrainingResult))
async def resume(handle: str, body: TrainingConfirmBody, access: Access = Depends(require_owner),
                 services: ToolTurn = Depends(get_services)):
    return await _operation(services, access, "finetune_run", "resume", {"handle": handle}, body.confirm)


@router.post("/runs/{handle}/export", **typed(TrainingResult))
async def export(handle: str, body: TrainingExportBody, access: Access = Depends(require_owner),
                 services: ToolTurn = Depends(get_services)):
    args = _clean({"handle": handle, **body.model_dump(exclude={"confirm", "run", "imatrix", "anyway"})})
    if body.run:
        args["run"] = True
        if body.confirm and not body.anyway:
            await asyncio.to_thread(_gate_lock, services, handle)
    if body.imatrix:
        args["imatrix"] = True
    return await _operation(services, access, "finetune_run", "export", args, body.confirm)


@router.get("/runs/{handle}/config", **typed(TrainingConfig))
async def run_configuration(handle: str, services: SettingsView = Depends(get_services)):
    run_dir, refusal = await asyncio.to_thread(_run_dir, services, handle)
    path = run_dir / run_config.RECORD if run_dir else None
    if path is None or not path.is_file():
        raise HTTPException(status_code=404, detail=refusal or f"{handle} has no {run_config.RECORD}")
    return {"args": await asyncio.to_thread(_checked, run_config.load_file, path)}


@router.get("/runs/{handle}/logs", **typed(TrainingLogs))
async def run_logs(handle: str, services: SettingsView = Depends(get_services)):
    """UNS-10 "Open logs": the run's TensorBoard / offline W&B folders and the tensorboard command (nothing runs)."""
    run_dir, refusal = await asyncio.to_thread(_run_dir, services, handle)
    if run_dir is None:
        raise HTTPException(status_code=404, detail=refusal)
    return await asyncio.to_thread(run_logging.view, run_dir)


@router.post("/runs/{handle}/repeat", **typed(TrainingRepeat))
async def repeat_run(handle: str, body: TrainingRepeatBody, services: SettingsView = Depends(get_services)):
    """CA-7 "repeat with one change": a new configuration file only; the owner starts it from the form."""
    run_dir, refusal = await asyncio.to_thread(_run_dir, services, handle)
    if run_dir is None:
        raise HTTPException(status_code=404, detail=refusal)
    folder = page_catalog.configs_folder(services.settings)
    try:
        return await asyncio.to_thread(_checked, run_compare.clone_with_change, run_dir, body.field, body.value,
                                       folder, body.name)
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@router.get("/runs/{handle}/history", **typed(TrainingHistory))
async def run_history(handle: str, since: int = 0, services: SettingsView = Depends(get_services)):
    """FEAT-1 live charts: only the readings after byte `since` (a poll every few seconds reads what is new)."""
    from engine.domains.science.mlresearch.training import run_history as history

    run_dir, refusal = await asyncio.to_thread(_run_dir, services, handle)
    if run_dir is None:
        raise HTTPException(status_code=404, detail=refusal)
    return await asyncio.to_thread(history.read, run_dir, since)


def _gate_lock(services: SettingsView, handle: str) -> None:
    """PC-5.3: 423 unless the run's evaluation gate said "better" (an unknown handle: the tool answers it)."""
    from engine.domains.science.mlresearch.training import gate_rule

    run_dir, _refusal = _run_dir(services, handle)
    if run_dir is not None:
        lock = gate_rule.export_lock(run_dir)
        if not lock["allowed"]:
            raise HTTPException(status_code=423, detail=gate_rule.lock_text(lock))


def _run_dir(services: SettingsView, handle: str):
    """(the run folder, "") or (None, why the handle names nothing), as the tools resolve it."""
    from engine.domains.science.mlresearch.training import job_handles

    run_dir, reason = job_handles.resolve(run_record.runs_root(services.settings), handle)
    return (run_dir, "") if run_dir is not None else (None, job_handles.refusal(handle, reason))


@router.delete("/queue/{entry_id}", **typed(TrainingRemoved))
async def unqueue(entry_id: str, services: SettingsView = Depends(get_services)):
    removed = await asyncio.to_thread(run_queue.remove, _queue_root(services), entry_id)
    if not removed:
        raise HTTPException(status_code=404, detail=f"no queued run {entry_id}")
    return {"removed": True, "id": entry_id}


# --------------------------------------------------------------------------- #
# Configurations
# --------------------------------------------------------------------------- #

def _checked(function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.post("/config/parse", **typed(TrainingConfig))
async def parse_config(body: TrainingTextBody):
    return {"args": await asyncio.to_thread(_checked, run_config.parse, body.text)}


@router.post("/config/dump", **typed(TrainingConfig))
async def dump_config(body: TrainingArgsBody):
    args = _checked(run_config.validate_flat, _clean(body.args))
    return {"args": args, "text": run_config.dump(args)}


@router.post("/config/save", **typed(TrainingConfigSaved))
async def save_config(body: TrainingSaveBody, services: SettingsView = Depends(get_services)):
    folder = page_catalog.configs_folder(services.settings)
    try:
        path = await asyncio.to_thread(_checked, run_config.save, folder, body.name, _clean(body.args), body.overwrite)
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return {"name": path.stem, "path": str(path)}


@router.get("/config/{name}", **typed(TrainingConfig))
async def load_config(name: str, services: SettingsView = Depends(get_services)):
    path = _checked(run_config.config_path, page_catalog.configs_folder(services.settings), name)
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"no configuration named {name}")
    return {"args": await asyncio.to_thread(_checked, run_config.load_file, path)}
