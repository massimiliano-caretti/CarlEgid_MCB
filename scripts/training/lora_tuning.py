"""
The per-machine tuning of the fine-tuning backends (I213 A6): which backend trains fastest on THIS machine at an
equal loss, measured end to end by lora_backend_bench.py and cached in tuning.json. Pure: torch-free, nothing run.

The cache is keyed by the hardware (accelerator, GPU name, total memory, compute capability, driver), by the
package versions each backend was measured with and, for carlegid_triton, by the kernels it had on. A different machine, a driver update or a new torch /
transformers / peft / bitsandbytes / triton / liger / unsloth makes it STALE: it is then ignored with the reason,
and `training_backend: auto` keeps CarlEgid's own path until the bench runs again.

Only backends whose loss stayed within LOSS_TOLERANCE of the plain peft reference (same model, data, seed, rank)
can be picked. A faster backend that lives in another Python (Unsloth pins its own torch / transformers) is never
switched to silently: the choice stays in the planning Python and a note names the faster one and its Python.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SCHEMA = 1
FILE_NAME = "tuning.json"
VERSION_KEYS = ("torch", "transformers", "peft", "bitsandbytes", "triton", "liger_kernel", "unsloth", "unsloth_zoo")
LOSS_TOLERANCE = 0.05                    # max |loss - peft loss| over the measured steps (bf16 numerics)
REFERENCE = "peft"


@dataclass
class Pick:
    backend: str = ""                    # "" = nothing usable measured: the caller keeps its default
    reason: str = ""
    notes: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# Keys
# --------------------------------------------------------------------------- #

def hardware_key(hardware: Any) -> dict:
    """What a measurement depends on in the hardware (the best GPU's identity, not its free memory)."""
    gpu = hardware.best_gpu if getattr(hardware, "gpus", None) else None
    return {"accelerator": hardware.accelerator or "cpu",
            "gpu": gpu.name if gpu else "",
            "total_mb": int(gpu.total_mb) if gpu else 0,
            "compute_capability": gpu.compute_capability if gpu else None,
            "driver": (gpu.driver or "") if gpu else ""}


def versions_key(packages: dict) -> dict:
    return {name: packages.get(name) for name in VERSION_KEYS}


def _changed(old: dict, new: dict, keys) -> list[str]:
    return [f"{key} {old.get(key)} -> {new.get(key)}" for key in keys if old.get(key) != new.get(key)]


# --------------------------------------------------------------------------- #
# Writing (the bench) and reading (the planner)
# --------------------------------------------------------------------------- #

def mark_equal_loss(rows: list[dict], tolerance: float = LOSS_TOLERANCE) -> list[dict]:
    """Each row gets loss_max_diff against the reference row's per-step losses and loss_ok."""
    reference = next((row for row in rows if row.get("backend") == REFERENCE and row.get("losses")), None)
    for row in rows:
        losses = row.get("losses") or []
        if reference is None or not losses:
            row["loss_max_diff"], row["loss_ok"] = None, False
            continue
        pairs = list(zip(losses, reference["losses"]))
        diff = max(abs(a - b) for a, b in pairs) if pairs else None
        row["loss_max_diff"] = round(diff, 5) if diff is not None else None
        row["loss_ok"] = diff is not None and diff <= tolerance and len(pairs) == len(reference["losses"])
    return rows


def build(hardware: Any, rows: list[dict], setup: dict, clock=time.time) -> dict:
    return {"schema": SCHEMA, "measured_at": int(clock()), "hardware": hardware_key(hardware), "setup": setup,
            "tolerance": LOSS_TOLERANCE, "rows": mark_equal_loss(rows)}


def write(path: Path, data: dict) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    temporary.replace(path)
    return path


def read(path: Path) -> dict | None:
    """The cached measurement, or None (missing, unreadable or another schema)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("schema") == SCHEMA and isinstance(data.get("rows"), list) else None


def stale_reason(data: dict, hardware: Any) -> str:
    """'' when the measurement was made on this hardware, else what changed."""
    changed = _changed(data.get("hardware") or {}, hardware_key(hardware),
                       ("accelerator", "gpu", "total_mb", "compute_capability", "driver"))
    return "measured on other hardware: " + ", ".join(changed) if changed else ""


def row_stale(row: dict, packages: dict) -> str:
    """'' when the row's package versions are those of `packages` (the Python that would run it) and, for
    carlegid_triton, its kernels are the ones switched on now (carlegid_kernels.registry)."""
    changed = _changed(row.get("versions") or {}, versions_key(packages), VERSION_KEYS)
    if row.get("backend") == "carlegid_triton":
        from carlegid_kernels.registry import kept
        if sorted(row.get("kernels") or []) != sorted(kept()):
            changed.append(f"kernels {sorted(row.get('kernels') or [])} -> {sorted(kept())}")
    return ", ".join(changed)


# --------------------------------------------------------------------------- #
# The pick of `training_backend: auto`
# --------------------------------------------------------------------------- #

def pick(data: dict | None, hardware: Any, python: str | None, packages: dict) -> Pick:
    """The fastest measured backend at equal loss that runs in `python` with `packages` as installed now."""
    if not data:
        return Pick(reason="no measured comparison of the backends on this machine yet")
    stale = stale_reason(data, hardware)
    if stale:
        return Pick(reason=f"tuning.json is stale ({stale}): run scripts/training/lora_backend_bench.py again")
    rows = [row for row in data["rows"] if row.get("loss_ok") and row.get("tokens_per_s")]
    if not rows:
        return Pick(reason="tuning.json holds no backend with a loss equal to the peft reference")
    rows.sort(key=lambda row: -float(row["tokens_per_s"]))
    here = [row for row in rows if (not row.get("python") or row["python"] == python) and not row_stale(row, packages)]
    best = here[0] if here else None
    notes = []
    for row in rows:
        if row is best or (best is not None and row["tokens_per_s"] <= best["tokens_per_s"]):
            continue
        if row.get("python") and row["python"] != python:
            notes.append(f"{row['backend']} measured faster ({row['tokens_per_s']:.0f} tokens/s) in {row['python']}: "
                         f"--python {row['python']} --backend {row['backend']} to use it")
        else:
            notes.append(f"{row['backend']} measured faster ({row['tokens_per_s']:.0f} tokens/s) with another setup "
                         f"({row_stale(row, packages)}): not used until re-measured as it is now")
    if best is None:
        return Pick(reason="no measured backend runs in this Python as installed now", notes=notes)
    reason = (f"auto: measured fastest here at an equal loss ({best['tokens_per_s']:.0f} tokens/s, "
              f"step {best.get('step_s', 0):.2f} s, peak {best.get('peak_mb', 0)} MB; tuning.json)")
    return Pick(best["backend"], reason, notes)
