"""
The run folder of a fine-tuning run: its file names, states, exit codes and the small JSON files the engine, the
supervisor and the worker exchange (standard library only: the worker imports it in the training Python).

  plan.json        the job: plan, base model, data, limits, seed (written once at the start)
  run.json         the run's state (supervisor; the engine reads it): status, reason, pids, holds_gpu, energy
  host.json        the engine's view of the process it started: {"pid", "user_id", "conversation_id"} (a sandboxed
                   supervisor sees another PID namespace: its own pid in run.json means nothing to the engine)
  lease.json       the engine's GPU lease for the run: {"state": run | pause, "reason"} (absent = run: a run started
                   from the command line has no engine to share the GPU with)
  control.json     what the worker must do at its next step (supervisor): {"state": run | pause | stop, "reason",
                   "duty_rest", "energy_wh"}
  progress.json    the worker's cumulative progress: step, loss, trained tokens, training wall time
  checkpoints/     checkpoint-<step> folders of the running job (only the last K are kept)
  metrics/         segments.jsonl (the worker's measures, one line per segment between pauses), run_metrics.json
                   (the whole run with its energy, written by the supervisor whenever a segment ends)
"""

from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

PLAN, RUN, LEASE, CONTROL, PROGRESS = "plan.json", "run.json", "lease.json", "control.json", "progress.json"
HOST = "host.json"
STOP_REQUEST = "stop_request.json"   # the owner asked to stop (finetune_run stop): checkpoint, then a resumable stop
REPRODUCIBILITY = "reproducibility.json"
CHECKPOINTS, METRICS, ADAPTER = "checkpoints", "metrics", "adapter"
MODEL = "model"                      # FEAT-14: a full fine-tuning's whole model (no adapter); UNS-28 kinds too
SEGMENTS, RUN_METRICS = "segments.jsonl", "run_metrics.json"
CHECKPOINT_PATTERN = re.compile(r"checkpoint-(\d+)$")

# Run states (run.json "status")
WAITING, RUNNING, PAUSED = "waiting", "running", "paused"           # a supervisor is alive
FINISHED, STOPPED, FAILED, REFUSED = "finished", "stopped", "failed", "refused"
RESUMABLE = "resumable"                                              # interrupted (CarlEgid or the computer stopped)
ACTIVE = (WAITING, RUNNING, PAUSED)

# Control states (lease.json / control.json "state")
GO, PAUSE, STOP = "run", "pause", "stop"

# Worker exit codes
EXIT_DONE, EXIT_PAUSED, EXIT_STOPPED = 0, 75, 3


# --------------------------------------------------------------------------- #
# Small JSON files, written atomically (a reader never sees half a file)
# --------------------------------------------------------------------------- #

def read_json(path: Path) -> dict:
    """The file's object, {} when it is missing, unreadable or not an object."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_json(path: Path, data: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(temporary, path)


def update_json(path: Path, **changes) -> dict:
    """Merges `changes` into the file's object (one writer per file: no lock needed)."""
    data = {**read_json(path), **changes}
    write_json(path, data)
    return data


def append_line(path: Path, data: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(data, sort_keys=True) + "\n")


def read_lines(path: Path) -> list[dict]:
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    found = []
    for line in lines:
        try:
            item = json.loads(line)
        except ValueError:
            continue                          # a line cut by a kill: the others still count
        if isinstance(item, dict):
            found.append(item)
    return found


# --------------------------------------------------------------------------- #
# Checkpoints of the running job
# --------------------------------------------------------------------------- #

def checkpoints(run_dir: Path) -> list[Path]:
    """The run's checkpoint folders, oldest first (by step)."""
    folder = Path(run_dir) / CHECKPOINTS
    if not folder.is_dir():
        return []
    found = [(int(match.group(1)), path) for path in folder.iterdir()
             if path.is_dir() and (match := CHECKPOINT_PATTERN.match(path.name))]
    return [path for _, path in sorted(found)]


def latest_checkpoint(run_dir: Path) -> Path | None:
    found = checkpoints(run_dir)
    return found[-1] if found else None


def checkpoint_step(path: Path | None) -> int:
    match = CHECKPOINT_PATTERN.match(Path(path).name) if path else None
    return int(match.group(1)) if match else 0


def prune_checkpoints(run_dir: Path, keep: int) -> list[str]:
    """
    Keeps the last `keep` checkpoints of the RUNNING job (D114: CarlEgid's own temporary files of that run, inside its
    checkpoints folder only); returns the names removed. Nothing outside run_dir/checkpoints is ever touched.
    """
    found = checkpoints(run_dir)
    removed = []
    for path in found[:max(0, len(found) - max(1, int(keep)))]:
        shutil.rmtree(path, ignore_errors=True)
        removed.append(path.name)
    return removed


def folder_mb(path: Path) -> float:
    total = 0
    for file in Path(path).rglob("*"):
        try:
            if file.is_file() and not file.is_symlink():
                total += file.stat().st_size
        except OSError:
            continue
    return total / (1024 * 1024)


def free_mb(path: Path) -> float:
    """Free space of the disk holding `path` (its closest existing parent)."""
    path = Path(path)
    while not path.exists() and path != path.parent:
        path = path.parent
    return shutil.disk_usage(path).free / (1024 * 1024)


def is_weights_folder(path: Path) -> bool:
    """A LoRA adapter (adapter_config.json) or a whole model / a full fine-tuning's checkpoint (config.json)."""
    path = Path(path)
    return (path / "adapter_config.json").is_file() or (path / "config.json").is_file()


def final_weights(run_dir: Path) -> Path | None:
    """The run's trained result: its adapter folder, or (FEAT-14) the fully fine-tuned model; None before the end."""
    adapter = Path(run_dir) / ADAPTER
    if (adapter / "adapter_config.json").is_file():
        return adapter
    model = Path(run_dir) / MODEL
    return model if (model / "config.json").is_file() and not (model / "modules.json").is_file() else None
