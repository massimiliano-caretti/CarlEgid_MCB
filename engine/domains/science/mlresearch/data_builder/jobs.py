"""
Previews and full runs.

  preview   the first N rows (at most PREVIEW_MAX), made in the request, nothing written but the block cache: the full
            run then starts with them; it also gives the full run's estimate (tokens, time, model calls per row)
  run       a background job: the owner's confirmed run waits in the data builder's own queue (training/run_queue.py:
            its file and functions over <data_builder>/queue.json, one run at a time; it waits while a fine-tuning run
            holds the GPU) and runs as a task shown in the Activity panel; its journal is streamed row by row
  stop      the rows in flight are cancelled (what their model calls made stays in the block cache): resumable
  resume    from the journal's last complete row; a run cut by an engine stop or a crash is "interrupted", resumable
  status    the state file and, while it runs, the live counts (written at most once a second)
At the end the kept rows become a NEW dataset folder through the importer (output.py), listed by the Training page.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from itertools import islice
from pathlib import Path
from typing import Any

from engine.core.service_views import ToolTurn
from engine.domains.science.mlresearch.data_builder import output, run_files as files, validate, wiring
from engine.domains.science.mlresearch.data_builder.executor import RowResult, Runtime
from engine.domains.science.mlresearch.data_builder.pipeline import Budget, Pipeline, Progress
from engine.domains.science.mlresearch.data_builder.recipe import fingerprint

logger = logging.getLogger(__name__)

PREVIEW_ROWS, PREVIEW_MAX = 5, 20
STATE_EVERY_S = 1.0
SAMPLE_ROWS = 5


@dataclass
class Execution:
    run_id: str
    stop: asyncio.Event = field(default_factory=asyncio.Event)
    progress: Progress | None = None
    models: Any = None


_live: dict[str, Execution] = {}
_estimates: dict[str, dict] = {}                     # recipe version -> its last preview's estimate
_worker: asyncio.Task | None = None


def _estimate(progress: Progress, runtime: Runtime) -> dict:
    measured = progress.to_dict()
    made = max(1, progress.done)
    total = runtime.total_rows()
    per_row_s = (progress.external_s + progress.overhead_s) / made
    return {"rows": total, "models": runtime.models(), "model_calls_per_row": round(progress.calls / made, 2),
            "tokens_per_row": measured["tokens_per_row"], "tokens": round(progress.tokens / made * total),
            "seconds": round(per_row_s * total, 1), "kept_share": round(progress.kept / made, 3),
            "overhead_ms_per_row": measured["overhead_ms_per_row"], "from_rows": progress.done}


# --------------------------------------------------------------------------- #
# Preview
# --------------------------------------------------------------------------- #

async def preview(services: ToolTurn, user_id: str | None, data: Any, base: Path | None,
                  rows: int = PREVIEW_ROWS) -> dict:
    checked = await asyncio.to_thread(wiring.check, services, user_id, data, base)
    report = checked.to_dict()
    if not checked.ok:
        return {"report": report, "rows": [], "status": "invalid"}
    root = files.root(services.settings)
    tables = await asyncio.to_thread(wiring.seed_tables, checked)
    ports = wiring.ports_for(services, user_id, checked, root, root / files.SCRATCH)
    runtime = Runtime(checked, ports, tables, run_id="preview")
    count = min(max(1, int(rows)), PREVIEW_MAX, runtime.total_rows())
    made: list[RowResult] = []
    progress = Progress(count)
    status, reason = await Pipeline(runtime, made.append, progress).run(0, count)
    await asyncio.to_thread(ports.cache.flush)
    estimate = _estimate(progress, runtime)
    _estimates[runtime.version] = estimate
    return {"report": report, "rows": [row.to_dict() for row in made], "status": status, "reason": reason,
            "progress": progress.to_dict(), "estimate": estimate}


def summary(services: ToolTurn, user_id: str | None, data: Any, base: Path | None) -> tuple[validate.Checked, dict]:
    """What a full run would do (the owner confirms it): its rows, models and, after a preview, the estimate."""
    checked = wiring.check(services, user_id, data, base)
    if not checked.ok:
        return checked, {}
    recipe = checked.recipe
    models = {b["id"]: b.get("model") or recipe["model"] or "default" for b in recipe["blocks"]
              if b["kind"].startswith("llm_")}
    found = {"rows": recipe["rows"] or "one per seed row", "model_blocks": models,
             "budget": recipe["budget"], "estimate": _estimates.get(fingerprint(recipe)[:12])}
    return checked, found


def summary_text(found: dict) -> str:
    models = ", ".join(f"{block} ({model})" for block, model in found["model_blocks"].items()) or "none"
    text = f"{found['rows']} rows; model blocks: {models}"
    estimate = found.get("estimate")
    if estimate:
        text += (f"; from the preview: about {estimate['tokens']} tokens and {round(estimate['seconds'] / 60, 1)} "
                 f"min, {round(100 * estimate['kept_share'])} % of the rows kept")
    budget = found["budget"]
    if budget.get("tokens") or budget.get("minutes"):
        text += f"; budget: {budget.get('tokens') or 'no'} tokens, {budget.get('minutes') or 'no'} min cap"
    return text


# --------------------------------------------------------------------------- #
# Runs: the queue and its worker
# --------------------------------------------------------------------------- #

def _queue():
    from engine.domains.science.mlresearch.training import run_queue

    return run_queue


def create_run(services: ToolTurn, user_id: str | None, checked: validate.Checked) -> dict:
    """A run folder with its recipe snapshot, queued (call ensure_worker after)."""
    root = files.root(services.settings)
    recipe = wiring.absolute_seeds(checked.recipe, checked.base)
    folder = files.new_run(root / files.RUNS, recipe["name"])
    files.write_json(folder / files.RECIPE, recipe)
    state = {"id": folder.name, "name": recipe["name"], "status": files.QUEUED, "created": time.time(),
             "user_id": user_id, "version": fingerprint(recipe)[:12], "progress": {}, "reason": ""}
    files.write_json(folder / files.STATE, state)
    _queue().add(root, {"run": folder.name}, user_id)
    return state


def ensure_worker(services: ToolTurn) -> bool:
    """The queue's worker (started when a run waits and none runs here); True when one runs now."""
    global _worker
    if _worker is not None and not _worker.done():
        return True
    root = files.root(services.settings)
    queue = _queue()
    if not queue.pending(queue.entries(root)):
        return False

    async def busy() -> bool:
        from engine.domains.science.mlresearch.training import run_record

        return await asyncio.to_thread(run_record.active_run, run_record.runs_root(services.settings)) is not None

    async def start(entry: dict) -> tuple[bool, str]:
        await execute(services, str(entry["args"].get("run")), entry.get("user_id"))
        return True, ""                                # the run's own state tells how it ended

    _worker = asyncio.get_running_loop().create_task(queue.drain(root, busy, start), name="data-builder-queue")
    return True


def _set_state(folder: Path, **changes: Any) -> dict:
    state = {**files.read_json(folder / files.STATE), **changes, "updated": time.time()}
    files.write_json(folder / files.STATE, state)
    return state


# --------------------------------------------------------------------------- #
# One run
# --------------------------------------------------------------------------- #

def _resume_point(folder: Path, runtime: Runtime, progress: Progress) -> int:
    """The next row to make; the rows already made counted and taught to the dedupes."""
    start = files.repair_journal(folder)
    for row in files.journal_rows(folder):
        runtime.remember(row)
        progress.done += 1
        if row.get("kept"):
            progress.kept += 1
        else:
            progress.dropped[(row.get("reason") or "dropped").split(":", 1)[0]] += 1
    return start


async def execute(services: ToolTurn, run_id: str, user_id: str | None) -> str:
    """Runs (or resumes) one run to its end, a stop or a failure; returns its final status."""
    settings = services.settings
    root = files.root(settings)
    folder = files.run_folder(root / files.RUNS, run_id)
    if folder is None:
        return files.FAILED
    execution = _live.setdefault(run_id, Execution(run_id))
    scheduler = getattr(services, "scheduler", None)
    try:
        state = files.read_json(folder / files.STATE)
        checked = validate.check(files.read_json(folder / files.RECIPE))
        if not checked.ok:
            return _set_state(folder, status=files.FAILED, reason="the recipe no longer validates: "
                              + "; ".join(p.message for p in checked.problems[:3]))["status"]
        tables = await asyncio.to_thread(wiring.seed_tables, checked)
        ports = wiring.ports_for(services, user_id, checked, root, folder / files.SCRATCH)
        runtime = Runtime(checked, ports, tables, run_id=run_id)
        progress = Progress(runtime.total_rows(), tokens=int((state.get("progress") or {}).get("tokens") or 0),
                            elapsed_before=float((state.get("progress") or {}).get("elapsed_s") or 0))
        start = await asyncio.to_thread(_resume_point, folder, runtime, progress)
        execution.progress, execution.models = progress, ports.models
        budget = checked.recipe["budget"]
        if scheduler is not None:
            from engine.assistant.scheduler.scheduler_service import RunningJob

            scheduler.running[run_id] = RunningJob(run_id, checked.recipe["name"] or run_id, "batch", user_id)
        _set_state(folder, status=files.RUNNING, reason="", started=state.get("started") or time.time())
        writer = files.JournalWriter(folder)
        last = [0.0]

        def report() -> None:
            now = time.monotonic()
            if now - last[0] >= STATE_EVERY_S:
                last[0] = now
                waiting = bool(getattr(ports.models, "waiting", False))
                _set_state(folder, status=files.WAITING if waiting else files.RUNNING, progress=progress.to_dict())
                if scheduler is not None and run_id in scheduler.running:
                    scheduler.running[run_id].detail = f"{progress.done}/{progress.total}"

        try:
            status, reason = await Pipeline(runtime, lambda row: writer.write(row.to_dict()), progress,
                                            Budget(int(budget["tokens"]), float(budget["minutes"]) * 60),
                                            execution.stop, report).run(start, progress.total)
        finally:
            writer.close()
            await asyncio.to_thread(ports.cache.flush)
        if status in ("finished", "budget"):
            dataset = await asyncio.to_thread(_finish, folder, checked.recipe, settings)
            final = files.FINISHED if status == "finished" else files.BUDGET
            return _set_state(folder, status=final, reason=reason or dataset.get("note", ""), dataset=dataset,
                              progress=progress.to_dict(), finished=time.time())["status"]
        final = files.STOPPED if status == "stopped" else files.FAILED
        return _set_state(folder, status=final, reason=reason, progress=progress.to_dict())["status"]
    except asyncio.CancelledError:
        _set_state(folder, status=files.INTERRUPTED, reason="the engine stopped: resume it")
        raise
    except Exception as exc:                          # noqa: BLE001 - told in the run's state, never a silent end
        logger.exception("Data builder run %s failed", run_id)
        return _set_state(folder, status=files.FAILED, reason=f"{type(exc).__name__}: {exc}")["status"]
    finally:
        _live.pop(run_id, None)
        if scheduler is not None:
            scheduler.running.pop(run_id, None)


def _finish(folder: Path, recipe: dict, settings: Any) -> dict:
    from engine.domains.science.mlresearch.dataset_import import default_root

    records = folder / output.RECORDS
    kept = output.write_records(files.journal_rows(folder), records)
    files.owner_only(records)
    if not kept:
        return {"folder": None, "note": "no row was kept: no dataset written"}
    return output.finalise(records, recipe, default_root(settings))


# --------------------------------------------------------------------------- #
# Stop, resume, status
# --------------------------------------------------------------------------- #

def stop(settings: Any, run_id: str) -> dict:
    root = files.root(settings)
    folder = files.run_folder(root / files.RUNS, run_id)
    if folder is None:
        raise LookupError(f"no run {run_id}")
    live = _live.get(run_id)
    if live is not None:
        live.stop.set()
        return {"id": run_id, "stopping": True}
    queue = _queue()
    for entry in queue.entries(root):
        if entry.get("args", {}).get("run") == run_id:
            queue.remove(root, entry["id"])
    state = files.read_json(folder / files.STATE)
    if state.get("status") in files.LIVE:
        _set_state(folder, status=files.STOPPED, reason="stopped before it started")
    return {"id": run_id, "stopping": False}


def resume(services: ToolTurn, run_id: str, user_id: str | None) -> dict:
    root = files.root(services.settings)
    folder = files.run_folder(root / files.RUNS, run_id)
    if folder is None:
        raise LookupError(f"no run {run_id}")
    state = status(services.settings, run_id)
    if state["status"] not in files.RESUMABLE:
        raise ValueError(f"{run_id} is {state['status']}: only a stopped, failed or interrupted run resumes")
    _set_state(folder, status=files.QUEUED, reason="")
    _queue().add(root, {"run": run_id}, user_id)
    ensure_worker(services)
    return status(services.settings, run_id)


def _reconciled(state: dict) -> dict:
    """A run the file calls live that no worker of this process runs was cut by an engine stop."""
    if state.get("status") in (files.RUNNING, files.WAITING) and state.get("id") not in _live:
        return {**state, "status": files.INTERRUPTED, "reason": "the engine stopped while it ran: resume it"}
    return state


def status(settings: Any, run_id: str, sample: bool = False) -> dict:
    folder = files.run_folder(files.runs_root(settings), run_id)
    if folder is None:
        raise LookupError(f"no run {run_id}")
    state = _reconciled(files.read_json(folder / files.STATE))
    live = _live.get(run_id)
    if live is not None and live.progress is not None:
        state["progress"] = live.progress.to_dict()
        state["waiting"] = bool(getattr(live.models, "waiting", False))
    if sample:
        state["sample"] = list(islice(files.journal_rows(folder), SAMPLE_ROWS))
    return state


def runs(settings: Any) -> list[dict]:
    keys = ("id", "name", "status", "reason", "created", "updated", "progress", "dataset", "version")
    rows = [_reconciled(files.read_json(f / files.STATE)) for f in files.all_runs(files.runs_root(settings))]
    return [{key: row.get(key) for key in keys} for row in rows]


def active(settings: Any) -> bool:
    """A run is queued or running (the page follows the runs only then)."""
    return bool(_live) or any(r["status"] == files.QUEUED for r in runs(settings))
