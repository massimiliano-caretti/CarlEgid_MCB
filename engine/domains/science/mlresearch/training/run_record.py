"""
The records of the fine-tuning runs: where they live, their limits, their reproducibility record, and the runs an
engine stop interrupted.

  where         <mlresearch.training_dir> or <data_dir>/training (D114); runs in training/lora/<handle>/; backed up
                except checkpoints / merged / GGUF (engine/maintenance/backup_manifest.py)
  limits        the caps of D113 and the disk policy of D114 from the settings, written into plan.json
  record        seed, exact versions (repro.py report), the plan, the dataset version (sha256 of train + validation)
                and the hardware fingerprint, in reproducibility.json; a run resumes only on that dataset version
  interrupted   a run whose supervisor is gone while its record says it runs becomes RESUMABLE (never restarted by
                itself): finetune_run resume handle=<handle> continues it from its last checkpoint; the engine offers
                it once at its next start (a notification to the owner)
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from pathlib import Path
from typing import Any, Callable

from engine.core.service_views import Scheduling
from engine.domains.science.mlresearch.training import run_files as files

logger = logging.getLogger(__name__)

RUNS = "lora"


# --------------------------------------------------------------------------- #
# Where and with which limits
# --------------------------------------------------------------------------- #

def training_root(settings: Any) -> Path:
    from engine.domains.science.mlresearch import ml_settings

    configured = str(getattr(ml_settings(settings), "training_dir", "") or "")
    return Path(configured).expanduser() if configured else Path(settings.paths.data_dir) / "training"


def runs_root(settings: Any) -> Path:
    return training_root(settings) / RUNS


def limits_of(settings: Any, disk_need_mb: float = 0.0) -> dict:
    """The run's limits (step_guard.Limits fields + the supervisor's own) from mlresearch.training_* settings."""
    from engine.domains.science.mlresearch import ml_settings

    ml = ml_settings(settings)
    return {"max_wall_s": float(ml.training_max_hours) * 3600, "max_energy_wh": float(ml.training_max_energy_wh),
            "max_steps": int(ml.training_max_steps), "keep_checkpoints": int(ml.training_keep_checkpoints),
            "disk_margin_mb": float(ml.training_disk_margin_gb) * 1024, "disk_need_mb": float(disk_need_mb),
            "checkpoint_steps": int(ml.training_checkpoint_steps), "thermal_guard": bool(ml.training_thermal_guard),
            "duty_rest": float(ml.training_duty_rest), "poll_s": float(ml.training_poll_s)}


def disk_refusal(folder: Path, estimated_mb: float, margin_mb: float,
                 free_mb: Callable[[Path], float] | None = None) -> str:
    """'' when the disk holds the run's estimate + the margin (D114), else why not."""
    free = (free_mb or files.free_mb)(folder)
    need = float(estimated_mb) + float(margin_mb)
    if free >= need:
        return ""
    return (f"not enough disk: {free / 1024:.1f} GB free, the run needs about {estimated_mb / 1024:.1f} GB "
            f"(checkpoints, adapter, merged model, GGUF) + {margin_mb / 1024:.0f} GB margin")


# --------------------------------------------------------------------------- #
# The reproducibility record
# --------------------------------------------------------------------------- #

def dataset_version(data_dir: Path) -> dict:
    """sha256 of train.jsonl then validation.jsonl (the dataset version) and of each file."""
    whole = hashlib.sha256()
    each = {}
    for name in ("train.jsonl", "validation.jsonl"):
        path = Path(data_dir) / name
        if not path.is_file():
            continue
        single = hashlib.sha256()
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                single.update(block)
                whole.update(block)
        each[name] = single.hexdigest()
    return {"version": whole.hexdigest() if each else None, "files": each}


def dataset_refusal(run_dir: Path) -> str:
    """'' when the run's data are those its record names (or it has no record), else why it cannot continue: the rest
    of the training would run on other data than the start, under the old hash."""
    recorded = files.read_json(Path(run_dir) / files.REPRODUCIBILITY).get("dataset") or {}
    data_dir = files.read_json(Path(run_dir) / files.PLAN).get("data_dir")
    if not recorded.get("version") or not data_dir:
        return ""
    now = dataset_version(Path(data_dir))
    if now["version"] == recorded["version"]:
        return ""
    before = recorded.get("files") or {}
    changed = [name for name in sorted({*before, *now["files"]}) if before.get(name) != now["files"].get(name)]
    return (f"its dataset changed since it started ({', '.join(changed) or 'other files'} in {data_dir}): put the "
            "original files back to continue it, or start a new run on the new data")


def hardware_fingerprint(hardware: dict) -> str:
    """A stable hash of what makes a measure comparable: backend, devices, their memory and capability, RAM, OS."""
    gpus = [{key: gpu.get(key) for key in ("name", "total_mb", "compute_capability", "driver")}
            for gpu in hardware.get("gpus") or []]
    keys = {"backend": hardware.get("backend"), "vendor": hardware.get("vendor"), "gpus": gpus,
            "ram_mb": hardware.get("ram_mb"), "os": hardware.get("os")}
    return hashlib.sha256(json.dumps(keys, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def write_reproducibility(run_dir: Path, python: str, job: dict, hardware: dict,
                          report: Callable[..., dict] | None = None) -> dict:
    """reproducibility.json of the run (repro.py's environment report + the run's own facts)."""
    if report is None:
        from engine.domains.science.mlresearch.repro import report
    record = report(python, Path(job.get("project") or run_dir), None, [int(job.get("seed") or 0)])
    record.update(plan=job.get("plan"), seed=int(job.get("seed") or 0), dataset=dataset_version(Path(job["data_dir"])),
                  hardware=hardware, hardware_fingerprint=hardware_fingerprint(hardware),
                  base_model=job.get("base_model"))
    files.write_json(Path(run_dir) / files.REPRODUCIBILITY, record)
    return record


# --------------------------------------------------------------------------- #
# Run states
# --------------------------------------------------------------------------- #

def set_status(run_dir: Path, status: str, reason: str = "", **extra) -> dict:
    return files.update_json(Path(run_dir) / files.RUN, status=status, reason=reason, updated=time.time(), **extra)


def runs(root: Path) -> list[dict]:
    """Every run under root (run.json + host.json, its folder and handle), newest first."""
    found = []
    for path in sorted(Path(root).glob(f"*/{files.RUN}"), reverse=True):
        record = files.read_json(path)
        if record:
            host = files.read_json(path.parent / files.HOST)
            found.append({**record, **{f"host_{key}": value for key, value in host.items()},
                          "handle": path.parent.name, "run_dir": str(path.parent)})
    return found


def _pid(run: dict) -> Any:
    """The supervisor's PID as the engine sees it (the process it started), else the one the supervisor wrote."""
    return run.get("host_pid") or run.get("supervisor_pid")


def _alive(pid: Any) -> bool:
    from engine.core.platform.os_support import pid_alive

    try:
        return bool(pid) and pid_alive(int(pid))
    except (TypeError, ValueError, OSError):
        return False


def active_run(root: Path) -> dict | None:
    """The run whose supervisor is alive (one GPU job at a time), None when there is none."""
    return next((run for run in runs(root) if run.get("status") in files.ACTIVE and _alive(_pid(run))), None)


def mark_interrupted(root: Path) -> list[dict]:
    """Runs that say they run but whose supervisor is gone become RESUMABLE (never restarted); returns them."""
    marked = []
    for run in runs(root):
        if run.get("status") in files.ACTIVE and not _alive(_pid(run)):
            checkpoint = files.latest_checkpoint(Path(run["run_dir"]))
            set_status(Path(run["run_dir"]), files.RESUMABLE, "interrupted: CarlEgid or the computer stopped",
                       last_checkpoint=checkpoint.name if checkpoint else None, holds_gpu=False)
            marked.append({**run, "status": files.RESUMABLE})
    return marked


def resumable(root: Path) -> list[dict]:
    """Runs that can continue from a checkpoint: interrupted, or stopped by a guard (heat, a cap, the disk)."""
    mark_interrupted(root)
    return [run for run in runs(root) if run.get("status") in (files.RESUMABLE, files.STOPPED)
            and files.latest_checkpoint(Path(run["run_dir"])) is not None]


async def offer_resumable(services: Scheduling) -> str:
    """At the engine's start: each newly interrupted run is offered ONCE to the owner (a notification)."""
    import asyncio

    from engine.core.i18n import msg

    root = runs_root(services.settings)
    if not root.is_dir():
        return ""
    found = await asyncio.to_thread(resumable, root)
    tasks = getattr(getattr(services, "scheduler", None), "tasks", None)
    offered = 0
    for run in found:
        if run.get("offered") or tasks is None:
            continue
        tasks.notify(run.get("host_user_id"), msg("A fine-tuning run can be resumed: {handle}", handle=run["handle"]),
                     msg("It stopped at {checkpoint} ({reason}). Ask CarlEgid to resume it (finetune_run resume "
                         "handle={handle}); it never restarts by itself.", handle=run["handle"],
                         checkpoint=str(run.get("last_checkpoint") or "its last checkpoint"),
                         reason=str(run.get("reason") or "")),
                     run.get("host_conversation_id"))
        files.update_json(Path(run["run_dir"]) / files.RUN, offered=True)
        offered += 1
    if offered:
        logger.info("Fine-tuning: %d run(s) can be resumed (offered to the owner)", offered)
    return ""


def active_gpu_export(root: Path) -> dict | None:
    """
    UNS-7: an export whose importance-matrix pass holds or waits for the GPU (its gpu.json says running and its
    process is alive), the other GPU job of the one-at-a-time rule; None when there is none.
    """
    root = Path(root)
    for path in [*sorted(root.glob("*/export/gpu.json")), *sorted(root.glob("*/export/*/gpu.json"))]:
        state = files.read_json(path)
        if state.get("status") == files.RUNNING and _alive(state.get("pid")):
            return {"handle": path.relative_to(root).parts[0], "status": "exporting (importance matrix)",
                    "gpu": str(path)}
    return None
