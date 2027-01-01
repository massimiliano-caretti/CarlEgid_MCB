"""
/v1/fine_tuning/jobs (proposal item 07), OpenAI API spec 2.3.0, over the Training page's own path: the job's run is
started by the SAME finetune_run start the page and the chat call (training/page_bridge.call: owner only, the strict
arguments, the model file scan, one GPU job at a time, the VRAM kept for the chat model, the disk margin, the
supervisor's heat / energy / time caps, yielding to the chat), or joins the page's queue when the GPU is busy. A job
made here is listed on the Training page and in finetune_read list: one set of runs, never a second one.

  POST /v1/fine_tuning/jobs                   {model, training_file, validation_file, hyperparameters | method,
                                              suffix, seed, metadata, carlegid} -> the job, "validating_files": the
                                              files are imported in the background (dataset_import: dedupe count,
                                              split, the base model's own token lengths, card and manifest), then
                                              the run starts or queues
  GET  /v1/fine_tuning/jobs                   {after, limit, metadata[k]} -> the account's jobs, newest first
  GET  /v1/fine_tuning/jobs/{id}              the job (fine_tuning_view.job_object; "carlegid" holds the run's live
                                              step, loss, tokens/s, ETA, energy, memory, temperatures, export)
  GET  /v1/fine_tuning/jobs/{id}/events       {after, limit} lifecycle + per-step "metrics" events, newest first
  GET  /v1/fine_tuning/jobs/{id}/checkpoints  {after, limit} the kept checkpoints with their metrics
  POST /v1/fine_tuning/jobs/{id}/cancel       out of the queue, or the run stopped (a checkpoint first, never lost)
  POST /v1/fine_tuning/jobs/{id}/pause        the run stopped at a checkpoint, resumable
  POST /v1/fine_tuning/jobs/{id}/resume       a paused run continues from its newest checkpoint

`model` is a local base model the Training page lists (its name, e.g. "Qwen/Qwen2.5-0.5B-Instruct", or its folder);
nothing is ever downloaded. A succeeded job's fine_tuned_model is the name of its Ollama export once one finished
(the run's adapter is in carlegid.adapter_model until then): CarlEgid serves only what was really exported.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Request

from engine.api.compat import fine_tuning_store as store
from engine.api.compat import fine_tuning_view as view
from engine.api.compat.common import api_caller, json_object_body
from engine.api.compat.fine_tuning_files import RESULTS, copy_blob, not_found, owner_access, page
from engine.api.compat.v1_shapes import error, invalid
from engine.api.dependencies import get_services
from engine.core.service_views import ToolTurn

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/fine_tuning", tags=["OpenAI compatibility"])

SUFFIX = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
MAX_METADATA, MAX_METADATA_VALUE = 16, 512
_tasks: dict[str, asyncio.Task] = {}                  # job id -> its preparation (kept: never collected mid-way)


def _training(name: str):
    import importlib

    return importlib.import_module(f"engine.domains.science.mlresearch.training.{name}")


# --------------------------------------------------------------------------- #
# Creating a job
# --------------------------------------------------------------------------- #

def _base_model(settings: Any, name: str) -> tuple[str, str]:
    """(the local folder, "") of a model the Training page lists, or ("", why not)."""
    if name.startswith("ft:"):
        return "", "continuing a fine-tuned model is not supported here: name its base model"
    rows = _training("page_catalog").models(settings)
    wanted = name.strip().lower()
    for row in rows:
        if wanted in (row["name"].lower(), row["path"].lower(), Path(row["path"]).name.lower()):
            return row["path"], ""
    known = ", ".join(row["name"] for row in rows[:12]) or "none: put a Hugging Face model folder in the models folder"
    return "", f"no local base model named {name!r} (this computer has: {known}); nothing is downloaded"


def _metadata(value: Any) -> dict | None:
    if value is None:
        return None
    if not isinstance(value, dict) or len(value) > MAX_METADATA or not all(
            isinstance(k, str) and len(k) <= 64 and isinstance(v, str) and len(v) <= MAX_METADATA_VALUE
            for k, v in value.items()):
        raise ValueError(f"metadata: at most {MAX_METADATA} text values (keys up to 64, values up to "
                         f"{MAX_METADATA_VALUE} characters)")
    return dict(value)


def _new_job(services: ToolTurn, body: dict, user_id: str | None, key_id: str) -> tuple[dict | None, Any]:
    """(the job's record, None) or (None, the error response)."""
    base = store.root(services.settings)
    model = body.get("model")
    if not isinstance(model, str) or not model.strip():
        return None, invalid("model is required", "model")
    found = {}
    for param in ("training_file", "validation_file"):
        file_id = body.get(param)
        if file_id is None and param == "validation_file":
            continue
        record = store.get_file(base, user_id, str(file_id or "")) if isinstance(file_id, str) else None
        if record is None or record.get("purpose") != "fine-tune":
            return None, (invalid(f"{param} is required", param) if not file_id
                          else error(f"No such fine-tuning file: {file_id}", 404, param=param, code="file_not_found"))
        found[param] = record
    suffix = body.get("suffix")
    if suffix is not None and not (isinstance(suffix, str) and SUFFIX.match(suffix)):
        return None, invalid("suffix: up to 40 letters, digits, - and _", "suffix")
    if body.get("integrations"):
        return None, invalid("integrations are not available: CarlEgid trains offline (an offline Weights & Biases "
                             "log: carlegid.log_to = wandb_offline)", "integrations")
    folder, why = _base_model(services.settings, model)
    if not folder:
        return None, error(why, 404, param="model", code="model_not_found")
    job_id = store.new_id(store.JOB_PREFIX)
    try:
        metadata = _metadata(body.get("metadata"))
        args, reported = _training_data().run_arguments(body, folder, "pending", f"ft-{job_id[6:18]}")
    except ValueError as exc:
        return None, invalid(str(exc))
    extra = body.get("carlegid") or {}
    own = base / "jobs" / job_id
    copies = {param: str(copy_blob(base, record, own / f"{param}.jsonl")) for param, record in found.items()}
    record = {"id": job_id, "user": user_id or "", "key_id": key_id, "created_at": int(time.time()),
              "model": model.strip(), "base_model": folder, "training_file": body["training_file"],
              "validation_file": body.get("validation_file"), "suffix": suffix, "seed": args.get("seed"),
              "metadata": metadata, "hyperparameters": reported, "args": args, "copies": copies,
              "import_options": {key: extra[key] for key in ("validation_ratio", "dedupe") if key in extra},
              "run_name": args["name"], "phase": view.VALIDATING, "api_state": "", "last_status": view.VALIDATING}
    store.add_job(base, record)
    store.add_event(base, job_id, f"Created fine-tuning job {job_id} on {model.strip()}")
    return record, None


def _training_data():
    from engine.api.compat import fine_tuning_data

    return fine_tuning_data


def _launch(services: ToolTurn, record: dict) -> None:
    if record["id"] in _tasks and not _tasks[record["id"]].done():
        return
    _tasks[record["id"]] = asyncio.get_running_loop().create_task(_prepare_and_start(services, record["id"]),
                                                                    name=f"v1-fine-tuning-{record['id']}")


def _fail(base: Path, job_id: str, code: str, message: str) -> None:
    store.update_job(base, job_id, error={"code": code, "message": str(message)[:2000], "param": None},
                     finished_at=int(time.time()))
    store.add_event(base, job_id, f"Failed: {message}", level="error")


async def _prepare_and_start(services: ToolTurn, job_id: str) -> None:
    """The job's files imported, then its run started now or queued (the page's own rule)."""
    base = store.root(services.settings)
    record = next((item for item in store.all_jobs(base) if item["id"] == job_id), None)
    if record is None or record.get("phase") != view.VALIDATING:
        return
    copies = record.get("copies") or {}
    try:
        folder, report = await asyncio.to_thread(
            _training_data().prepare, services.settings, record, Path(copies["training_file"]),
            Path(copies["validation_file"]) if copies.get("validation_file") else None, record["base_model"],
            record.get("import_options") or {})
    except Exception as exc:                                  # noqa: BLE001 - the job fails, never the engine
        logger.warning("/v1/fine_tuning %s: import failed: %s", job_id, exc)
        _fail(base, job_id, "invalid_training_file", f"the files could not be imported: {exc}")
        return
    splits, dedupe = report.get("splits") or {}, report.get("dedupe") or {}
    summary = {"train": splits.get("train"), "validation": splits.get("validation"), "rows": report.get("rows"),
               "dedupe": dedupe, "tokens": report.get("tokens"), "leakage": report.get("leakage_verdict")}
    if not splits.get("train"):
        _fail(base, job_id, "invalid_training_file", "no training example survived the import's checks")
        return
    store.add_event(base, job_id, f"Files validated: {splits.get('train')} training examples, "
                                  f"{splits.get('validation') or 0} validation examples ({folder.name})",
                    data=summary)
    record = store.update_job(base, job_id, dataset=str(folder), import_summary=summary,
                              args={**record["args"], "data": str(folder)})
    if record.get("api_state") == view.CANCELLED:
        return
    await _start(services, record)


async def _start(services: ToolTurn, record: dict) -> None:
    bridge, run_queue, run_record = _training("page_bridge"), _training("run_queue"), _training("run_record")
    base, user = store.root(services.settings), record["user"] or None
    root = run_record.training_root(services.settings)
    busy = await asyncio.to_thread(bridge.active_handle, services)
    waiting = run_queue.pending(await asyncio.to_thread(run_queue.entries, root))
    if busy or waiting:
        entry = await asyncio.to_thread(run_queue.add, root, record["args"], user)
        store.update_job(base, record["id"], phase=view.QUEUED, queue_id=entry["id"])
        store.add_event(base, record["id"], f"Queued behind {busy or 'the runs waiting'} (one GPU job at a time)")
        _ensure_queue(services)
        return
    result = await bridge.call(services, user, "finetune_run", "start", record["args"], True)
    if not result.ok:
        _fail(base, record["id"], "refused", bridge.failure_text(result))
        return
    handle = (result.structured or {}).get("handle")
    store.update_job(base, record["id"], phase="started", run=handle, started_at=int(time.time()))


def _ensure_queue(services: ToolTurn) -> None:
    from engine.api.routes.system import training

    training._ensure_queue(services)                          # the page's own queue worker


# --------------------------------------------------------------------------- #
# Reading a job
# --------------------------------------------------------------------------- #

TRANSITIONS = {view.QUEUED: "", view.RUNNING: "Fine-tuning started", view.PAUSED: "Paused at a checkpoint",
               view.SUCCEEDED: "The job has successfully completed", view.CANCELLED: "Cancelled",
               view.FAILED: "Failed"}


def _state(services: ToolTurn, record: dict) -> tuple[dict, Path | None, dict | None]:
    """(the job object, the run folder, the run's row); records what changed (its lifecycle event, finished_at,
    the result file) once."""
    run_record, run_queue = _training("run_record"), _training("run_queue")
    from engine.domains.science.mlresearch.training.job_status import run_status

    base = store.root(services.settings)
    folder = view.run_dir(run_record.runs_root(services.settings), record)
    if folder is not None and record.get("run") != folder.name:
        record = store.update_job(base, record["id"], run=folder.name,
                                  started_at=record.get("started_at") or int(time.time())) or record
    row = run_status(folder, links=False) if folder else None
    entry = None
    if row is None and record.get("queue_id"):
        entry = next((item for item in run_queue.entries(run_record.training_root(services.settings))
                      if item.get("id") == record["queue_id"]), None)
    job = view.job_object(record, row, entry, folder)
    status = job["status"]
    if status != record.get("last_status"):
        changes: dict = {"last_status": status}
        if status in view.TERMINAL and not record.get("finished_at"):
            changes["finished_at"] = job["finished_at"] = int(time.time())
        if status == view.SUCCEEDED and not record.get("result_file"):
            changes["result_file"] = _result_file(base, record, folder)
            job["result_files"] = [changes["result_file"]]
        store.update_job(base, record["id"], **changes)
        if TRANSITIONS.get(status, status) and (status != view.FAILED or not record.get("error")):
            # _fail and _start wrote their own events (the failure, the place in the queue)
            reason = (job.get("carlegid") or {}).get("reason") or ""
            store.add_event(base, record["id"], TRANSITIONS.get(status, status) + (f": {reason}" if reason else ""),
                            level="error" if status == view.FAILED else "info")
    return job, folder, row


def _result_file(base: Path, record: dict, folder: Path | None) -> str:
    file_id = store.new_id(store.FILE_PREFIX)
    path = store.blob_path(base, file_id, ".csv")
    path.parent.mkdir(parents=True, exist_ok=True)
    text = view.results_csv(folder)
    path.write_text(text, encoding="utf-8")
    store.add_file(base, {"id": file_id, "user": record["user"], "filename": "step_metrics.csv",
                          "bytes": len(text.encode("utf-8")), "purpose": RESULTS, "created_at": int(time.time()),
                          "blob": path.name})
    return file_id


async def _owned(request: Request, services: ToolTurn, job_id: str, write: bool):
    access = owner_access(request, services, write=write)
    record = await asyncio.to_thread(store.get_job, store.root(services.settings), access.user_id, job_id)
    if record is not None and record.get("phase") == view.VALIDATING and job_id not in _tasks:
        _launch(services, record)                             # an engine restart cut its import: done again
    return access, record


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #

@router.post("/jobs")
async def create_job(request: Request, services: ToolTurn = Depends(get_services)):
    access = owner_access(request, services, write=True)
    body = await json_object_body(request)
    caller = api_caller(request)
    record, refusal = await asyncio.to_thread(_new_job, services, body, access.user_id,
                                              caller.key_id if caller is not None else "")
    if refusal is not None:
        return refusal
    _launch(services, record)
    return view.job_object(record, None, None, None)


@router.get("/jobs")
async def list_jobs(request: Request, after: str | None = None, limit: int = 20,
                    services: ToolTurn = Depends(get_services)):
    access = owner_access(request, services, write=False)
    wanted = {key[9:-1]: value for key, value in request.query_params.items()
              if key.startswith("metadata[") and key.endswith("]")}
    records = await asyncio.to_thread(store.jobs_of, store.root(services.settings), access.user_id)
    records = [item for item in records if all((item.get("metadata") or {}).get(k) == v for k, v in wanted.items())]
    chosen, more = page(records, after, limit, 100)
    jobs = [(await asyncio.to_thread(_state, services, item))[0] for item in chosen]
    if any(job["status"] == view.QUEUED for job in jobs):
        _ensure_queue(services)
    return {"object": "list", "data": jobs, "has_more": more}


@router.get("/jobs/{job_id}")
async def get_job(job_id: str, request: Request, services: ToolTurn = Depends(get_services)):
    _, record = await _owned(request, services, job_id, write=False)
    if record is None:
        return not_found("fine-tuning job", job_id, "fine_tuning_job_id")
    job = (await asyncio.to_thread(_state, services, record))[0]
    if job["status"] == view.QUEUED:
        _ensure_queue(services)
    return job


@router.get("/jobs/{job_id}/events")
async def job_events(job_id: str, request: Request, after: str | None = None, limit: int = 20,
                     services: ToolTurn = Depends(get_services)):
    _, record = await _owned(request, services, job_id, write=False)
    if record is None:
        return not_found("fine-tuning job", job_id, "fine_tuning_job_id")

    def gather() -> list[dict]:
        _job, folder, row = _state(services, record)
        latest = store.get_job(store.root(services.settings), record["user"] or None, job_id) or record
        items = store.events(store.root(services.settings), job_id) + view.metric_events(job_id, latest, row, folder)
        items.sort(key=lambda item: (float(item.get("at") or item["created_at"]), item["id"]), reverse=True)
        return [{"object": "fine_tuning.job.event", **{k: v for k, v in item.items() if k != "at"}} for item in items]
    chosen, more = page(await asyncio.to_thread(gather), after, limit, 1000)
    return {"object": "list", "data": chosen, "has_more": more}


@router.get("/jobs/{job_id}/checkpoints")
async def job_checkpoints(job_id: str, request: Request, after: str | None = None, limit: int = 10,
                          services: ToolTurn = Depends(get_services)):
    _, record = await _owned(request, services, job_id, write=False)
    if record is None:
        return not_found("fine-tuning job", job_id, "fine_tuning_job_id")
    _job, folder, _row = await asyncio.to_thread(_state, services, record)
    chosen, more = page(view.checkpoint_objects(record, folder), after, limit, 100)
    return {"object": "list", "data": chosen, "has_more": more,
            "first_id": chosen[0]["id"] if chosen else None, "last_id": chosen[-1]["id"] if chosen else None}


async def _act(request: Request, services: ToolTurn, job_id: str, action: str):
    """cancel, pause or resume, through finetune_run stop / resume (the page's and the chat's own operations)."""
    access, record = await _owned(request, services, job_id, write=True)
    if record is None:
        return not_found("fine-tuning job", job_id, "fine_tuning_job_id")
    job, folder, _row = await asyncio.to_thread(_state, services, record)
    status, base = job["status"], store.root(services.settings)
    allowed = {"cancel": (view.VALIDATING, view.QUEUED, view.RUNNING, view.PAUSED), "pause": (view.RUNNING,),
               "resume": (view.PAUSED,)}[action]
    if status not in allowed:
        return invalid(f"cannot {action} a job that is {status}", "fine_tuning_job_id", "invalid_job_state")
    bridge = _training("page_bridge")
    if action == "resume":
        result = await bridge.call(services, access.user_id, "finetune_run", "resume", {"handle": folder.name}, True)
        if not result.ok:
            return error(bridge.failure_text(result), 409, param="fine_tuning_job_id", code="not_resumed")
        store.update_job(base, job_id, api_state="")
        store.add_event(base, job_id, "Resumed from the newest checkpoint")
    elif status == view.RUNNING:
        result = await bridge.call(services, access.user_id, "finetune_run", "stop", {"handle": folder.name})
        if not result.ok:
            return error(bridge.failure_text(result), 409, param="fine_tuning_job_id", code="not_stopped")
        store.add_event(base, job_id, "Stop asked: the run saves a checkpoint, then stops")
    elif status == view.QUEUED and record.get("queue_id"):
        await asyncio.to_thread(_training("run_queue").remove, _training("run_record").training_root(
            services.settings), record["queue_id"])
    if action != "resume":
        store.update_job(base, job_id, api_state=view.CANCELLED if action == "cancel" else view.PAUSED)
    latest = store.get_job(base, access.user_id, job_id) or record
    return (await asyncio.to_thread(_state, services, latest))[0]


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(job_id: str, request: Request, services: ToolTurn = Depends(get_services)):
    return await _act(request, services, job_id, "cancel")


@router.post("/jobs/{job_id}/pause")
async def pause_job(job_id: str, request: Request, services: ToolTurn = Depends(get_services)):
    return await _act(request, services, job_id, "pause")


@router.post("/jobs/{job_id}/resume")
async def resume_job(job_id: str, request: Request, services: ToolTurn = Depends(get_services)):
    return await _act(request, services, job_id, "resume")
