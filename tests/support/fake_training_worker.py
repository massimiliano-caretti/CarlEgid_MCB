"""
A FAKE training worker for the fine-tuning safety tests: a real process that trains nothing (no torch, no GPU, no
model). It runs the same protocol as scripts/training/lora_worker.py: a StepGuard decision and a RunMeter measure at
every step, a checkpoint every `checkpoint_steps` and before a pause / stop, the exit code of run_files.

    python fake_training_worker.py <run_dir> [<checkpoint to resume from>]

Its "weight" follows a seeded deterministic update per step (a pseudo gradient from the seed and the step), saved in
each checkpoint: a resumed run ends with the same step, weight and loss as an uninterrupted one only when the resume
really continues from the checkpoint.
"""

from __future__ import annotations

import json
import os
import random
import signal
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from engine.domains.science.mlresearch.training import run_files as files      # noqa: E402
from engine.domains.science.mlresearch.training.run_meter import RunMeter      # noqa: E402
from engine.domains.science.mlresearch.training.step_guard import GO, Limits, StepGuard   # noqa: E402

TOKENS_PER_STEP = 64


def update(weight: float, seed: int, step: int) -> float:
    gradient = weight - 1.0 + random.Random(seed * 100_003 + step).uniform(-0.1, 0.1)
    return weight - 0.05 * gradient


def main() -> int:
    run_dir = Path(sys.argv[1])
    resume = Path(sys.argv[2]) if len(sys.argv) > 2 else None
    job = files.read_json(run_dir / files.PLAN)
    fake = job.get("fake") or {}
    total, every, delay = int(fake.get("steps", 20)), int(fake.get("checkpoint_steps", 5)), float(fake.get("delay", 0.02))
    seed = int(job.get("seed") or 0)
    guard = StepGuard(run_dir, Limits.from_dict(job.get("limits")), parent_pid=os.getppid(), resume_from=resume)
    signal.signal(signal.SIGTERM, lambda *_: guard.request("CarlEgid stops: checkpoint and pause"))
    meter = RunMeter(None, "cpu")
    weight, start = 0.0, 0
    if resume is not None:
        state = json.loads((resume / "state.json").read_text(encoding="utf-8"))
        weight, start = state["weight"], state["step"]
    decision, step = GO, start
    for step in range(start + 1, total + 1):
        weight = update(weight, seed, step)
        time.sleep(delay)
        loss = (weight - 1.0) ** 2
        meter.step(TOKENS_PER_STEP)
        decision = guard.step(step, TOKENS_PER_STEP, loss)
        if step % every == 0 or not decision.go:
            folder = run_dir / files.CHECKPOINTS / f"checkpoint-{step}"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "state.json").write_text(json.dumps({"weight": weight, "step": step}), encoding="utf-8")
            saved = guard.checkpoint_saved()
            if decision.go and not saved.go:
                decision = saved
        if not decision.go:
            break
    files.append_line(run_dir / files.METRICS / files.SEGMENTS, meter.summary())
    if decision.go:
        (run_dir / files.ADAPTER).mkdir(parents=True, exist_ok=True)
        files.write_json(run_dir / files.ADAPTER / "final.json", {"step": step, "weight": weight,
                                                                  "loss": (weight - 1.0) ** 2})
    return guard.record_exit(decision)


if __name__ == "__main__":
    sys.exit(main())
