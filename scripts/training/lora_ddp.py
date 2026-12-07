"""
FEAT-17: data-parallel training over several GPUs of this computer (DDP, through torchrun), opt-in
(mlresearch.training_gpus: 1 = one GPU as before; N = up to N GPUs; 0 = every usable one).

Every process trains its share of each batch on its own GPU; the gradients are averaged at every step (DDP), so the
result is the run of one GPU with an N times larger batch: the plan divides the gradient accumulation by N to keep
the effective batch. Only rank 0 reads and writes the run's files (progress, checkpoints' records, metrics, the
adapter) and decides pause / stop / caps (the StepGuard); its decision reaches the other ranks at the same step
(a broadcast), so they stop together, after the same checkpoint. torchrun reports a failure for any non-zero exit,
so rank 0 writes its exit code to <run>/worker_exit.json and every rank exits 0; the supervisor's launcher reads it.

Pure (the plan and the tests): choose(...); the launcher is the engine's (training/ddp_launch.py: command, Launched).
In the training Python: world, rank, local_rank, main, device_index, Follower, agree, finish.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any

from engine.domains.science.mlresearch.training.ddp_launch import EXIT_FILE, Launched, command, world_of  # noqa: F401

USABLE_SHARE = 0.90


# --------------------------------------------------------------------------- #
# The plan (pure)
# --------------------------------------------------------------------------- #

def choose(plan: Any, hardware: Any, wanted: int, own_accumulation: bool = False) -> None:
    """The GPUs the run uses: up to `wanted` (0 = all) of the computer's GPUs where the plan's memory fits; one GPU
    (the plan of before) unless at least two fit. own_accumulation: the owner's gradient accumulation is kept (the
    effective batch then grows N times).
    plan.devices: the GPUs' positions in hardware.gpus (PCI bus order, lora_hardware), set only on a computer with
    several GPUs: the one the plan was sized on (the most free memory) for one GPU, the chosen ones for several; the
    launcher shows the worker only them and the engine checks the VRAM of each (ddp_launch)."""
    if not getattr(plan, "ok", False) or plan.device != "cuda":
        return
    every = list(getattr(hardware, "gpus", None) or [])
    if len(every) > 1:                                # one GPU: the one the plan's budget was read on (best_gpu)
        plan.devices = [max(range(len(every)), key=lambda index: every[index].free_mb)]
    if wanted == 1:
        return
    gpus = [index for index, gpu in enumerate(every) if gpu.free_mb * USABLE_SHARE >= plan.estimated_mb]
    count = len(gpus) if wanted <= 0 else min(wanted, len(gpus))
    notes = list(getattr(plan, "notes", []))
    if count < 2:
        if len(every) > 1:
            notes.append("several GPUs, but the plan's memory fits on fewer than two: one GPU")
            plan.notes = notes
        return
    if plan.backend == "unsloth":
        notes.append("the unsloth backend trains on one GPU here: one GPU")
        plan.notes = notes
        return
    plan.devices = sorted(sorted(gpus, key=lambda index: -every[index].free_mb)[:count])   # the roomiest ones
    plan.world_size = count
    if not own_accumulation:
        plan.grad_accum = max(1, math.ceil(plan.grad_accum / count))
    notes.append(f"{count} GPUs in data parallel (DDP): each trains its share of every batch, the gradients averaged; "
                 f"{plan.batch_size} x {plan.grad_accum} per GPU, {plan.batch_size * plan.grad_accum * count} "
                 "examples per step")
    plan.notes = notes


# --------------------------------------------------------------------------- #
# In the training Python
# --------------------------------------------------------------------------- #

def world() -> int:
    return int(os.environ.get("WORLD_SIZE", "1") or 1)


def rank() -> int:
    return int(os.environ.get("RANK", "0") or 0)


def local_rank() -> int:
    return int(os.environ.get("LOCAL_RANK", "0") or 0)


def main() -> bool:
    return rank() == 0


def device_index() -> int:
    """The GPU of this process (0 with one GPU)."""
    return local_rank() if world() > 1 else 0


class Follower:
    """The StepGuard of a rank other than 0: no file, no decision of its own (rank 0's reaches it by agree())."""

    def __init__(self):
        from engine.domains.science.mlresearch.training.step_guard import GO

        self._go = GO
        self.tokens = 0

    def request(self, reason: str) -> None:
        pass

    def step(self, step: int, tokens: int = 0, loss: float | None = None):
        return self._go

    def checkpoint_saved(self):
        return self._go

    def record_exit(self, decision: Any) -> int:
        return 0


def agree(flag: bool, torch: Any) -> bool:
    """Rank 0's flag on every rank (one broadcast); the flag itself with one process."""
    if world() <= 1 or not torch.distributed.is_available() or not torch.distributed.is_initialized():
        return flag
    backend = torch.distributed.get_backend()
    device = f"cuda:{local_rank()}" if backend == "nccl" else "cpu"
    value = torch.tensor([1 if flag else 0], dtype=torch.int32, device=device)
    torch.distributed.broadcast(value, src=0)
    return bool(int(value.item()))


def finish(run_dir: Path, code: int) -> int:
    """With several processes: rank 0 writes its exit code for the launcher and every rank exits 0."""
    if world() <= 1:
        return code
    if main():
        path = Path(run_dir) / EXIT_FILE
        temporary = path.with_name(f".{path.name}.tmp")
        temporary.write_text(json.dumps({"code": int(code)}), encoding="utf-8")
        temporary.replace(path)
    return 0


__all__ = ["EXIT_FILE", "Follower", "Launched", "agree", "choose", "command", "device_index", "finish", "local_rank",
           "main", "rank", "world", "world_of"]
