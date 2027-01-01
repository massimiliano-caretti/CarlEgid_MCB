"""
System memory queries: the VRAM of the NVIDIA GPUs, summed (nvidia-smi) and the RAM (/proc/meminfo).

Without nvidia-smi (no NVIDIA GPU, another vendor) GpuMemory.available is False and the planner works on the RAM.
A GPU with unified memory whose driver reports no memory ("[N/A]": DGX Spark's GB10, an ARM64 computer) counts a
share of the RAM instead, once for the pool (STR-2: unified_memory, the rule of Apple's working set; untested on real
hardware). Every row counts: several GPUs are summed (query_gpu_memory) or listed one by one (query_gpu_devices).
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
        rows, unreported = memory_rows(output)
        if unreported:                            # a unified-memory GPU (DGX Spark): its RAM share, else unknown
            shared = unified_memory(unreported[0])
            if shared is None:
                return GpuMemory()
            rows.append([shared.total_mb, shared.used_mb, shared.free_mb])
        total, used, free = (sum(row[i] for row in rows) for i in range(3))   # every GPU (one row each)
        if not rows:
            return GpuMemory()
        return GpuMemory(total, used, free, True)
    except (ValueError, IndexError):
        return GpuMemory()


def memory_rows(text: str) -> tuple[list[list[int]], list[str]]:
    """nvidia-smi memory rows as numbers, and the first cell of each row whose memory is not reported ("[N/A]")."""
    rows, unreported = [], []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            rows.append([int(v) for v in line.split(",")])
        except ValueError:
            unreported.append(line.split(",")[0].strip())
    return rows, unreported


def unified_memory(memory_answer: str, machine: str | None = None) -> GpuMemory | None:
    """The RAM share of a unified-memory NVIDIA GPU whose memory nvidia-smi does not report (an ARM64 computer: DGX
    Spark), once for the whole pool; None when the GPU is not one (its memory stays unknown) or the RAM is
    unreadable."""
    import platform

    from engine.llm.backends.llamacpp.gpu_cards import unified_nvidia, unified_share_mb
    if not unified_nvidia("", platform.machine() if machine is None else machine, memory_answer):
        return None
    ram = query_ram_memory()
    if not ram.get("total_mb"):
        return None
    share = unified_share_mb(ram["total_mb"])
    free = min(share, ram.get("available_mb", 0))
    return GpuMemory(share, share - free, free, True)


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
    if code != 0:
        return []
    devices = parse_gpu_devices(output)
    if devices or not output.strip():
        return devices
    return unified_devices(output)


def unified_devices(text: str, machine: str | None = None) -> list[GpuDevice]:
    """The rows of unified-memory GPUs whose memory is not reported (DGX Spark), each with the RAM share; [] when
    the rows are not such GPUs."""
    found = []
    for line in text.splitlines():
        cells = [cell.strip() for cell in line.split(",")]
        if len(cells) < 2 or not cells[0].isdigit():
            continue
        shared = unified_memory(cells[1], machine)
        if shared is None:
            return []
        found.append(GpuDevice(int(cells[0]), shared.total_mb, shared.used_mb, shared.free_mb))
    return found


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
