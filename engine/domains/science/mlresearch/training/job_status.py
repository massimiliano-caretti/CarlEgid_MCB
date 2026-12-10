"""
I213 M3: what finetune_read status says of a run, read from its files only (nothing is asked to the worker):

  status, reason        run.json (the supervisor)              stop_requested   stop_request.json exists
  kind                  plan.json: lora, embedding or voice (UNS-28; runs of before: lora)
  step, loss, tokens    progress.json (the worker)             tokens_per_s     tokens / training wall time
  total_steps, eta_s    job.json's estimate (examples / (batch x accumulation) x epochs) and the seconds per step so
                        far; None while nothing was trained or the estimate is unknown
  memory_mb             {"estimated": plan, "peak_vram": measured at the last segment's end, "peak_rss"}
  temperature_c         the hottest reading per kind now (run.json, the supervisor's heat guard), else the run's maxima
  energy_wh             so far (the supervisor integrates the GPU power draw)
  progress              one line of all that (the 2026-07-28 task's statusMessage)
  results               the run's resource links (run_results.py)
  export                its Ollama export (I213 E2, export/export.json): route, name, status, step; None if never planned;
                        UNS-7: the newest of it and the checkpoints' exports (export/<checkpoint>/export.json), which
                        then name their checkpoint
"""

from __future__ import annotations

import math
from pathlib import Path

from engine.domains.science.mlresearch.training import job_handles
from engine.domains.science.mlresearch.training import run_files as files
from engine.domains.science.mlresearch.training.run_results import results


def total_steps(train_examples: int, batch_size: int, grad_accum: int, epochs: int) -> int | None:
    """Optimizer steps of a plan (packing and drops ignored: an estimate for the ETA)."""
    per_step = max(1, int(batch_size or 0)) * max(1, int(grad_accum or 0))
    return math.ceil(int(train_examples) / per_step) * max(1, int(epochs)) if train_examples else None


def _number(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _progress_line(row: dict) -> str:
    parts = [row["status"]]
    if row.get("step") is not None:
        parts.append(f"step {row['step']}" + (f"/{row['total_steps']}" if row.get("total_steps") else ""))
    if row.get("loss") is not None:
        parts.append(f"loss {row['loss']:.4g}" if isinstance(row["loss"], float) else f"loss {row['loss']}")
    if row.get("tokens_per_s"):
        parts.append(f"{row['tokens_per_s']:.0f} tok/s")
    if row.get("eta_s"):
        parts.append(f"ETA {row['eta_s'] / 60:.0f} min")
    if row.get("energy_wh") is not None:
        parts.append(f"{float(row['energy_wh']):.1f} Wh")
    if row.get("reason"):
        parts.append(str(row["reason"]))
    return ", ".join(parts)


def export_states(run_dir: Path) -> list[Path]:
    """The run's export.json files: the final adapter's and each checkpoint's (UNS-7)."""
    folder = Path(run_dir) / "export"
    return [folder / "export.json", *sorted(folder.glob("*/export.json"))] if folder.is_dir() else []


def latest_export(run_dir: Path) -> dict:
    """The newest export state of the run ({} when none was planned)."""
    states = [files.read_json(path) for path in export_states(run_dir)]
    states = [state for state in states if state]
    return max(states, key=lambda state: float(state.get("updated") or 0)) if states else {}


def run_status(run_dir: Path, links: bool = True) -> dict:
    """The run's status row; links=False leaves out the result links (the Training page's list: no folder walk)."""
    run_dir = Path(run_dir)
    record = files.read_json(run_dir / files.RUN)
    progress = files.read_json(run_dir / files.PROGRESS)
    measures = files.read_json(run_dir / files.METRICS / files.RUN_METRICS)
    job_file = files.read_json(run_dir / files.PLAN)
    plan = job_file.get("plan") or {}
    job = job_handles.facts(run_dir)
    latest = files.latest_checkpoint(run_dir)
    step, wall, tokens = _number(progress.get("step")), _number(progress.get("train_wall_s")), progress.get("tokens")
    steps = job.get("total_steps")
    eta = round((steps - step) * wall / step, 1) if steps and step and wall and steps > step else None
    temperatures = record.get("temperatures") or measures.get("temperatures_max_c")
    row = {"status": record.get("status") or "starting", "reason": record.get("reason") or "",
           "kind": job_file.get("kind") or "lora",                                       # UNS-28
           "stop_requested": (run_dir / files.STOP_REQUEST).is_file(),
           "step": progress.get("step"), "total_steps": steps, "loss": progress.get("loss"), "tokens": tokens,
           "tokens_per_s": round(float(tokens) / wall, 2) if isinstance(tokens, (int, float)) and wall else None,
           "train_wall_s": progress.get("train_wall_s"), "eta_s": eta, "energy_wh": record.get("energy_wh"),
           "memory_mb": {"estimated": plan.get("estimated_mb") or job.get("estimated_mb"),
                         "peak_vram": _number(measures.get("peak_vram_allocated_mb")),
                         "peak_rss": _number(measures.get("peak_rss_mb"))},
           "temperature_c": temperatures if isinstance(temperatures, dict) else None,
           "checkpoints": [path.name for path in files.checkpoints(run_dir)],
           "latest_checkpoint": latest.name if latest else None,
           "lease": files.read_json(run_dir / files.LEASE) or None, "measures": measures or None}
    export = latest_export(run_dir)
    row["export"] = {key: export.get(key) for key in ("route", "name", "status", "step", "step_label")} if export else None
    if export and export.get("checkpoint"):
        row["export"]["checkpoint"] = export["checkpoint"].get("name")
    if progress.get("techniques"):                   # PC-5.1: the own techniques on, skipped steps, kernel fallbacks
        row["techniques"] = progress["techniques"]
    row["progress"] = _progress_line(row)
    if links:
        row["results"] = results(run_dir)
    return row
