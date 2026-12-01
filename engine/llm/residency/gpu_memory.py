"""
System memory queries: the VRAM of the NVIDIA GPUs, summed (nvidia-smi) and the RAM (/proc/meminfo).

Without nvidia-smi (no NVIDIA GPU, another vendor) GpuMemory.available is False and the planner works on the RAM.
The memory planner looks query_gpu_memory up through engine/llm/residency/memory_planner/ (tests replace it there).

FEAT-17: a fine-tuning run over several GPUs needs its memory on EACH of its GPUs, not in their sum:
query_gpu_devices reads every GPU on its own (nvidia-smi's index, the PCI bus order the training processes use too,
CUDA_DEVICE_ORDER=PCI_BUS_ID), devices_shortfall says which GPUs of a run lack room.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


@dataclass
class GpuMemory:
    total_mb: int = 0
    used_mb: int = 0
    free_mb: int = 0
    available: bool = False


async def query_gpu_memory() -> GpuMemory:
    """Memory of the NVIDIA GPUs (nvidia-smi), summed over all of them (as contention.parse_gpu_memory does)."""
    from engine.core.platform.os_support import nvidia_smi
    from engine.core.platform.probes import run_quick
    code, output = await run_quick(
        [nvidia_smi(), "--query-gpu=memory.total,memory.used,memory.free", "--format=csv,noheader,nounits"], timeout=10)
    try:
        if code != 0:
            return GpuMemory()
        rows = [[int(v) for v in line.split(",")] for line in output.splitlines() if line.strip()]
        total, used, free = (sum(row[i] for row in rows) for i in range(3))   # every GPU (one row each)
        if not rows:
            return GpuMemory()
        return GpuMemory(total, used, free, True)
    except (ValueError, IndexError):
        return GpuMemory()


@dataclass
class GpuDevice:
    index: int                                  # nvidia-smi's index (PCI bus order)
    total_mb: int
    used_mb: int
    free_mb: int


def parse_gpu_devices(text: str) -> list[GpuDevice]:
    """nvidia-smi --query-gpu=index,memory.total,memory.used,memory.free rows; [] when unreadable."""
    devices = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            index, total, used, free = (int(float(cell)) for cell in line.split(",")[:4])
        except ValueError:
            return []
        devices.append(GpuDevice(index, total, used, free))
    return devices


async def query_gpu_devices() -> list[GpuDevice]:
    """Every NVIDIA GPU on its own (nvidia-smi); [] without nvidia-smi or GPU."""
    from engine.core.platform.os_support import nvidia_smi
    from engine.core.platform.probes import run_quick
    code, output = await run_quick([nvidia_smi(), "--query-gpu=index,memory.total,memory.used,memory.free",
                                    "--format=csv,noheader,nounits"], timeout=10)
    return parse_gpu_devices(output) if code == 0 else []


def devices_shortfall(devices: list[GpuDevice], run_devices: Iterable[int], per_gpu_mb: float, share: float = 1.0,
                      shared_mb: float = 0.0) -> list[str]:
    """What keeps a run of `per_gpu_mb` on EACH of `run_devices` from fitting ([] = it fits): a GPU that is not there,
    a GPU whose usable free VRAM (free x share) is below the run's share, and `shared_mb` (the chat model's room when
    it is not loaded) that must fit in what the run leaves on all the GPUs together (Ollama spreads a model over
    them). With one GPU this is the check of before: per_gpu_mb + shared_mb <= free x share."""
    usable = {device.index: device.free_mb * share for device in devices}
    wanted = sorted(set(int(index) for index in run_devices))
    problems = []
    for index in wanted:
        if index not in usable:
            problems.append(f"GPU {index} is not there")
        elif per_gpu_mb > usable[index]:
            problems.append(f"GPU {index}: {usable[index]:.0f} MB usable, the run needs {per_gpu_mb:.0f} MB on it")
    if shared_mb > 0 and not problems:
        left = sum(room - (per_gpu_mb if index in wanted else 0.0) for index, room in usable.items())
        if shared_mb > left:
            problems.append(f"{left:.0f} MB left beside the run, the chat model needs {shared_mb:.0f} MB")
    return problems


def query_ram_memory() -> dict[str, int]:
    """Total and available RAM in MB (from /proc/meminfo)."""
    values = {}
    try:
        with open("/proc/meminfo", encoding="ascii") as handle:
            for line in handle:
                key, value = line.split(":")
                values[key] = int(value.split()[0]) // 1024
    except OSError:
        from engine.core.platform.os_support import memory_mb

        found = memory_mb()                     # Windows / macOS: no /proc (psutil or the OS call)
        return {"total_mb": found[0], "available_mb": found[1]} if found else {}
    return {"total_mb": values.get("MemTotal", 0), "available_mb": values.get("MemAvailable", 0)}
