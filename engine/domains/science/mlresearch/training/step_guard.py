"""
The worker's decision at every training step and at every checkpoint (standard library only: it runs inside the
training Python, called by scripts/training/lora_worker.py's trainer callback or by any training loop).

At each step, in this order:
  1. a stop asked by a signal (SIGTERM: CarlEgid stops) or a supervisor that is gone   -> pause (checkpoint, exit)
  2. control.json "stop" (fear-level heat)                                                -> stop (checkpoint, exit)
     control.json "pause" (a chat turn needs the VRAM, worry-level heat, the owner back)  -> pause (checkpoint, exit)
  3. the caps of the run (D113): steps, training wall time, energy (Wh, measured by the supervisor)  -> stop
  4. otherwise go on, resting duty_rest x the step's time first when the heat is above comfort (the duty cycle)
At each checkpoint: only the last K checkpoints of this job are kept, and the free disk must still hold what the run
writes next (adapter, merged model, GGUF) plus the margin (D114), else stop.
Every value is cumulative over the pauses and resumes of the run (progress.json).
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Callable

from engine.domains.science.mlresearch.training import run_files as files


# --------------------------------------------------------------------------- #
# Limits and decisions
# --------------------------------------------------------------------------- #

@dataclass
class Limits:
    max_wall_s: float = 0.0                # 0 = no cap
    max_energy_wh: float = 0.0
    max_steps: int = 0
    keep_checkpoints: int = 2
    disk_margin_mb: float = 10240.0
    disk_need_mb: float = 0.0              # what the run still writes after a checkpoint (adapter, merged model, GGUF)

    @classmethod
    def from_dict(cls, data: dict | None) -> Limits:
        known = {item.name for item in fields(cls)}
        return cls(**{key: value for key, value in (data or {}).items() if key in known})


@dataclass(frozen=True)
class Decision:
    action: str = files.GO                 # run | pause | stop
    reason: str = ""

    @property
    def go(self) -> bool:
        return self.action == files.GO


GO = Decision()


# --------------------------------------------------------------------------- #
# The guard
# --------------------------------------------------------------------------- #

class StepGuard:
    def __init__(self, run_dir: Path, limits: Limits, *, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep, parent_pid: int | None = None,
                 getppid: Callable[[], int] = os.getppid, free_mb: Callable[[Path], float] = files.free_mb,
                 resume_from: Path | None = None):
        self.run_dir = Path(run_dir)
        self.limits = limits
        self._clock, self._sleep, self._getppid, self._free_mb = clock, sleep, getppid, free_mb
        self._parent = parent_pid
        # a resume starts from the progress saved WITH its checkpoint (the steps after it are trained again); a start
        # without a checkpoint starts from zero
        before = files.read_json(Path(resume_from) / files.PROGRESS) if resume_from else {}
        self.wall_before = float(before.get("train_wall_s") or 0.0)      # earlier segments of this run
        self.tokens = int(before.get("tokens") or 0)
        self.started = self._last = clock()
        self.requested = ""
        files.update_json(self.run_dir / files.PROGRESS, exit=None)     # a crash never reports an older exit

    def request(self, reason: str) -> None:
        """A pause asked from outside the loop (the SIGTERM handler): honoured at the next step."""
        self.requested = reason

    def wall_s(self) -> float:
        return self.wall_before + self._clock() - self.started

    def step(self, step: int, tokens: int = 0, loss: float | None = None) -> Decision:
        """After an optimizer step: `tokens` = the tokens trained in it (labels, never padding)."""
        step_s = self._clock() - self._last
        self.tokens += int(tokens)
        control = files.read_json(self.run_dir / files.CONTROL)
        decision = self._decide(int(step), control)
        files.update_json(self.run_dir / files.PROGRESS, step=int(step), loss=loss, tokens=self.tokens,
                          train_wall_s=round(self.wall_s(), 3))
        rest = float(control.get("duty_rest") or 0.0)
        if decision.go and rest > 0 and step_s > 0:
            self._sleep(rest * step_s)                    # the duty cycle: the chip cools between steps
        self._last = self._clock()
        return decision

    def _decide(self, step: int, control: dict) -> Decision:
        if self.requested:
            return Decision(files.PAUSE, self.requested)
        if self._parent is not None and self._getppid() != self._parent:
            return Decision(files.PAUSE, "the supervisor of the run stopped")
        state = control.get("state")
        if state in (files.STOP, files.PAUSE):
            return Decision(state, str(control.get("reason") or state))
        limits = self.limits
        if limits.max_steps and step >= limits.max_steps:
            return Decision(files.STOP, f"step cap reached: {step} of {limits.max_steps} steps")
        if limits.max_wall_s and self.wall_s() >= limits.max_wall_s:
            return Decision(files.STOP, f"wall-time cap reached: {self.wall_s() / 3600:.2f} h of "
                                        f"{limits.max_wall_s / 3600:.2f} h")
        energy = control.get("energy_wh")
        if limits.max_energy_wh and energy is not None and float(energy) >= limits.max_energy_wh:
            return Decision(files.STOP, f"energy cap reached: {float(energy):.0f} Wh of {limits.max_energy_wh:.0f} Wh")
        return GO

    def checkpoint_saved(self) -> Decision:
        """After a checkpoint is written: its progress saved with it, the older ones pruned (last K kept), then the disk
        checked again."""
        latest = files.latest_checkpoint(self.run_dir)
        if latest is not None:
            files.write_json(latest / files.PROGRESS, {**files.read_json(self.run_dir / files.PROGRESS),
                                                       "step": files.checkpoint_step(latest)})
        files.prune_checkpoints(self.run_dir, self.limits.keep_checkpoints)
        size = files.folder_mb(latest) if latest else 0.0
        need = self.limits.disk_need_mb + size + self.limits.disk_margin_mb
        free = self._free_mb(self.run_dir)
        if free < need:
            return Decision(files.STOP, f"disk: {free:.0f} MB free, the run still needs about {need:.0f} MB "
                                        f"(next checkpoint, outputs and the {self.limits.disk_margin_mb:.0f} MB margin)")
        return GO

    def record_exit(self, decision: Decision) -> int:
        """Writes why the worker ends into progress.json; returns its exit code."""
        files.update_json(self.run_dir / files.PROGRESS, exit={"action": decision.action, "reason": decision.reason},
                          train_wall_s=round(self.wall_s(), 3), tokens=self.tokens)
        return {files.GO: files.EXIT_DONE, files.PAUSE: files.EXIT_PAUSED}.get(decision.action, files.EXIT_STOPPED)
