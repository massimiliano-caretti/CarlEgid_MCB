# RETIRED by PC-5.2 (2026-12-10): unused, the launcher is now engine/llm/training/launcher.py; delete in a later step.
"""
FEAT-17: how the supervisor starts a worker group over several GPUs (scripts/training/lora_ddp.py has the worker's
side): torchrun with one process per GPU, and rank 0's exit code read back from <run>/worker_exit.json, since
torchrun reports any non-zero exit of a rank as its own failure and every rank exits 0.

The GPUs of a run (plan.devices, set by lora_ddp.choose on a computer with several GPUs) are positions among the
GPUs the training Python sees, in PCI bus order (CUDA_DEVICE_ORDER=PCI_BUS_ID, nvidia-smi's order, also set for the
hardware probe): the worker sees only them (CUDA_VISIBLE_DEVICES) when they are not the first ones, and the engine's
VRAM checks read nvidia-smi's index of each (physical). One GPU: plan.devices is empty and nothing changes.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Mapping

EXIT_FILE = "worker_exit.json"


def command(python: str, script: Path | str, job_file: Path | str, world: int,
            checkpoint: Path | str | None = None) -> list[str]:
    """The worker's command: the script itself for one GPU, torchrun with one process per GPU for more."""
    tail = [str(script), "--worker", str(job_file)] + (["--from-checkpoint", str(checkpoint)] if checkpoint else [])
    if world <= 1:
        return [python, *tail]
    return [python, "-m", "torch.distributed.run", "--standalone", f"--nproc_per_node={world}", *tail]


def world_of(job_file: Path | str) -> int:
    try:
        return int((json.loads(Path(job_file).read_text(encoding="utf-8")).get("plan") or {}).get("world_size") or 1)
    except (OSError, ValueError, TypeError):
        return 1


def plan_devices(plan: Mapping[str, Any]) -> list[int]:
    """The plan's GPUs (positions among the visible ones); the first world_size ones for a plan written before them;
    [] for a run of one GPU on a computer with one."""
    try:
        devices = [int(index) for index in plan.get("devices") or []]
        world = int(plan.get("world_size") or 1)
    except (ValueError, TypeError, AttributeError):
        return []
    return devices or (list(range(world)) if world > 1 else [])


def devices_of(job_file: Path | str) -> list[int]:
    """plan_devices of a job file ([] when it is unreadable)."""
    try:
        return plan_devices(json.loads(Path(job_file).read_text(encoding="utf-8")).get("plan") or {})
    except (OSError, ValueError, AttributeError):
        return []


def _visible(environ: Mapping[str, str]) -> list[str] | None:
    value = environ.get("CUDA_VISIBLE_DEVICES")
    return None if value is None else [entry.strip() for entry in value.split(",") if entry.strip()]


def physical(devices: list[int], environ: Mapping[str, str] | None = None) -> list[int] | None:
    """nvidia-smi's index of each of the run's GPUs; None when it cannot be told (CUDA_VISIBLE_DEVICES by UUID, or a
    position it does not have)."""
    visible = _visible(os.environ if environ is None else environ)
    if visible is None:
        return [int(index) for index in devices]
    try:
        return [int(visible[index]) for index in devices]
    except (ValueError, IndexError):
        return None


def gpu_environment(devices: list[int], world: int, environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """The worker's GPU variables: nvidia-smi's (PCI bus) order as the plan's probe, and only the run's GPUs visible
    when they are not the first `world` ones (their order kept: local rank r trains on devices[r])."""
    environ = os.environ if environ is None else environ
    found = {"CUDA_DEVICE_ORDER": environ.get("CUDA_DEVICE_ORDER") or "PCI_BUS_ID"}
    if not devices or list(devices) == list(range(max(1, world))):
        return found
    visible = _visible(environ)
    try:
        chosen = [visible[index] for index in devices] if visible is not None else [str(int(i)) for i in devices]
    except IndexError:
        return found                                  # positions it does not have: the visible GPUs as they are
    return {**found, "CUDA_VISIBLE_DEVICES": ",".join(chosen)}


class Launched:
    """The worker group as the supervisor sees one worker: its pid and signals, and rank 0's exit code (torchrun
    itself answers 0 when every rank exited 0)."""

    def __init__(self, process: Any, run_dir: Path):
        self._process, self._file = process, Path(run_dir) / EXIT_FILE
        self.pid = process.pid

    def _code(self, code: int | None) -> int | None:
        if code != 0:
            return code
        try:
            return int(json.loads(self._file.read_text(encoding="utf-8"))["code"])
        except (OSError, ValueError, KeyError, TypeError):
            return code

    def poll(self) -> int | None:
        return self._code(self._process.poll())

    def wait(self, timeout: float | None = None) -> int | None:
        return self._code(self._process.wait(timeout=timeout))

    @property
    def returncode(self) -> int | None:
        return self._code(self._process.returncode)

    def send_signal(self, sig: int) -> None:
        self._process.send_signal(sig)

    def terminate(self) -> None:
        self._process.terminate()

    def kill(self) -> None:
        self._process.kill()
