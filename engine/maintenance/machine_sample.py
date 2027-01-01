"""
The machine as `carlegid monitor` shows it (engine/maintenance/live_monitor.py): the NVIDIA GPUs (nvidia-smi through
engine/core/platform/sensors.py: name, memory, utilisation, temperature, power), every other GPU card with its memory
(STR-2: AMD, Intel and Apple, engine/llm/backends/llamacpp/gpu_cards.py; "vendor" and "unified" say which, the rest
unknown), and the CPU and RAM of this computer and of CarlEgid's processes (the engine and every process it started:
llama-server, kernels, connectors...), with psutil. Only reads. An NVIDIA GPU with unified memory whose memory
nvidia-smi does not report (DGX Spark) shows its share of the RAM ("unified": true).

Every monitor that watches polls it, so the readings are shared and cached: the GPUs at most once every GPU_EVERY_S
(one nvidia-smi run, about 25 ms, in a worker thread), the CPU, RAM and process figures at most once every
SYSTEM_EVERY_S (a worker thread, well under a millisecond), the list of CarlEgid's processes at most once every
PROCESS_LIST_EVERY_S (listing the children scans every process of the computer: a few ms). A CPU share is the change
of the CPU times between two readings: the first reading has none and says None (shown as unknown), never a made-up
0; a process started since the last reading counts its average since it started.
"""

from __future__ import annotations

import asyncio
import os
import time
from typing import Any, Callable

GPU_EVERY_S = 2.0
SYSTEM_EVERY_S = 1.0
PROCESS_LIST_EVERY_S = 10.0
TOP_PROCESSES = 4
MB = 1024 * 1024


def _round(value: float | None, digits: int = 1) -> float | None:
    return round(value, digits) if value is not None else None


class MachineSampler:
    """The shared, cached readings (one per engine application: GET /api/system/monitor keeps it on app.state)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, other_cards: Callable[[], list] | None = None):
        self._clock = clock
        self._other_cards = other_cards                           # None: this computer's (gpu_cards.other_cards)
        self._accelerators: list | None = None                    # read once: the cards do not change
        self._gpus: tuple[float, list[dict] | None] | None = None
        self._system: tuple[float, dict[str, Any]] | None = None
        self._gpu_lock: asyncio.Lock | None = None
        self._system_lock: asyncio.Lock | None = None
        self._cpu_last: tuple[float, float] | None = None         # the computer's (busy, total) CPU seconds
        self._spent: dict[int, tuple[float, float]] = {}          # pid -> (CPU seconds, wall time) at the last reading
        self._processes: list[Any] = []
        self._listed_at = float("-inf")
        self._started: float | None = None                        # the engine process's start (wall time)

    # ---------------------------------------------------------------- GPUs
    async def gpus(self) -> list[dict] | None:
        """One row per GPU card (NVIDIA's first), None when no card is read (no nvidia-smi, no other card)."""
        if self._gpu_lock is None:
            self._gpu_lock = asyncio.Lock()
        async with self._gpu_lock:                                # pollers together: one nvidia-smi run
            cached = self._gpus
            if cached is not None and self._clock() - cached[0] < GPU_EVERY_S:
                return cached[1]
            from engine.core.platform.sensors import nvidia_readings

            readings = await nvidia_readings()
            rows = None if readings is None else [_unified_row(_gpu_row(item)) for item in readings]
            try:
                others = [_card_row(card) for card in await asyncio.to_thread(self._read_other_cards)]
            except Exception:                                     # never a reason for the monitor to fail
                others = []
            rows = rows + others if rows is not None else (others or None)
            self._gpus = (self._clock(), rows)
            return rows

    def _read_other_cards(self) -> list:
        if self._other_cards is not None:
            return self._other_cards()
        from engine.llm.backends.llamacpp.accelerators import detect_accelerators
        from engine.llm.backends.llamacpp.gpu_cards import other_cards
        from engine.llm.backends.llamacpp.host_probe import HostProbe

        probe = HostProbe()
        if self._accelerators is None:
            self._accelerators = detect_accelerators(probe)
        return other_cards(self._accelerators, probe)

    # ---------------------------------------------------------------- CPU, RAM, processes
    async def system(self) -> dict[str, Any]:
        if self._system_lock is None:
            self._system_lock = asyncio.Lock()
        async with self._system_lock:
            cached = self._system
            if cached is not None and self._clock() - cached[0] < SYSTEM_EVERY_S:
                return cached[1]
            reading = await asyncio.to_thread(self.read_system)
            self._system = (self._clock(), reading)
            return reading

    def read_system(self) -> dict[str, Any]:
        """{machine, processes, uptime_s}: each part None when it cannot be read (no psutil, no permission)."""
        try:
            import psutil
        except ImportError:                                       # not in this environment: all unknown
            return {"machine": None, "processes": None, "uptime_s": None}
        return {"machine": self._machine(psutil), "processes": self._own_processes(psutil),
                "uptime_s": self._uptime(psutil)}

    def _machine(self, psutil: Any) -> dict[str, Any] | None:
        try:
            times, memory = psutil.cpu_times(), psutil.virtual_memory()
        except (OSError, RuntimeError):
            return None
        idle = float(getattr(times, "idle", 0.0)) + float(getattr(times, "iowait", 0.0))
        total = float(sum(times))
        busy = total - idle
        share = None
        if self._cpu_last is not None and total > self._cpu_last[1]:
            share = 100.0 * (busy - self._cpu_last[0]) / (total - self._cpu_last[1])
        self._cpu_last = (busy, total)
        try:
            load = os.getloadavg()[0]
        except (AttributeError, OSError):                         # Windows: no load average
            load = None
        return {"cpu_pct": _round(max(0.0, min(100.0, share)) if share is not None else None),
                "cpus": os.cpu_count(), "load_1m": _round(load, 2),
                "ram_total_mb": int(memory.total // MB), "ram_used_mb": int((memory.total - memory.available) // MB)}

    def _own_processes(self, psutil: Any) -> dict[str, Any] | None:
        now_mono = self._clock()
        try:
            if now_mono - self._listed_at >= PROCESS_LIST_EVERY_S or not self._processes:
                engine = psutil.Process()
                self._processes = [engine, *engine.children(recursive=True)]
                self._listed_at = now_mono
        except (psutil.Error, OSError):
            return None
        first = not self._spent
        now = time.time()
        rows, alive, seen = [], [], {}
        for process in self._processes:
            try:
                with process.oneshot():
                    cpu = process.cpu_times()
                    spent = float(cpu.user) + float(cpu.system)
                    rss = int(process.memory_info().rss)
                    name, started = process.name(), float(process.create_time())
            except (psutil.Error, OSError):
                continue                                          # ended, or not ours to read: left out
            alive.append(process)
            previous = self._spent.get(process.pid)
            if previous is not None and now > previous[1]:
                share = 100.0 * (spent - previous[0]) / (now - previous[1])
            elif not first and now > started:
                share = 100.0 * spent / (now - started)           # new since the last reading: its average
            else:
                share = None
            seen[process.pid] = (spent, now)
            rows.append({"pid": process.pid, "name": name, "rss_mb": rss // MB,
                         "cpu_pct": _round(max(0.0, share)) if share is not None else None})
        self._processes, self._spent = alive, seen
        if not rows:
            return None
        shares = [row["cpu_pct"] for row in rows]
        top = sorted(rows, key=lambda row: row["rss_mb"], reverse=True)[:TOP_PROCESSES]
        return {"count": len(rows), "rss_mb": sum(row["rss_mb"] for row in rows),
                "cpu_pct": None if any(share is None for share in shares) else _round(sum(shares)), "top": top}

    def _uptime(self, psutil: Any) -> float | None:
        if self._started is None:
            try:
                self._started = float(psutil.Process().create_time())
            except (psutil.Error, OSError):
                return None
        return _round(max(0.0, time.time() - self._started), 0)


def _gpu_row(item: dict) -> dict:
    """sensors.nvidia_readings' row with explicit units (a value the driver does not give stays None)."""
    def whole(value: Any) -> int | None:
        return int(value) if isinstance(value, (int, float)) else None

    index = item.get("index")
    return {"index": "" if index is None else str(index), "name": str(item.get("name") or ""),
            "memory_used_mb": whole(item.get("memory_used")), "memory_total_mb": whole(item.get("memory_total")),
            "utilization_pct": whole(item.get("load")), "temperature_c": whole(item.get("temp")),
            "power_w": _round(item.get("power")) if isinstance(item.get("power"), (int, float)) else None,
            "power_limit_w": _round(item.get("power_limit")) if isinstance(item.get("power_limit"), (int, float))
            else None, "clock_sm_mhz": whole(item.get("clock_sm")), "clock_mem_mhz": whole(item.get("clock_mem")),
            "clock_sm_max_mhz": whole(item.get("clock_sm_max"))}


def _unified_row(row: dict) -> dict:
    """An NVIDIA row whose memory nvidia-smi does not report on a unified-memory GPU (DGX Spark): its RAM share."""
    if row["memory_total_mb"] is not None:
        return row
    import platform

    from engine.llm.residency.gpu_memory import query_ram_memory
    from engine.llm.backends.llamacpp.gpu_cards import unified_nvidia, unified_share_mb
    ram = query_ram_memory()
    if not unified_nvidia(row["name"], platform.machine(), "[N/A]") or not ram.get("total_mb"):
        return row
    share = unified_share_mb(ram["total_mb"])
    return {**row, "memory_total_mb": share, "memory_used_mb": share - min(share, ram.get("available_mb", 0)),
            "unified": True}


def _card_row(card: Any) -> dict:
    """A card nvidia-smi does not list (gpu_cards.Card): its name and memory; the rest unknown."""
    return {"index": f"{card.vendor}{card.index}", "name": card.name, "vendor": card.vendor, "unified": card.unified,
            "memory_used_mb": card.used_mb if card.known else None,
            "memory_total_mb": card.total_mb if card.known else None, "utilization_pct": None, "temperature_c": None,
            "power_w": None, "power_limit_w": None, "clock_sm_mhz": None, "clock_mem_mhz": None,
            "clock_sm_max_mhz": None}


def shared_sampler(state: Any) -> MachineSampler:
    """The application's one sampler (app.state.machine_sampler): every poller shares its readings."""
    sampler = getattr(state, "machine_sampler", None)
    if sampler is None:
        sampler = state.machine_sampler = MachineSampler()
    return sampler


__all__ = ["MachineSampler", "shared_sampler"]
