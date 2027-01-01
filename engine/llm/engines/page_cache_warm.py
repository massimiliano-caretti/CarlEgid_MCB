"""
The GGUFs whose loads the page cache would speed up, kept warm while CarlEgid is idle (RT-5, engines.page_cache_warm,
OFF by default). It acts only on a cause the load profiles show (load_profile.py, load_causes.py): a file is warmed
only when one of its recent loads was "cold_cache" (most of it not cached, read from the disk), never on a guess.

  candidates()   the files of the loads of the last WINDOW_DAYS that showed cold_cache, the most loaded first (then the
                 newest); a file is counted once whatever model names it
  plan()         whole files, in that order, while their sizes fit engines.page_cache_budget_mb (a file that does not
                 fit is skipped, a smaller one after it may still fit)
  warm_file()    reads the file's chunks (CHUNK) that are not cached yet (cachestat says which; without it every chunk is
                 read), at the idle I/O priority, asking before EVERY chunk whether to stop: a chat turn, a model request
                 or a llama-server start (at once: one chunk is a few ms), MemAvailable below
                 engines.page_cache_reserve_mb, or memory pressure (PSI some avg10 above PRESSURE_AVG10 %)
  PageCacheWarmer.tick()  every TICK_S: nothing unless the switch is on, CarlEgid has been idle (no turn, request,
                 generation or start) for engines.page_cache_idle_s and the memory is not under pressure; then one pass

Reading never writes, moves or deletes a model file (the models folder is shared and read only). The kernel may still
evict the pages later: the next idle pass reads back only what is missing. The loop starts with the engine only when
the switch is on at start (engine/app/main.py); with it off nothing here is imported.
"""

from __future__ import annotations

import asyncio
import ctypes
import logging
import os
import platform
import time
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any, Callable

from engine.llm.engines import load_probe
if TYPE_CHECKING:
    from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

CHUNK = 8 << 20
WINDOW_DAYS = 30
PRESSURE_AVG10 = 5.0                     # PSI "some" avg10, %: above it the machine is short of memory
TICK_S = 60.0
MB = 1 << 20
IOPRIO_SET = {"x86_64": 251, "aarch64": 30, "arm64": 30}
IOPRIO_IDLE = 3 << 13                    # IOPRIO_CLASS_IDLE << IOPRIO_CLASS_SHIFT


@dataclass
class Candidate:
    path: str
    size: int
    loads: int
    last_at: float
    models: list[str] = field(default_factory=list)


@dataclass
class WarmRun:
    started_at: float = 0.0
    seconds: float = 0.0
    files: list[dict[str, Any]] = field(default_factory=list)     # path, size_mb, read_mb, skipped_mb, stopped
    stopped: str = ""                                              # why it stopped before the end ("" = done)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def candidates(profiles: list[dict[str, Any]], now: float, days: float = WINDOW_DAYS) -> list[Candidate]:
    """The files worth warming (see the module docstring)."""
    since = now - days * 86400
    found: dict[str, Candidate] = {}
    cold: set[str] = set()
    for profile in profiles:
        if float(profile.get("at") or 0.0) < since:
            continue
        shown = any(cause.get("cause") == "cold_cache" for cause in profile.get("causes") or [])
        for path in profile.get("weights") or []:
            try:
                size = os.path.getsize(path)
            except OSError:
                continue
            row = found.setdefault(path, Candidate(path, size, 0, 0.0))
            row.loads += 1
            row.last_at = max(row.last_at, float(profile.get("at") or 0.0))
            if profile.get("model") and profile["model"] not in row.models:
                row.models.append(str(profile["model"]))
            if shown:
                cold.add(path)
    rows = [row for path, row in found.items() if path in cold]
    return sorted(rows, key=lambda row: (-row.loads, -row.last_at))


def plan(rows: list[Candidate], budget_mb: float) -> list[Candidate]:
    chosen, left = [], max(0.0, float(budget_mb)) * MB
    for row in rows:
        if row.size <= left:
            chosen.append(row)
            left -= row.size
    return chosen


def _idle_io() -> None:
    """This thread's disk reads at the idle I/O priority (any other reader goes first); best effort."""
    number = IOPRIO_SET.get(platform.machine())
    if number is None:
        return
    try:
        ctypes.CDLL(None, use_errno=True).syscall(number, 1, 0, IOPRIO_IDLE)   # IOPRIO_WHO_PROCESS, this thread
    except Exception:
        pass


def warm_file(path: str, should_stop: Callable[[], str], chunk: int = CHUNK) -> dict[str, Any]:
    """Reads the file's chunks not cached yet; {"read_mb", "skipped_mb", "stopped"} (see the module docstring)."""
    read = skipped = 0
    stopped = ""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError as exc:
        return {"read_mb": 0.0, "skipped_mb": 0.0, "stopped": f"not readable: {exc.strerror}"}
    try:
        size = os.fstat(fd).st_size
        page = os.sysconf("SC_PAGE_SIZE")
        buffer = memoryview(bytearray(chunk))
        os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_SEQUENTIAL)
        for offset in range(0, size, chunk):
            stopped = should_stop()
            if stopped:
                break
            length = min(chunk, size - offset)
            state = load_probe._cachestat(fd, offset, length)
            if state is not None and state[0] >= (length + page - 1) // page:
                skipped += length
                continue
            read += os.preadv(fd, [buffer[:length]], offset)
        os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_NORMAL)
    except OSError as exc:
        stopped = f"read error: {exc.strerror}"
    finally:
        os.close(fd)
    return {"read_mb": round(read / MB, 1), "skipped_mb": round(skipped / MB, 1), "stopped": stopped}


class PageCacheWarmer:
    """The idle loop's one pass at a time (see the module docstring); `services`: settings, residency, ollama,
    llamacpp, the data folder."""

    def __init__(self, services: ModelAccess, *, probe: Any = load_probe, clock: Callable[[], float] = time.monotonic,
                 wall: Callable[[], float] = time.time, profiles: Callable[[], list[dict]] | None = None):
        self._services, self._probe, self._clock, self._wall = services, probe, clock, wall
        self._profiles = profiles
        self._free_since: float | None = None
        self.last: WarmRun | None = None
        self.last_tick = ""
        self.running = False
        self._executor: Any = None             # its own thread: the idle I/O priority never reaches another task

    def _settings(self) -> Any:
        return getattr(self._services.settings, "engines", None)

    def on(self) -> bool:
        return bool(getattr(self._settings(), "page_cache_warm", False))

    def busy(self) -> str:
        """Why CarlEgid is not idle now ("" = idle): read from the warming thread before every chunk."""
        from engine.llm.speeds import inference_metrics

        if inference_metrics.metrics().running:
            return "a model request runs"
        residency = getattr(self._services, "residency", None)
        if residency is not None and (residency.turn_active or not residency.is_idle()):
            return "a chat turn runs or ran recently"
        gpu = getattr(getattr(self._services, "ollama", None), "gpu", None)
        if gpu is not None and (gpu.requests_in_progress or gpu.generation_busy):
            return "a model request or a generation runs"
        backend = getattr(self._services, "llamacpp", None)
        if backend is not None and (getattr(backend, "_active", 0) or getattr(backend, "_starting", False)):
            return "llama-server starts or answers"
        return ""

    def pressure(self) -> str:
        """Why the memory cannot take more cached pages now ("" = it can)."""
        memory = self._probe.memory()
        reserve = float(getattr(self._settings(), "page_cache_reserve_mb", 8192) or 0)
        available, avg10 = memory.get("available_mb"), memory.get("pressure_avg10")
        if available is None:
            return "the free memory cannot be read"
        if available < reserve:
            return f"{available:.0f} MB free, under the {reserve:.0f} MB reserve"
        if avg10 is not None and avg10 > PRESSURE_AVG10:
            return f"memory pressure ({avg10:.1f}% stalled)"
        return ""

    def _stop_reason(self) -> str:
        return self.busy() or self.pressure() or ("switched off" if not self.on() else "")

    def chosen(self) -> list[Candidate]:
        budget = float(getattr(self._settings(), "page_cache_budget_mb", 0) or 0)
        if self._profiles is not None:
            profiles = self._profiles()
        else:
            from engine.llm.engines.load_profile import recent

            profiles = recent(getattr(getattr(self._services.settings, "paths", None), "data_dir", None))
        return plan(candidates(profiles, self._wall()), budget)

    async def tick(self) -> str:
        """One look: what it did (logged at debug, read by the tests)."""
        self.last_tick = await self._tick()
        return self.last_tick

    async def _tick(self) -> str:
        if not self.on():
            self._free_since = None
            return "off"
        reason = self.busy()
        if reason:
            self._free_since = None
            return f"busy: {reason}"
        now = self._clock()
        self._free_since = now if self._free_since is None else self._free_since
        idle_s = float(getattr(self._settings(), "page_cache_idle_s", 300) or 0)
        if now - self._free_since < idle_s:
            return f"waiting: idle {now - self._free_since:.0f} of {idle_s:.0f} s"
        reason = self.pressure()
        if reason:
            return f"not now: {reason}"
        rows = self.chosen()
        if not rows:
            return "nothing to warm"
        if self._executor is None:
            from concurrent.futures import ThreadPoolExecutor

            self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="page-cache-warm")
        self.running = True
        try:
            self.last = await asyncio.get_running_loop().run_in_executor(self._executor, self._warm, rows)
        finally:
            self.running = False
        return f"warmed {len(self.last.files)} file(s)" + (f", stopped: {self.last.stopped}" if self.last.stopped
                                                           else "")

    def _warm(self, rows: list[Candidate]) -> WarmRun:
        _idle_io()
        run, began = WarmRun(started_at=round(self._wall(), 3)), time.perf_counter()
        for row in rows:
            done = warm_file(row.path, self._stop_reason)
            run.files.append({"path": row.path, "size_mb": round(row.size / MB, 1), "loads": row.loads, **done})
            if done["stopped"]:
                run.stopped = done["stopped"]
                break
        run.seconds = round(time.perf_counter() - began, 3)
        logger.info("Page cache warm: %s", run.to_dict())
        return run

    def state(self) -> dict[str, Any]:
        engines = self._settings()
        return {"enabled": self.on(), "budget_mb": getattr(engines, "page_cache_budget_mb", None),
                "reserve_mb": getattr(engines, "page_cache_reserve_mb", None), "running": self.running,
                "last_tick": self.last_tick, "last": self.last.to_dict() if self.last else None}


_WARMER: list[PageCacheWarmer] = []


def warmer() -> PageCacheWarmer | None:
    return _WARMER[0] if _WARMER else None


def start(services: ModelAccess) -> PageCacheWarmer:
    """The engine's warmer and its loop (a tracked background task, cancelled at shutdown)."""
    from engine.core.background_tasks import background

    found = PageCacheWarmer(services)
    _WARMER[:] = [found]

    async def loop() -> None:
        while True:
            await asyncio.sleep(TICK_S)
            try:
                logger.debug("Page cache warm: %s", await found.tick())
            except Exception as exc:
                logger.warning("Page cache warm failed: %s", exc)

    background.spawn(loop(), name="page-cache-warm")
    return found


__all__ = ["CHUNK", "Candidate", "PageCacheWarmer", "WarmRun", "candidates", "plan", "start", "warm_file", "warmer"]
