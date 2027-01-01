"""
Hardware probe of the TRAINING Python (run by lora_hardware.py as `python -I lora_probe.py`): prints one JSON object.

  backend   cuda | hip (ROCm builds of torch: torch.version.hip) | xpu | mps | cpu, from torch itself
  devices   name, total and free memory (torch.cuda.mem_get_info / torch.xpu.mem_get_info; MPS: the recommended
            maximum and the driver's allocation), compute capability on NVIDIA, bf16 support
  ram       total / available (psutil on every OS; os.sysconf / /proc/meminfo without it)
Only reads: nothing is allocated beyond the backend's own context, nothing is installed. Standard library + torch.
"""

from __future__ import annotations

import json
import os
import platform
import sys

MB = 1024 * 1024


# --------------------------------------------------------------------------- #
# Memory of the computer
# --------------------------------------------------------------------------- #

def ram_mb() -> tuple[int | None, int | None]:
    try:
        import psutil

        memory = psutil.virtual_memory()
        return memory.total // MB, memory.available // MB
    except Exception:                                # psutil missing: the OS's own figures where there are some
        pass
    try:
        values = {}
        with open("/proc/meminfo", encoding="ascii") as handle:
            for line in handle:
                key, value = line.split(":", 1)
                values[key] = int(value.split()[0]) // 1024
        return values.get("MemTotal"), values.get("MemAvailable")
    except (OSError, ValueError):
        pass
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") // MB, None
    except (AttributeError, OSError, ValueError):
        return None, None


# --------------------------------------------------------------------------- #
# Accelerators through torch
# --------------------------------------------------------------------------- #

def _cuda_devices(torch) -> list[dict]:
    devices = []
    hip = bool(getattr(torch.version, "hip", None))
    for index in range(torch.cuda.device_count()):
        props = torch.cuda.get_device_properties(index)
        free, total = torch.cuda.mem_get_info(index)
        devices.append({"name": props.name, "total_mb": total // MB, "free_mb": free // MB,
                        "compute_capability": None if hip else float(f"{props.major}.{props.minor}"),
                        "bf16": bool(torch.cuda.is_bf16_supported())})
    return devices


def _xpu_devices(torch) -> list[dict]:
    devices = []
    for index in range(torch.xpu.device_count()):
        props = torch.xpu.get_device_properties(index)
        total = int(getattr(props, "total_memory", 0))
        free = torch.xpu.mem_get_info(index)[0] if hasattr(torch.xpu, "mem_get_info") else total
        devices.append({"name": props.name, "total_mb": total // MB, "free_mb": int(free) // MB,
                        "compute_capability": None, "bf16": True})
    return devices


def _mps_devices(torch) -> list[dict]:
    total = int(torch.mps.recommended_max_memory()) if hasattr(torch.mps, "recommended_max_memory") else 0
    used = int(torch.mps.driver_allocated_memory()) if hasattr(torch.mps, "driver_allocated_memory") else 0
    return [{"name": f"Apple GPU (MPS, {platform.machine()})", "total_mb": total // MB,
             "free_mb": max(0, total - used) // MB, "compute_capability": None, "bf16": False}]


def probe() -> dict:
    total, available = ram_mb()
    facts = {"backend": "cpu", "devices": [], "ram_mb": total, "ram_available_mb": available,
             "os": f"{platform.system()} {platform.release()} ({platform.machine()})", "python": sys.version.split()[0],
             "torch": None}
    try:
        import torch
    except ImportError:
        return facts
    facts["torch"] = torch.__version__
    try:
        if torch.cuda.is_available():
            facts["backend"] = "hip" if getattr(torch.version, "hip", None) else "cuda"
            facts["devices"] = _cuda_devices(torch)
        elif hasattr(torch, "xpu") and torch.xpu.is_available():
            facts["backend"], facts["devices"] = "xpu", _xpu_devices(torch)
        elif getattr(getattr(torch.backends, "mps", None), "is_available", lambda: False)():
            facts["backend"], facts["devices"] = "mps", _mps_devices(torch)
    except Exception as exc:                          # a broken driver: said, and the CPU is what is left
        facts.update(backend="cpu", devices=[], error=f"{type(exc).__name__}: {exc}")
    return facts


if __name__ == "__main__":
    print(json.dumps(probe()), flush=True)
