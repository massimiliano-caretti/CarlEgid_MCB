"""
The engine's side of a fine-tuning run: its preemptible GPU lease (D113) and the start conditions, as lease.json.

  admission       before the start: the chat model must be able to stay (the run's plan + the chat model's room
                  when it is not loaded <= the usable free VRAM); otherwise the owner frees VRAM with ml_free_vram
  owner away      with mlresearch.training_only_when_away the run starts, and resumes after a chat turn took the VRAM,
                  only when no chat turn ran for training_away_after_s; once running, chat requests whose model is
                  already in VRAM run beside it
  preemption      a turn whose model is not loaded whole (chat_priority.yield_background) or a generation asks the
                  lease for the VRAM: lease.json says "pause", the supervisor's worker checkpoints and exits, run.json
                  says holds_gpu false and the lease gives way; it resumes when the owner is away again
  GPUs           FEAT-17: the lease names the run's GPUs (plan.json's devices, nvidia-smi's indices) once the plan is
                written, so a turn whose model fits whole on another GPU lets the run go on; one GPU: unnamed (all)
UNS-7: an export's importance-matrix pass is kept the same way (record gpu.json, lease.json in its export folder:
keep_lease's names).
"""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import Any, Callable

from engine.domains.science.mlresearch.training import run_files as files
from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

MB = 1024 * 1024


# --------------------------------------------------------------------------- #
# Admission
# --------------------------------------------------------------------------- #

async def chat_room_mb(services: ModelAccess) -> tuple[str, float]:
    """(the chat model, the VRAM it needs when it is not loaded now; 0 when it is or it is unknown)."""
    from engine.llm.residency.residency import LOAD_OVERHEAD_MB, LOAD_OVERHEAD_RATIO

    model = str(getattr(getattr(services.settings, "ollama", None), "default_model", "") or "")
    residency = getattr(services, "residency", None)
    try:
        resident = await residency.resident_model() if residency is not None else None
        if resident is not None:
            return resident.name, 0.0
        info = await services.models.get(model) if model else None
    except Exception as exc:                          # unknown: nothing reserved, the measured free VRAM decides
        logger.debug("Fine-tuning admission: the chat model is not readable: %s", exc)
        return model, 0.0
    size = float(getattr(info, "size_bytes", 0) or 0)
    return model, (size * LOAD_OVERHEAD_RATIO / MB + LOAD_OVERHEAD_MB) if size else 0.0


# --------------------------------------------------------------------------- #
# The keeper
# --------------------------------------------------------------------------- #

class LeaseKeeper:
    def __init__(self, services: ModelAccess, run_dir: Path, alive: Callable[[], bool], *, only_when_away: bool = True,
                 away_after_s: float = 600.0, wait_s: float = 120.0, poll_s: float = 1.0,
                 clock: Callable[[], float] = time.monotonic, record: str = files.RUN, lease: str = files.LEASE,
                 holder: str = ""):
        self.services, self.run_dir, self.alive = services, Path(run_dir), alive
        self.record, self.lease, self.holder = record, lease, holder or f"fine-tuning {Path(run_dir).name}"
        self.only_when_away, self.away_after_s = bool(only_when_away), float(away_after_s)
        self.wait_s, self.poll_s, self._clock = float(wait_s), float(poll_s), clock
        self.gated = self.only_when_away             # the next start waits for the owner to be away
        self._quiet_since: float | None = None
        self._written: dict | None = None
        self._devices_read = False

    def _gpu(self):
        return getattr(self.services, "gpu", None) or getattr(getattr(self.services, "ollama", None), "gpu", None)

    def _away(self, gpu: Any) -> bool:
        """No chat turn for away_after_s (residency idle) and no generation."""
        residency = getattr(self.services, "residency", None)
        quiet = (residency is None or residency.is_idle()) and not getattr(gpu, "generation_busy", False)
        now = self._clock()
        if not quiet:
            self._quiet_since = None
            return False
        if self._quiet_since is None:
            self._quiet_since = now
        return now - self._quiet_since >= self.away_after_s

    def _write(self, state: str, reason: str) -> None:
        data = {"state": state, "reason": reason}
        if data != self._written:
            files.write_json(self.run_dir / self.lease, data)
            self._written = data

    def _name_devices(self, lease: Any) -> None:
        """The run's GPUs on the lease, read once from its plan (none named: the lease stands for every GPU)."""
        if self._devices_read:
            return
        job = files.read_json(self.run_dir / files.PLAN)
        if not job:                                   # not written yet (or half): the next look reads it
            return
        from engine.domains.science.mlresearch.training import ddp_launch

        self._devices_read = True
        run = ddp_launch.physical(ddp_launch.plan_devices(job.get("plan") or {}))
        if run:
            lease.devices = frozenset(run)

    def tick(self, lease: Any, gpu: Any) -> bool:
        """One look; False when the run is over (the keeper ends and the lease is released)."""
        self._name_devices(lease)
        record = files.read_json(self.run_dir / self.record)
        if record.get("status") and record["status"] not in files.ACTIVE:
            return False
        away = self._away(gpu)
        lease.holding(bool(record.get("holds_gpu")))     # not holding: a preemption returns at once
        if lease.requested:
            quiet_now = self._quiet_since is not None
            if not record.get("holds_gpu") and (away or (quiet_now and not self.only_when_away)):
                lease.resume()                        # given way, the turn is over: the run takes the GPU back
            else:
                self.gated = self.only_when_away
                self._write(files.PAUSE, lease.reason or "the GPU is needed by a chat turn")
                return True
        if self.gated and not away:
            self._write(files.PAUSE, f"waiting for the owner to be away (no chat turn for {self.away_after_s:.0f} s)")
            return True
        self.gated = False
        self._write(files.GO, "")
        return True

    async def run(self) -> None:
        gpu = self._gpu()
        if gpu is None or not hasattr(gpu, "preemptible"):
            self._write(files.GO, "")                 # no coordinator (no GPU sharing to do): the run goes on
            return
        async with gpu.preemptible(self.holder, self.wait_s) as lease:
            while self.alive():
                if not self.tick(lease, gpu):
                    break
                await asyncio.sleep(self.poll_s)
        logger.info("%s: GPU lease released", self.holder)


def keep_lease(services: ModelAccess, run_dir: Path, alive: Callable[[], bool], **names: str) -> asyncio.Task:
    """Starts the keeper as a tracked background task of the engine (AR-18), with the mlresearch.training_* settings;
    `names` (record, lease, holder) for another job than a run (an export's imatrix pass)."""
    from engine.core.background_tasks import background
    from engine.domains.science.mlresearch import ml_settings

    ml = ml_settings(services.settings)
    keeper = LeaseKeeper(services, run_dir, alive, only_when_away=bool(ml.training_only_when_away),
                         away_after_s=float(ml.training_away_after_s), wait_s=float(ml.training_preempt_wait_s),
                         **names)
    return background.spawn(keeper.run(), name=f"{names['holder']} lease" if names.get("holder")
                            else f"fine-tuning lease {Path(run_dir).name}")
