"""
Hardware facts of a fine-tuning run, portable: read through the TRAINING Python's torch (lora_probe.py: CUDA, ROCm,
Intel XPU, Apple MPS or the CPU; device name, total / free memory, compute capability on NVIDIA, bf16; RAM by
psutil on every OS). nvidia-smi is only an extra on NVIDIA (the driver version), or the fallback when no training
Python can be asked. Used by train_lora.py's plan and by the reproducibility record of every run.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

PROBE = Path(__file__).resolve().with_name("lora_probe.py")
VENDORS = {"cuda": "nvidia", "hip": "amd", "xpu": "intel", "mps": "apple", "cpu": "none"}
GPU_BACKENDS = ("cuda", "hip", "xpu", "mps")
TORCH_DEVICE = {"cuda": "cuda", "hip": "cuda", "xpu": "xpu", "mps": "mps", "cpu": "cpu"}   # ROCm torch says "cuda"


# --------------------------------------------------------------------------- #
# Facts
# --------------------------------------------------------------------------- #

@dataclass
class GpuFacts:
    name: str
    total_mb: int
    free_mb: int
    compute_capability: float | None = None
    bf16: bool | None = None                   # None = unknown (then: compute capability >= 8 on NVIDIA)
    driver: str = ""


@dataclass
class HardwareFacts:
    vendor: str = "none"                       # nvidia | amd | intel | apple | none
    gpus: list[GpuFacts] = field(default_factory=list)
    ram_mb: int = 0
    backend: str = ""                          # cuda | hip | xpu | mps | cpu ("" = unknown: nvidia-smi only)
    ram_available_mb: int | None = None
    os: str = ""
    torch: str | None = None
    source: str = ""                           # torch | nvidia-smi

    @property
    def accelerator(self) -> str:
        """The torch backend that trains here ("" = none): from torch, else implied by nvidia-smi's GPUs."""
        if self.backend:
            return self.backend if self.backend in GPU_BACKENDS and self.gpus else ""
        return "cuda" if self.vendor == "nvidia" and self.gpus else ""

    @property
    def best_gpu(self) -> GpuFacts | None:
        return max(self.gpus, key=lambda g: g.free_mb) if self.gpus else None

    def to_dict(self) -> dict:
        return {**asdict(self), "accelerator": self.accelerator}


# --------------------------------------------------------------------------- #
# Readers
# --------------------------------------------------------------------------- #

def _run(command: list[str], timeout: int = 60) -> str | None:
    # FEAT-17: the probe numbers the GPUs in PCI bus order, nvidia-smi's, as the worker does (ddp_launch.gpu_environment)
    environment = {**os.environ, "CUDA_DEVICE_ORDER": os.environ.get("CUDA_DEVICE_ORDER") or "PCI_BUS_ID"}
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, env=environment)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


def _ram_mb() -> int:
    try:
        import psutil

        return psutil.virtual_memory().total // (1024 * 1024)
    except Exception:
        pass
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return 0


def nvidia_smi_gpus(runner: Callable[[list[str]], str | None] = _run) -> list[GpuFacts]:
    """The NVIDIA GPUs as nvidia-smi sees them (also the driver version); [] without it."""
    nvidia_smi = os.environ.get("CARLEGID_NVIDIA_SMI") or shutil.which("nvidia-smi")
    if not nvidia_smi:
        return []
    fields = "name,memory.total,memory.free,compute_cap,driver_version"
    output = runner([nvidia_smi, f"--query-gpu={fields}", "--format=csv,noheader,nounits"])
    if output is None:                         # older drivers: no compute_cap field
        output = runner([nvidia_smi, "--query-gpu=name,memory.total,memory.free", "--format=csv,noheader,nounits"])
    gpus = []
    for line in (output or "").splitlines():
        cells = [c.strip() for c in line.split(",")]
        try:
            capability = float(cells[3]) if len(cells) > 3 and cells[3] not in ("", "[N/A]") else None
            gpus.append(GpuFacts(cells[0], int(float(cells[1])), int(float(cells[2])), capability,
                                 driver=cells[4] if len(cells) > 4 else ""))
        except (ValueError, IndexError):
            continue
    return gpus


def from_probe(data: dict) -> HardwareFacts:
    backend = str(data.get("backend") or "cpu")
    gpus = [GpuFacts(str(d.get("name") or "GPU"), int(d.get("total_mb") or 0), int(d.get("free_mb") or 0),
                     d.get("compute_capability"), d.get("bf16")) for d in data.get("devices") or []]
    return HardwareFacts(vendor=VENDORS.get(backend, "none"), gpus=gpus, ram_mb=int(data.get("ram_mb") or 0),
                         backend=backend, ram_available_mb=data.get("ram_available_mb"), os=str(data.get("os") or ""),
                         torch=data.get("torch"), source="torch")


def detect_hardware(python: str | None = None, runner: Callable[[list[str]], str | None] = _run) -> HardwareFacts:
    """Through the training Python's torch when it answers; nvidia-smi adds the driver (NVIDIA) or is the fallback."""
    facts = None
    if python and Path(python).exists():
        output = runner([python, "-I", str(PROBE)])
        line = (output or "").strip().splitlines()[-1:] or [""]
        try:
            data = json.loads(line[0])
        except ValueError:
            data = None
        if isinstance(data, dict) and data.get("torch"):
            facts = from_probe(data)
    smi = nvidia_smi_gpus(runner) if facts is None or facts.backend == "cuda" else []
    if facts is None:
        facts = HardwareFacts(vendor="nvidia" if smi else "none", gpus=smi, ram_mb=_ram_mb(), source="nvidia-smi",
                              os=f"{platform.system()} {platform.release()} ({platform.machine()})")
    else:
        for gpu, seen in zip(facts.gpus, smi):            # same order: _run sets CUDA_DEVICE_ORDER=PCI_BUS_ID
            if gpu.name == seen.name:                     # (a CUDA_VISIBLE_DEVICES subset may still differ)
                gpu.driver = seen.driver
    return facts


def bitsandbytes_4bit(hardware: HardwareFacts) -> bool:
    """bitsandbytes has a 4-bit backend here: NVIDIA CC >= 6.0, AMD ROCm, Intel XPU, Apple Silicon (its 2026 list)."""
    backend = hardware.accelerator
    if backend == "cuda":
        capability = (hardware.best_gpu.compute_capability if hardware.best_gpu else None)
        return capability is None or capability >= 6.0
    if backend == "mps":
        return sys.platform == "darwin" and platform.machine() == "arm64"
    return backend in ("hip", "xpu")
