"""
The Model Hub page's "Fine-tuned" tab (UNS-9): the models this computer trained, from the training runs (the same
rows as the Training page, training/page_bridge.run_rows, which re-reads nothing that did not change), each with:

  base         the base model folder of the run (plan.json)
  adapter      the LoRA adapter folder and its size, when the run wrote one
  models       the merged / quantised GGUF files of its exports, with their sizes
  ollama       the Ollama model name the export created or planned (export.json), and its state

Read-only: nothing is moved, imported or deleted from here (the Training page's Export does that).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from engine.core.service_views import ToolTurn
from engine.domains.science.mlresearch.training import page_bridge, run_files as files, run_record

MAX_GGUF = 12


def _size(path: Path) -> int:
    try:
        return int(files.folder_mb(path) * 1024 * 1024) if path.is_dir() else path.stat().st_size
    except OSError:
        return 0


def _row(run: dict, run_dir: Path) -> dict[str, Any]:
    plan = files.read_json(run_dir / files.PLAN)
    adapter = run_dir / files.ADAPTER
    whole = files.final_weights(run_dir)                       # FEAT-14: a full fine-tuning's model
    whole = whole if whole is not None and whole.name == files.MODEL else None
    ggufs = sorted(run_dir.glob("export/**/*.gguf"))[:MAX_GGUF] if (run_dir / "export").is_dir() else []
    return {"handle": run["handle"], "status": run.get("status"), "step": run.get("step"), "loss": run.get("loss"),
            "base_model": str(plan.get("base_model") or ""), "data": str(plan.get("data_dir") or ""),
            "method": str((plan.get("plan") or {}).get("method") or ""), "run_dir": str(run_dir),
            "adapter": {"path": str(adapter), "size": _size(adapter)} if adapter.is_dir() else None,
            "full_model": {"path": str(whole), "size": _size(whole)} if whole is not None else None,
            "models": [{"path": str(path), "name": path.name, "size": _size(path)} for path in ggufs],
            "ollama": run.get("export")}


def listing(services: ToolTurn) -> list[dict[str, Any]]:
    """Every run that produced something (an adapter or an export) or is still going, newest first."""
    root = run_record.runs_root(services.settings)
    rows = []
    for run in page_bridge.run_rows(services):
        run_dir = root / run["handle"]
        row = _row(run, run_dir)
        if row["adapter"] or row["full_model"] or row["models"] or row["ollama"] or run.get("status") in files.ACTIVE:
            rows.append(row)
    return rows
