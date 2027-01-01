"""
The supervisor of one fine-tuning run: the `train_lora.py --train` process (the engine's Python), parent of the
worker that trains in the training Python.

Before the start (and every resume): the disk must hold the plan's estimated disk + the margin (D114), else REFUSED.
Then, every poll_s:
  - the engine's lease (lease.json: a chat turn needs the VRAM, the owner is not away yet) and the heat
    (thermal_guard: duty cycle / pause / stop) give the state the worker must follow, written into control.json
    with the duty rest and the energy so far (the worker checks them at its next step);
  - while the worker runs the GPU power draw is integrated into Wh and the hottest temperatures kept;
  - a worker that exits PAUSED (it checkpointed and freed the VRAM) is started again from its last checkpoint once
    the state is "run" again and the measured free VRAM holds the plan (on EACH of its GPUs for a run over several,
    FEAT-17: plan.devices); DONE = finished; STOPPED (heat at fear, a cap, the disk) = stopped, a resumable record;
    anything else = failed.
A stop_request.json (finetune_run stop) is a STOP: the worker checkpoints first, the run is left STOPPED (resumable).
At every end (finished, stopped, failed; not when CarlEgid itself stops) the loss chart is drawn (run_report.py).
SIGTERM (CarlEgid stops): the worker is asked to checkpoint, given GRACE_S, and the run is left RESUMABLE.
"""

from __future__ import annotations

import os
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from engine.domains.science.mlresearch.training import run_files as files
from engine.domains.science.mlresearch.training import run_record, run_report
from engine.domains.science.mlresearch.training.run_meter import EnergyMeter, merge_segments
from engine.domains.science.mlresearch.training.thermal_guard import HeatReading, ThermalPolicy

GRACE_S = 120.0                   # SIGTERM: the worker's time to finish its step and write a checkpoint
EXIT_REFUSED = 2


# --------------------------------------------------------------------------- #
# Probes (replaced by fakes in the tests)
# --------------------------------------------------------------------------- #

@dataclass
class Probes:
    heat: Callable[[], HeatReading | None]
    vram_free_mb: Callable[[], float | None]
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    vram_devices: Callable[[], list] | None = None      # every GPU on its own (gpu_memory.GpuDevice); [] = unknown


def live_probes(run_dir: Path) -> Probes:
    """The real readings: the chips' heat through thermal_guard, nvidia-smi for the free VRAM."""
    import asyncio

    from engine.domains.science.mlresearch.training import thermal_guard
    from engine.llm.residency.gpu_memory import query_gpu_devices, query_gpu_memory

    state = thermal_guard.new_state()

    def heat() -> HeatReading | None:
        try:
            return asyncio.run(thermal_guard.read_heat(state))
        except Exception as exc:                  # no sensor on this machine: the run is not stopped for it
            print(f"thermal guard: no reading ({exc})", flush=True)
            return None

    def vram() -> float | None:
        memory = asyncio.run(query_gpu_memory())
        return float(memory.free_mb) if memory.available else None

    def devices() -> list:
        return asyncio.run(query_gpu_devices())

    return Probes(heat, vram, vram_devices=devices)


def worker_launcher(python: str, train_lora: Path, job_file: Path) -> Callable[[Path | None], Any]:
    """Starts the worker in the training Python, Hugging Face offline, resuming from `checkpoint` when given; a plan
    over several GPUs (FEAT-17, plan.world_size) starts one process per GPU through torchrun, a run over several
    computers (PC-5.2) this computer's node of it (the training core's launcher, engine/llm/training/launcher.py)."""
    from engine.llm.training import launcher

    def launch(checkpoint: Path | None):
        world, layout = launcher.local_world(job_file), launcher.layout_from(job_file)
        group = launcher.grouped(job_file)
        command = launcher.command(python, train_lora, job_file, world, checkpoint, layout)
        environment = {**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "HF_DATASETS_OFFLINE": "1",
                       **launcher.gpu_environment(launcher.devices_of(job_file), world),     # the run's GPUs
                       **(launcher.platform_environment() if group else {})}
        if group:
            (Path(job_file).parent / launcher.EXIT_FILE).unlink(missing_ok=True)       # never an older segment's
        process = subprocess.Popen(command, cwd=str(train_lora.parents[2]), env=environment)
        return launcher.Launched(process, Path(job_file).parent) if group else process
    return launch


# --------------------------------------------------------------------------- #
# The loop
# --------------------------------------------------------------------------- #

class Supervisor:
    def __init__(self, run_dir: Path, job: dict, launch: Callable[[Path | None], Any], probes: Probes):
        self.run_dir, self.job, self._launch, self.probes = Path(run_dir), job, launch, probes
        self.limits = job.get("limits") or {}
        self.policy = ThermalPolicy(float(self.limits.get("duty_rest", 1.0)))
        self.energy = EnergyMeter(float(files.read_json(self.run_dir / files.RUN).get("energy_wh") or 0.0))
        self.worker: Any = None
        self.terminating = False
        self._status: tuple | None = None
        self.started = probes.clock()

    def _set(self, status: str, reason: str = "", **extra) -> None:
        """run.json, written only when something in it changes."""
        key = (status, reason, tuple(sorted(extra.items())))
        if key != self._status:
            self._status = key
            run_record.set_status(self.run_dir, status, reason, **extra)

    def terminate(self, *_args) -> None:
        self.terminating = True

    def _refusal(self) -> str:
        plan = self.job.get("plan") or {}
        need = float(plan.get("estimated_disk_mb") or 0.0)
        latest = files.latest_checkpoint(self.run_dir)
        if latest is not None:                    # a resume: what is already on disk is not needed again
            need = max(0.0, need - files.folder_mb(self.run_dir / files.CHECKPOINTS))
        return run_record.disk_refusal(self.run_dir, need, float(self.limits.get("disk_margin_mb") or 0.0))

    def run(self) -> int:
        refusal = self._refusal()
        if refusal:
            self._set(files.REFUSED, refusal, holds_gpu=False)
            print(f"Not started: {refusal}", flush=True)
            return EXIT_REFUSED
        self._set(files.WAITING, "", supervisor_pid=os.getpid(), worker_pid=None, holds_gpu=False)
        while True:
            if self.terminating:
                return self._interrupted()
            heat = self.probes.heat() if self.limits.get("thermal_guard", True) else None
            state, duty, reason = self.policy.decide(heat)
            lease = files.read_json(self.run_dir / files.LEASE)
            if state == files.GO and lease.get("state") == files.PAUSE:
                state, reason = files.PAUSE, str(lease.get("reason") or "the GPU is needed by a chat turn")
            asked = files.read_json(self.run_dir / files.STOP_REQUEST)
            if asked:                                     # the owner's stop wins: the worker checkpoints, then stops
                state, reason = files.STOP, str(asked.get("reason") or "stopped by the owner")
            code = self._worker_poll(state, duty, reason, heat) if self.worker is not None else \
                self._idle(state, reason)
            if code is not None:
                return code
            self.probes.sleep(float(self.limits.get("poll_s") or 2.0))

    def _idle(self, state: str, reason: str) -> int | None:
        """No worker: start one when the state allows it and the VRAM holds the plan; a stop ends the run here."""
        if state == files.STOP:
            return self._end(files.STOPPED, reason)
        if state != files.GO:
            self._set(files.PAUSED if files.latest_checkpoint(self.run_dir) else files.WAITING, reason, holds_gpu=False)
            return None
        waiting = self._vram_wait()
        if waiting:
            self._set(files.WAITING, waiting, holds_gpu=False)
            return None
        files.write_json(self.run_dir / files.CONTROL, {"state": files.GO, "reason": "", "duty_rest": 0.0,
                                                         "energy_wh": round(self.energy.energy_wh, 3)})
        checkpoint = files.latest_checkpoint(self.run_dir)
        self.worker = self._launch(checkpoint)
        self._set(files.RUNNING, f"resumed from {checkpoint.name}" if checkpoint else "",
                  worker_pid=getattr(self.worker, "pid", None), holds_gpu=True)
        return None

    def _vram_wait(self) -> str:
        """Why the worker cannot start for lack of VRAM ('' = it can): the plan's memory on EACH of its GPUs for a
        run with plan.devices (several GPUs, FEAT-17), else in the free VRAM measured (one GPU, or no reading per
        GPU: the check of before)."""
        plan = self.job.get("plan") or {}
        need = float(plan.get("estimated_mb") or 0.0)
        if plan.get("device") != "cuda" or not need:
            return ""
        from engine.llm.training import launcher

        run = launcher.physical(launcher.plan_devices(plan))
        found = self.probes.vram_devices() if run and self.probes.vram_devices is not None else []
        if found:
            from engine.llm.residency.gpu_memory import devices_shortfall

            short = devices_shortfall(found, run, need)
            return f"waiting for free VRAM: {'; '.join(short)}" if short else ""
        free = self.probes.vram_free_mb()
        if free is not None and free < need:
            return f"waiting for {need:.0f} MB of free VRAM ({free:.0f} MB now)"
        return ""

    def _worker_poll(self, state: str, duty: float, reason: str, heat: HeatReading | None) -> int | None:
        self.energy.sample(self.probes.clock(), heat.power_w if heat else None, heat.temperatures if heat else None)
        files.write_json(self.run_dir / files.CONTROL, {"state": state, "reason": reason, "duty_rest": duty,
                                                         "energy_wh": round(self.energy.energy_wh, 3)})
        files.update_json(self.run_dir / files.RUN, energy_wh=round(self.energy.energy_wh, 3),     # status reads them
                          temperatures=dict(heat.temperatures) if heat and heat.temperatures else None)
        code = self.worker.poll()
        if code is None:
            return None
        self.worker = None
        self.energy.gap()
        exit_reason = str((files.read_json(self.run_dir / files.PROGRESS).get("exit") or {}).get("reason") or "")
        self._write_metrics()
        if code == files.EXIT_DONE:
            return self._end(files.FINISHED, "", code)
        if code == files.EXIT_PAUSED:
            self._set(files.PAUSED, exit_reason or reason, worker_pid=None, holds_gpu=False)
            return None
        if code == files.EXIT_STOPPED:
            return self._end(files.STOPPED, exit_reason or reason, files.EXIT_STOPPED)
        return self._end(files.FAILED, f"the worker exited with code {code}", code or 1)

    def _end(self, status: str, reason: str, code: int = files.EXIT_STOPPED) -> int:
        latest = files.latest_checkpoint(self.run_dir)
        self._write_metrics()
        self._set(status, reason, worker_pid=None, holds_gpu=False, last_checkpoint=latest.name if latest else None)
        if not self.terminating:                             # I213 M4: metrics/loss.png (never when CarlEgid stops)
            run_report.finish_run(self.run_dir, self.job)
        print(f"Run {status}" + (f": {reason}" if reason else ""), flush=True)
        return code

    def _interrupted(self) -> int:
        if self.worker is not None:
            self.worker.send_signal(signal.SIGTERM)          # the worker checkpoints at its next step
            try:
                self.worker.wait(timeout=GRACE_S)
            except subprocess.TimeoutExpired:
                self.worker.kill()
            self.worker = None
        return self._end(files.RESUMABLE, "interrupted: CarlEgid stopped", files.EXIT_PAUSED)

    def _write_metrics(self) -> None:
        segments = files.read_lines(self.run_dir / files.METRICS / files.SEGMENTS)
        files.write_json(self.run_dir / files.METRICS / files.RUN_METRICS,
                         merge_segments(segments, self.energy.summary(), self.probes.clock() - self.started))


def supervise(run_dir: Path, job: dict, launch: Callable[[Path | None], Any], probes: Probes) -> int:
    """Runs the loop with SIGTERM routed to a resumable stop."""
    supervisor = Supervisor(run_dir, job, launch, probes)
    previous = signal.signal(signal.SIGTERM, supervisor.terminate)
    try:
        return supervisor.run()
    finally:
        signal.signal(signal.SIGTERM, previous)
