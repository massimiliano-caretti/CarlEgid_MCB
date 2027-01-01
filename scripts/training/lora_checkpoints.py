"""
UNS-7: the checkpoints of a fine-tuning run as export sources (train_lora.py --list-checkpoints, finetune_read
checkpoints, the Training page's picker, finetune_run export checkpoint=...). Read from the run's files only.

  rows      one per checkpoints/checkpoint-<step> folder (oldest first) and the final adapter: step, the train loss
            and the eval loss logged AT that step (the Trainer's trainer_state.json log_history; the final adapter's
            eval loss from metrics/eval.json), size and time
  choice    "" / "final" (the run's adapter, today's default), "latest" (the newest checkpoint), "best" (the lowest
            eval loss logged at a source's own step; refused with the reason when none was), or a checkpoint's name
            ("checkpoint-150", or just "150")

An eval loss logged at another step is never moved onto a checkpoint: the weights saved at step N were not the ones
evaluated at step M.

  export_path  FEAT-16: the folder a chosen checkpoint exports from; a PiSSA / OLoRA run's checkpoint holds the adapter
               of the residual base, so it is first converted for the original base into the export folder
               (lora_variants.export_source; the only write, and only for such a run)
"""

from __future__ import annotations

import json
from pathlib import Path

from engine.domains.science.mlresearch.training import run_files as files

FINAL, LATEST, BEST = "final", "latest", "best"
STATE = "trainer_state.json"
MB = 1024 * 1024


# --------------------------------------------------------------------------- #
# The losses the Trainer logged
# --------------------------------------------------------------------------- #

def _history(path: Path) -> list[dict]:
    try:
        history = json.loads(path.read_text(encoding="utf-8")).get("log_history")
    except (OSError, ValueError, AttributeError):
        return []
    return [entry for entry in history if isinstance(entry, dict)] if isinstance(history, list) else []


def _losses(history: list[dict]) -> tuple[dict[int, float], dict[int, float]]:
    """({step: train loss}, {step: eval loss}) of a log history."""
    train, evaluated = {}, {}
    for entry in history:
        step = entry.get("step")
        if not isinstance(step, int):
            continue
        for key, into in (("loss", train), ("eval_loss", evaluated)):
            if isinstance(entry.get(key), (int, float)) and not isinstance(entry[key], bool):
                into[step] = float(entry[key])
    return train, evaluated


def _weights_mb(folder: Path) -> float:
    return sum(path.stat().st_size for path in folder.glob("adapter_model.*") if path.is_file()) / MB


def _row(name: str, folder: Path, step: int | None, train: float | None, evaluated: float | None) -> dict:
    marker = folder / STATE if (folder / STATE).is_file() else folder / "adapter_config.json"
    try:
        when = marker.stat().st_mtime
    except OSError:
        when = None
    return {"name": name, "step": step, "train_loss": train, "eval_loss": evaluated,
            "size_mb": round(files.folder_mb(folder), 1), "adapter_mb": round(_weights_mb(folder), 1),
            "time": when, "path": str(folder)}


# --------------------------------------------------------------------------- #
# The rows
# --------------------------------------------------------------------------- #

def list_checkpoints(run_dir: Path) -> list[dict]:
    """Every export source of the run, oldest first, the final adapter last (when the run finished)."""
    run_dir = Path(run_dir)
    found = [path for path in files.checkpoints(run_dir) if files.is_weights_folder(path)]    # FEAT-14: full too
    history = _history(found[-1] / STATE) if found else []      # the newest holds every step before it
    train, evaluated = _losses(history)
    rows = []
    for path in found:
        step = files.checkpoint_step(path)
        if step not in train and step not in evaluated:
            own_train, own_eval = _losses(_history(path / STATE))
            train, evaluated = {**own_train, **train}, {**own_eval, **evaluated}
        rows.append(_row(path.name, path, step, train.get(step), evaluated.get(step)))
    adapter = files.final_weights(run_dir)                       # the adapter, or a full model (FEAT-14)
    if adapter is not None:
        progress = files.read_json(run_dir / files.PROGRESS)
        final = files.read_json(run_dir / files.METRICS / "eval.json")
        final_eval = final.get("quantised_eval_loss", final.get("eval_loss"))    # INF-9: the checkpoints' own precision
        step = progress.get("step") if isinstance(progress.get("step"), int) else None
        loss = progress.get("loss") if isinstance(progress.get("loss"), (int, float)) else train.get(step)
        rows.append(_row(FINAL, adapter, step, loss, float(final_eval) if isinstance(final_eval, (int, float))
                         else evaluated.get(step)))
    return rows


def best(rows: list[dict]) -> tuple[dict | None, str]:
    """(the row with the lowest eval loss at its own step, "") or (None, why there is none)."""
    scored = [row for row in rows if row.get("eval_loss") is not None]
    if scored:
        return min(scored, key=lambda row: (row["eval_loss"], row["step"] or 0)), ""
    if not rows:
        return None, "the run has no checkpoint and no final adapter yet"
    return None, ("no eval loss was logged at the step of any checkpoint or of the final adapter (a run without a "
                  "validation set, or evaluations at epoch ends that no checkpoint matches): choose a checkpoint by "
                  "name, latest or final")


def resolve(run_dir: Path, choice: str = "") -> tuple[dict | None, str]:
    """(the chosen source's row, "") or (None, the refusal). "" and final are the run's adapter, as before UNS-7."""
    choice = str(choice or FINAL).strip().lower()
    rows = list_checkpoints(run_dir)
    if choice == BEST:
        return best(rows)
    if choice == FINAL:
        found = next((row for row in rows if row["name"] == FINAL), None)
        return (found, "") if found else (None, f"{Path(run_dir).name} has no final adapter yet: export a finished "
                                                "run, or choose one of its checkpoints")
    saved = [row for row in rows if row["name"] != FINAL]
    if choice == LATEST:
        return (saved[-1], "") if saved else (None, f"{Path(run_dir).name} has no checkpoint")
    name = choice if choice.startswith("checkpoint-") else f"checkpoint-{choice}"
    found = next((row for row in saved if row["name"] == name), None)
    if found:
        return found, ""
    names = ", ".join(row["name"] for row in saved) or "none"
    return None, f"no checkpoint {choice} in {Path(run_dir).name} (checkpoints: {names}; or latest, best, final)"


def export_path(row: dict, run_dir: Path, folder: Path) -> Path:
    """FEAT-16: the folder a checkpoint's row exports from (converted first for a PiSSA / OLoRA run)."""
    from lora_variants import export_source

    return export_source(Path(row["path"]), Path(run_dir), Path(folder))


# --------------------------------------------------------------------------- #
# The command line's table
# --------------------------------------------------------------------------- #

def _number(value, digits: int = 4) -> str:
    return f"{value:.{digits}g}" if isinstance(value, (int, float)) else "-"


def format_rows(run_dir: Path, rows: list[dict]) -> str:
    if not rows:
        return f"{Path(run_dir).name}: no checkpoint and no final adapter"
    import time

    top, reason = best(rows)
    lines = [f"{'source':<18} {'step':>7} {'train loss':>11} {'eval loss':>10} {'size MB':>9}  saved"]
    for row in rows:
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(row["time"])) if row.get("time") else "-"
        lines.append(f"{row['name']:<18} {row['step'] if row['step'] is not None else '-':>7} "
                     f"{_number(row['train_loss']):>11} {_number(row['eval_loss']):>10} {row['size_mb']:>9.1f}  {when}")
    lines.append(f"best: {top['name']} (eval loss {_number(top['eval_loss'])})" if top else f"best: none ({reason})")
    return "\n".join(lines)
