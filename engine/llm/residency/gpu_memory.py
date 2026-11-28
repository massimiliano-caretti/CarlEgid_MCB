"""
System memory queries: the VRAM of the NVIDIA GPUs, summed (nvidia-smi) and the RAM (/proc/meminfo).

Without nvidia-smi (no NVIDIA GPU, another vendor) GpuMemory.available is False and the planner works on the RAM.
The memory planner looks query_gpu_memory up through engine/llm/residency/memory_planner/ (tests replace it there).
"""

from __future__ import annotations

from dataclasses import dataclass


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
