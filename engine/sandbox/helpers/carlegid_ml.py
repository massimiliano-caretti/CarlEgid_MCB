"""
Run tracker imported by the user's training script when CarlEgid starts it (ml_train copies this file next to the
run and puts that folder on PYTHONPATH). Standard library only; nothing is sent anywhere.

    from carlegid_ml import Tracker
    tracker = Tracker()                       # the run folder comes from CARLEGID_ML_RUN_DIR
    start = tracker.resume_step()             # 0, or the step of the latest checkpoint (resume after a stop)
    for step in range(start, steps):
        ...
        tracker.log(step, loss=loss.item(), lr=lr)          # raises TrainingDiverged on NaN / inf / divergence
        if step % 500 == 0:
            torch.save(model.state_dict(), tracker.checkpoint_path(step))   # or safetensors.torch.save_file
        if tracker.should_stop():
            break

Metrics are appended in the MLflow file-store format (<run>/metrics/<name>: "timestamp value step"), so CarlEgid's
ml_train status / ml_runs and MLflow itself read them while the run goes on. Early stop: a non-finite value of a
watched metric, or a loss above `divergence_factor` x its best value after `warmup` steps, writes <run>/STOPPED
with the reason and raises TrainingDiverged (the script ends: no GPU hours wasted). `should_stop()` is True when
CarlEgid asked for a graceful stop (<run>/STOP_REQUESTED). Checkpoints go to <run>/checkpoints/step_<n>.<ext>;
resume_step() finds the latest one.
"""

from __future__ import annotations

import math
import os
import re
import time
from pathlib import Path

WATCHED = ("loss", "train_loss", "train/loss", "val_loss", "eval_loss")


class TrainingDiverged(RuntimeError):
    """The loss became NaN / inf or diverged: the run was stopped early (the reason is in <run>/STOPPED)."""


class Tracker:
    def __init__(self, run_dir: str | None = None, divergence_factor: float | None = None, warmup: int | None = None,
                 watched: tuple[str, ...] = WATCHED):
        folder = run_dir or os.environ.get("CARLEGID_ML_RUN_DIR") or "carlegid_run"
        self.run = Path(folder)
        (self.run / "metrics").mkdir(parents=True, exist_ok=True)
        (self.run / "checkpoints").mkdir(parents=True, exist_ok=True)
        self.factor = float(divergence_factor or os.environ.get("CARLEGID_ML_DIVERGENCE_FACTOR") or 10.0)
        self.warmup = int(warmup if warmup is not None else os.environ.get("CARLEGID_ML_WARMUP") or 50)
        self.watched = watched
        self.best: dict[str, float] = {}
        self.first_step: int | None = None

    def _append(self, name: str, value: float, step: int) -> None:
        safe = re.sub(r"[^\w./-]", "_", name).strip("/.") or "metric"
        path = self.run / "metrics" / safe
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(f"{int(time.time() * 1000)} {value!r} {int(step)}\n")

    def _stop(self, reason: str) -> None:
        (self.run / "STOPPED").write_text(reason + "\n", encoding="utf-8")
        raise TrainingDiverged(reason)

    def log(self, step: int, **metrics: float) -> None:
        if self.first_step is None:
            self.first_step = int(step)
        for name, raw in metrics.items():
            value = float(raw)
            self._append(name, value, step)
            if name not in self.watched:
                continue
            if not math.isfinite(value):
                self._stop(f"{name} = {value} at step {step}: the run diverged (NaN / inf)")
            best = self.best.get(name)
            if best is None or value < best:
                self.best[name] = value
            elif (step - self.first_step >= self.warmup and best > 0 and value > self.factor * best):
                self._stop(f"{name} = {value:.6g} at step {step} is more than {self.factor:g} x its best "
                           f"({best:.6g}): the run diverged")

    def should_stop(self) -> bool:
        return (self.run / "STOP_REQUESTED").exists()

    def checkpoint_path(self, step: int, suffix: str = ".pt") -> str:
        return str(self.run / "checkpoints" / f"step_{int(step):09d}{suffix}")

    def latest_checkpoint(self) -> str | None:
        found = sorted(self.run.glob("checkpoints/step_*"))
        return str(found[-1]) if found else None

    def resume_step(self) -> int:
        latest = self.latest_checkpoint()
        if not latest:
            return 0
        match = re.search(r"step_(\d+)", Path(latest).name)
        return int(match.group(1)) + 1 if match else 0
