"""
What /v1/fine_tuning/jobs shows of a job (proposal item 07), read from the run's own files only (the same files the
Training page and finetune_read status read: job_status.run_status), so the API, the page and the chat never disagree.

  status        the job record (the API's own phases and the state it set) over the queue entry and the run:
                  validating_files   the upload is being imported (dedupe, split, token lengths)
                  queued             waiting in the Training page's queue (one GPU job at a time)
                  running            the run's supervisor is alive (it may be resting for the chat: "carlegid.status")
                  paused             stopped with a checkpoint (POST .../pause, a heat / energy / time cap, or CarlEgid
                                     stopped): POST .../resume continues it
                  succeeded / failed / cancelled
  events        the lifecycle events (stored once each) + one "metrics" event per logged step, read from the newest
                checkpoint's trainer_state.json (the HF Trainer's log_history, logging_steps=1) and the live
                progress.json; ids are stable, so `after` pages work while the run goes on
  checkpoints   the run's kept checkpoints, each with its own logged metrics
  results_csv   the step metrics as OpenAI's result file (step, train_loss, train_accuracy, valid_loss,
                valid_mean_token_accuracy)

Every number is the run's: nothing is estimated here that the run did not record (the ETA is the run's own).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from engine.domains.science.mlresearch.training import run_files as files

VALIDATING, QUEUED, RUNNING, PAUSED = "validating_files", "queued", "running", "paused"
SUCCEEDED, FAILED, CANCELLED = "succeeded", "failed", "cancelled"
TERMINAL = (SUCCEEDED, FAILED, CANCELLED)
_states: dict[str, tuple[int, list[dict]]] = {}           # trainer_state.json -> (mtime, log_history)


# --------------------------------------------------------------------------- #
# The run behind a job
# --------------------------------------------------------------------------- #

def run_dir(runs_root: Path, record: dict) -> Path | None:
    """The job's run folder: the one it recorded, else the newest "<run name>-<YYYYmmdd_HHMMSS>" (finetune_run
    start names a run's folder after its name and the time)."""
    if record.get("run"):
        folder = Path(runs_root) / record["run"]
        return folder if (folder / files.RUN).is_file() else None
    name = record.get("run_name")
    if not name or not Path(runs_root).is_dir():
        return None
    found = sorted(path for path in Path(runs_root).glob(f"{name}-*") if (path / files.RUN).is_file()
                   and path.name[len(name) + 1:].replace("_", "").isdigit())
    return found[-1] if found else None


def status_of(record: dict, row: dict | None, entry: dict | None) -> tuple[str, dict | None]:
    """(the OpenAI status, the error object or None)."""
    if record.get("error"):
        return FAILED, record["error"]
    if record.get("api_state") == CANCELLED:
        return CANCELLED, None
    if record.get("phase") == VALIDATING:
        return VALIDATING, None
    if row is None:
        if entry is None:            # out of the queue without a run: removed on the Training page
            return CANCELLED, None
        if entry.get("state") == "refused":
            return FAILED, {"code": "refused", "message": entry.get("reason") or "the run was refused", "param": None}
        return QUEUED, None
    state = row.get("status")
    if state in files.ACTIVE or state == "starting":
        return RUNNING, None
    if state == files.FINISHED:
        return SUCCEEDED, None
    if state in (files.FAILED, files.REFUSED):
        return FAILED, {"code": state, "message": row.get("reason") or f"the run {state}", "param": None}
    if row.get("latest_checkpoint"):                                  # stopped / resumable: it can go on
        return PAUSED, None
    return FAILED, {"code": "stopped", "message": row.get("reason") or "stopped before its first checkpoint",
                    "param": None}


# --------------------------------------------------------------------------- #
# The logged steps
# --------------------------------------------------------------------------- #

def log_history(folder: Path | None) -> list[dict]:
    """The newest checkpoint's log_history (one entry per logged step, eval entries included), cached per mtime."""
    checkpoint = files.latest_checkpoint(folder) if folder else None
    path = checkpoint / "trainer_state.json" if checkpoint else None
    try:
        stamp = path.stat().st_mtime_ns if path else 0
    except OSError:
        return []
    if not path:
        return []
    known = _states.get(str(path))
    if known and known[0] == stamp:
        return known[1]
    try:
        history = json.loads(path.read_text(encoding="utf-8")).get("log_history") or []
    except (OSError, ValueError, AttributeError):
        return []
    history = [item for item in history if isinstance(item, dict) and isinstance(item.get("step"), int)]
    _states[str(path)] = (stamp, history)
    return history


def _metrics(entry: dict, total: Any) -> dict:
    data = {"step": entry["step"], "total_steps": total}
    for source, target in (("loss", "train_loss"), ("mean_token_accuracy", "train_mean_token_accuracy"),
                           ("eval_loss", "valid_loss"), ("eval_mean_token_accuracy", "valid_mean_token_accuracy"),
                           ("learning_rate", "learning_rate"), ("grad_norm", "grad_norm"), ("epoch", "epoch")):
        if isinstance(entry.get(source), (int, float)) and not isinstance(entry.get(source), bool):
            data[target] = entry[source]
    return data


def metric_events(job_id: str, record: dict, row: dict | None, folder: Path | None) -> list[dict]:
    """One "metrics" event per logged step (train and eval merged per step), the live step last."""
    if row is None or folder is None:
        return []
    total, started = row.get("total_steps"), float(record.get("started_at") or record.get("created_at") or 0)
    per_step = (float(row["train_wall_s"]) / float(row["step"])) if row.get("train_wall_s") and row.get("step") else 0
    steps: dict[int, dict] = {}
    for entry in log_history(folder):
        steps.setdefault(entry["step"], {"step": entry["step"]}).update(entry)
    if isinstance(row.get("step"), int) and row["step"] not in steps and row.get("loss") is not None:
        steps[row["step"]] = {"step": row["step"], "loss": row["loss"]}
    events = []
    for step in sorted(steps):
        data = _metrics(steps[step], total)
        if len(data) <= 2:                                           # nothing measured at this step
            continue
        loss = f", train loss {data['train_loss']:.4f}" if "train_loss" in data else ""
        valid = f", valid loss {data['valid_loss']:.4f}" if "valid_loss" in data else ""
        events.append({"id": f"ftevent-{job_id.removeprefix('ftjob-')}-s{step}",
                       "created_at": int(started + step * per_step), "at": started + step * per_step,
                       "level": "info", "type": "metrics",
                       "message": f"Step {step}" + (f"/{total}" if total else "") + loss + valid, "data": data})
    return events


def results_csv(folder: Path | None) -> str:
    """OpenAI's result file: one row per logged training step (valid columns filled where an eval ran)."""
    rows, evals = ["step,train_loss,train_accuracy,valid_loss,valid_mean_token_accuracy"], {}
    history = log_history(folder)
    for entry in history:
        if "eval_loss" in entry:
            evals[entry["step"]] = entry

    def cell(value: Any) -> str:
        return f"{value:.6g}" if isinstance(value, (int, float)) and not isinstance(value, bool) else ""
    for entry in history:
        if "loss" in entry:
            valid = evals.get(entry["step"], {})
            rows.append(",".join([str(entry["step"]), cell(entry.get("loss")), cell(entry.get("mean_token_accuracy")),
                                  cell(valid.get("eval_loss")), cell(valid.get("eval_mean_token_accuracy"))]))
    return "\n".join(rows) + "\n"


# --------------------------------------------------------------------------- #
# The OpenAI objects
# --------------------------------------------------------------------------- #

def model_id(record: dict) -> str:
    return f"ft:{record.get('model')}:{record.get('suffix') or 'carlegid'}:{record['id']}"


def _hyperparameters(record: dict, folder: Path | None) -> dict:
    """The values the run trains with once planned (plan.json), else the request's ("auto" where not given)."""
    asked = dict(record.get("hyperparameters") or {})
    plan = files.read_json(folder / files.PLAN).get("plan") if folder else None
    if not plan:
        return asked
    rate = (record.get("args") or {}).get("learning_rate") or plan.get("learning_rate") or 2e-4
    return {"n_epochs": plan.get("epochs") or asked.get("n_epochs"),
            "batch_size": int(plan.get("batch_size") or 1) * int(plan.get("grad_accum") or 1),
            "learning_rate_multiplier": round(float(rate) / 2e-4, 6)}


def job_object(record: dict, row: dict | None, entry: dict | None, folder: Path | None) -> dict:
    status, error = status_of(record, row, entry)
    export = (row or {}).get("export") or {}
    served = export.get("name") if export.get("status") == "finished" else None
    hyper = _hyperparameters(record, folder)
    eta = (row or {}).get("eta_s")
    created = int(record.get("created_at") or 0)
    detail = None
    if row is not None:
        detail = {key: row.get(key) for key in ("status", "reason", "step", "total_steps", "loss", "tokens_per_s",
                                                "eta_s", "energy_wh", "memory_mb", "temperature_c", "checkpoints",
                                                "export", "progress")}
        detail["run"] = folder.name if folder else None
    elif entry is not None:
        detail = {"status": entry.get("state"), "reason": entry.get("reason") or "", "queue_entry": entry.get("id")}
    return {
        "object": "fine_tuning.job", "id": record["id"], "created_at": created, "error": error,
        "fine_tuned_model": served, "finished_at": record.get("finished_at"),
        "hyperparameters": hyper, "model": record.get("model"), "organization_id": "carlegid-local",
        "result_files": [record["result_file"]] if record.get("result_file") else [], "seed": record.get("seed"),
        "status": status, "trained_tokens": (row or {}).get("tokens") if status == SUCCEEDED else None,
        "training_file": record.get("training_file"), "validation_file": record.get("validation_file"),
        "estimated_finish": int(time.time() + eta) if eta and status == RUNNING else None,
        "integrations": [], "metadata": record.get("metadata"), "user_provided_suffix": record.get("suffix"),
        "method": {"type": "supervised", "supervised": {"hyperparameters": hyper}},
        "carlegid": {**(detail or {}), "dataset": record.get("dataset"), "import": record.get("import_summary"),
                     "adapter_model": model_id(record) if status == SUCCEEDED else None},
    }


def checkpoint_objects(record: dict, folder: Path | None) -> list[dict]:
    """The run's kept checkpoints, newest first, each with the metrics logged at its step."""
    if folder is None:
        return []
    by_step: dict[int, dict] = {}
    for entry in log_history(folder):
        by_step.setdefault(entry["step"], {}).update(entry)
    found = []
    for path in reversed(files.checkpoints(folder)):
        step = files.checkpoint_step(path)
        try:
            created = int(path.stat().st_mtime)
        except OSError:
            continue
        found.append({"object": "fine_tuning.job.checkpoint",
                      "id": f"ftckpt-{record['id'].removeprefix('ftjob-')}-{step}", "created_at": created,
                      "fine_tuned_model_checkpoint": f"{model_id(record)}:ckpt-step-{step}",
                      "fine_tuning_job_id": record["id"], "step_number": step,
                      "metrics": {key: value for key, value in _metrics(by_step.get(step, {"step": step}),
                                                                       None).items() if key != "total_steps"},
                      "carlegid": {"checkpoint": path.name}})
    return found
