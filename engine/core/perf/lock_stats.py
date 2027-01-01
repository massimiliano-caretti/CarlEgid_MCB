"""
Timed locks (P2-4, TODO item 83: "instrument first"): how long callers WAIT for a shared lock and how long they
HOLD it, per caller, so a change of the database's locking is decided on measures, not guesses.

  TimedLock(name)   a reentrant lock (threading.RLock) that measures, at the outermost acquire / release of a
                    thread, the wait and the hold; the caller is the first frame outside this module and the
                    lock's owner module (e.g. "engine/memory/store.py:search")
  LOCKS.summary()   {lock: {calls, wait_ms_total, wait_ms_max, hold_ms_total, hold_ms_max, slow, callers: top
                    10 by hold}} for GET /api/diagnostics/performance
An acquisition under DETAIL_MS (wait + hold) only adds to the lock's "fast" counters: no caller is looked up (most
of them; measured ~1 microsecond over a plain RLock). A hold or a wait above SLOW_MS is logged with the caller
(rate-limited: at most one line per caller per LOG_EVERY_S).
"""

from __future__ import annotations

import logging
import sys
import threading
import time
from collections import defaultdict

logger = logging.getLogger(__name__)

SLOW_MS = 50.0
DETAIL_MS = 1.0                   # from here the caller is looked up and counted on its own
LOG_EVERY_S = 60.0
TOP_CALLERS = 10


class _Stats:
    __slots__ = ("calls", "wait", "wait_max", "hold", "hold_max", "slow")

    def __init__(self) -> None:
        self.calls, self.wait, self.wait_max, self.hold, self.hold_max, self.slow = 0, 0.0, 0.0, 0.0, 0.0, 0


class LockRegistry:
    def __init__(self) -> None:
        self._guard = threading.Lock()
        self.stats: dict[str, dict[str, _Stats]] = defaultdict(lambda: defaultdict(_Stats))
        self._logged: dict[tuple[str, str], float] = {}

    def record(self, lock: str, caller: str, wait_s: float, hold_s: float) -> None:
        wait_ms, hold_ms = wait_s * 1000, hold_s * 1000
        slow = wait_ms >= SLOW_MS or hold_ms >= SLOW_MS
        with self._guard:
            item = self.stats[lock][caller]
            item.calls += 1
            item.wait += wait_ms
            item.hold += hold_ms
            item.wait_max = max(item.wait_max, wait_ms)
            item.hold_max = max(item.hold_max, hold_ms)
            item.slow += slow
            now = time.monotonic()
            due = slow and now - self._logged.get((lock, caller), -LOG_EVERY_S) >= LOG_EVERY_S
            if due:
                self._logged[(lock, caller)] = now
        if due:
            logger.warning("Lock %s: %s waited %.0f ms and held it %.0f ms", lock, caller, wait_ms, hold_ms)

    def summary(self) -> dict:
        with self._guard:
            out = {}
            for lock, callers in self.stats.items():
                items = sorted(((name, item) for name, item in callers.items() if item.calls), key=lambda pair: -pair[1].hold)
                out[lock] = {
                    "calls": sum(item.calls for _, item in items),
                    "wait_ms_total": round(sum(item.wait for _, item in items), 1),
                    "wait_ms_max": round(max((item.wait_max for _, item in items), default=0.0), 1),
                    "hold_ms_total": round(sum(item.hold for _, item in items), 1),
                    "hold_ms_max": round(max((item.hold_max for _, item in items), default=0.0), 1),
                    "slow": sum(item.slow for _, item in items),
                    "callers": [{"caller": caller, "calls": item.calls, "wait_ms_max": round(item.wait_max, 1),
                                 "hold_ms_total": round(item.hold, 1), "hold_ms_max": round(item.hold_max, 1)}
                                for caller, item in items[:TOP_CALLERS]],
                }
            return out

    def forget(self) -> None:
        """Every counter back to zero (the objects stay: the locks keep a reference to their "fast" counters)."""
        with self._guard:
            for callers in self.stats.values():
                for item in callers.values():
                    item.__init__()
            self._logged.clear()


LOCKS = LockRegistry()


def _caller(skip: tuple[str, ...]) -> str:
    frame = sys._getframe(2)
    while frame is not None and frame.f_code.co_filename.endswith(skip):
        frame = frame.f_back
    if frame is None:
        return "?"
    path = frame.f_code.co_filename.replace("\\", "/")
    at = path.rfind("/engine/")
    return f"{path[at + 1:] if at >= 0 else path.rsplit('/', 1)[-1]}:{frame.f_code.co_name}"


class TimedLock:
    """A threading.RLock that measures waits and holds (module docstring); `with lock:` as before."""

    def __init__(self, name: str, owner_file: str = ""):
        self.name = name
        self._lock = threading.RLock()
        self._local = threading.local()
        self._skip = (__file__, "contextlib.py", owner_file) if owner_file else (__file__, "contextlib.py")
        self.fast = LOCKS.stats[name]["(under 1 ms)"]     # kept by forget(), which zeroes it in place

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        local = self._local
        depth = getattr(local, "depth", 0)
        if depth:
            got = self._lock.acquire(blocking, timeout)
            if got:
                local.depth = depth + 1
            return got
        started = time.perf_counter()
        got = self._lock.acquire(blocking, timeout)
        if got:
            local.depth, local.acquired, local.wait = 1, time.perf_counter(), 0.0
            local.wait = local.acquired - started
        return got

    def release(self) -> None:
        local = self._local
        local.depth -= 1
        if local.depth:
            self._lock.release()
            return
        hold, wait = time.perf_counter() - local.acquired, local.wait
        self._lock.release()
        if (hold + wait) * 1000 < DETAIL_MS:
            fast = self.fast                     # diagnostics: an increment lost to a race costs nothing
            fast.calls += 1
            fast.wait += wait * 1000
            fast.hold += hold * 1000
            return
        LOCKS.record(self.name, _caller(self._skip), wait, hold)

    __enter__ = acquire

    def __exit__(self, *exc) -> None:
        self.release()


__all__ = ["LOCKS", "SLOW_MS", "TimedLock"]
