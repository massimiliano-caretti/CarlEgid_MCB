"""
The machine facts of the calibration (P3-17): core counts, the machine fingerprint, how busy the CPU is with OTHER work.

Hardware-agnostic: psutil when installed (every OS), else os.cpu_count / os.getloadavg; a fact that cannot be read
makes the CPU count as busy, so nothing is explored on a machine the probe does not understand.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import platform
import time
from dataclasses import dataclass

from engine.llm.speeds.store import machine_key

IDLE_SHARE = 0.15            # other processes may use at most this share of all cores for the CPU to count as idle
START_WINDOW_S = 0.3         # how long the CPU is watched before a start (the model load takes seconds anyway)


def core_counts() -> tuple[int, int]:
    """(physical, logical) cores; physical = logical // 2 when it cannot be read (SMT assumed, the safer side)."""
    logical = os.cpu_count() or 1
    try:
        import psutil
        physical = psutil.cpu_count(logical=False) or 0
        logical = psutil.cpu_count(logical=True) or logical
    except Exception:
        physical = 0
    return (physical or max(1, logical // 2)), logical


def _cpu_model() -> str:
    try:
        with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if line.lower().startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or platform.machine() or "?"


def fingerprint(gpu_total_mb: int, binary: str) -> str:
    """The machine + llama.cpp build the measurements hold for: another CPU, GPU, RAM or build calibrates again."""
    try:
        stat = os.stat(binary)
        build = f"{stat.st_size}:{int(stat.st_mtime)}"
    except OSError:
        build = "?"
    physical, logical = core_counts()
    detail = hashlib.sha256(f"{_cpu_model()}|{physical}/{logical}|{build}".encode()).hexdigest()[:10]
    return f"{machine_key(gpu_total_mb)}-{detail}"


# --------------------------------------------------------------------------- #
# How busy the CPU is with other work
# --------------------------------------------------------------------------- #

def _busy_seconds() -> float | None:
    """CPU seconds spent on work since boot, all cores (idle and iowait excluded)."""
    try:
        import psutil
        times = psutil.cpu_times()
    except Exception:
        return None
    # idle and iowait are not work; guest / guest_nice are already inside user / nice (Linux)
    skipped = sum(getattr(times, name, 0.0) for name in ("idle", "iowait", "guest", "guest_nice"))
    return sum(times) - skipped


def _process_seconds(pid: int | None) -> float:
    if not pid:
        return 0.0
    try:
        import psutil
        times = psutil.Process(pid).cpu_times()
        return float(times.user + times.system + getattr(times, "children_user", 0.0)
                     + getattr(times, "children_system", 0.0))
    except Exception:
        return 0.0


def _load_share() -> float | None:
    try:
        return os.getloadavg()[0] / max(1, os.cpu_count() or 1)
    except (OSError, AttributeError):
        return None


async def other_cpu_share(window_s: float = START_WINDOW_S) -> float | None:
    """Share of all cores busy right now (no llama-server runs before a start); None = unknown (counts as busy)."""
    before = _busy_seconds()
    if before is None:
        return _load_share()
    started = time.monotonic()
    await asyncio.sleep(window_s)
    after, wall = _busy_seconds(), time.monotonic() - started
    if after is None or wall <= 0:
        return None
    return max(0.0, (after - before) / (wall * (os.cpu_count() or 1)))


@dataclass
class CpuWindow:
    """The CPU used by everything EXCEPT the server during one request: a busy machine spoils the sample."""
    pid: int | None
    started: float
    busy: float
    server: float

    @classmethod
    def open(cls, pid: int | None) -> "CpuWindow | None":
        busy = _busy_seconds()
        if busy is None:
            return None
        return cls(pid, time.monotonic(), busy, _process_seconds(pid))

    def other_share(self) -> float | None:
        busy, wall = _busy_seconds(), time.monotonic() - self.started
        if busy is None or wall <= 0:
            return None
        other = (busy - self.busy) - (_process_seconds(self.pid) - self.server)
        return max(0.0, other / (wall * (os.cpu_count() or 1)))


def is_idle(share: float | None) -> bool:
    return share is not None and share <= IDLE_SHARE
