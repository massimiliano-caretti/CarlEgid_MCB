"""
Event-loop stall monitor. A heartbeat task on the loop stamps the time every INTERVAL_S; a daemon watchdog thread
checks the stamp and, when it is older than the threshold, records the stall and logs the loop thread's stack ONCE
per stall (sys._current_frames: the frame that is blocking the loop, e.g. a synchronous query or a long regex).
When the loop thread's own frame is "blind" (P1-9 22d: 43% of the logged stalls stood in the selector or in
base_events, i.e. the loop waited for the GIL another thread held), the innermost frames of the other BUSY threads are
recorded too (threads idle in a wait, a queue, a socket or a sleep are left out). Under uvloop the waiting loop has no
Python frame of its own: the stack ends in asyncio's runners.py (267 of 1064 logged stalls, 82 of 307 s, none of them
told who held the GIL). Full garbage collections (they hold the GIL for the whole pass, on any thread) are timed too.
Measuring only; started by the engine's lifespan when performance.loop_lag_ms > 0.
"""

from __future__ import annotations

import asyncio
import gc
import logging
import sys
import threading
import time
import traceback
from collections import deque

logger = logging.getLogger(__name__)

INTERVAL_S = 0.02                 # heartbeat period
KEEP = 20                         # last stalls kept for the diagnostics endpoint
STACK_LINES = 12                  # innermost stack lines kept per stall
OTHER_THREADS = 4                 # busy threads shown when the loop's frame is blind
OTHER_LINES = 3
BLIND_FILES = ("selectors.py", "base_events.py", "asyncio/runners.py")  # the loop waits, it runs no Python code
IDLE_FILES = ("threading.py", "queue.py", "selectors.py", "socket.py", "ssl.py", "concurrent/futures/thread.py")
IDLE_FUNCTIONS = {"wait", "sleep", "_worker", "accept", "recv", "recv_into", "select", "poll"}


def origin(frame) -> str:
    """The innermost frame of CarlEgid's own code (engine/) under `frame`: "path:line in function", "" if none."""
    while frame is not None:
        name = frame.f_code.co_filename.replace("\\", "/")
        if "/engine/" in name and "/site-packages/" not in name and not name.endswith("/perf/loop_lag.py"):
            return f"{name[name.rindex('/engine/') + 1:]}:{frame.f_lineno} in {frame.f_code.co_name}"
        frame = frame.f_back
    return ""


def blind(frame) -> bool:
    """The loop thread is not running code of its own (it waits in the selector or the loop's own machinery)."""
    return frame is None or frame.f_code.co_filename.replace("\\", "/").endswith(BLIND_FILES)


def busy_threads(frames: dict, skip: set, names: dict | None = None) -> str:
    """The innermost frames of the threads doing work (not idle), at most OTHER_THREADS of them."""
    out = []
    for ident, frame in frames.items():
        if ident in skip or frame is None:
            continue
        path = frame.f_code.co_filename.replace("\\", "/")
        if path.endswith(IDLE_FILES) or frame.f_code.co_name in IDLE_FUNCTIONS:
            continue
        stack = "".join(traceback.format_stack(frame)[-OTHER_LINES:])
        out.append(f"--- thread {(names or {}).get(ident, ident)}:\n{stack}")
        if len(out) >= OTHER_THREADS:
            break
    return "".join(out)


def freeze_heap() -> None:
    """
    The start-up's long-lived objects (modules, classes, schemas) leave the collector's generations: a full collection,
    which holds the GIL for the whole pass, then walks only what came later. Once, when the start-up is over.
    """
    gc.collect()
    gc.freeze()


class LoopLagMonitor:
    """start() on the running loop, stop() before it closes; stats() for the diagnostics endpoint."""

    def __init__(self, threshold_ms: float, keep: int = KEEP):
        self.threshold_s = max(0.0, float(threshold_ms)) / 1000.0
        self._beat = time.monotonic()
        self._task: asyncio.Task | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._loop_thread_id: int | None = None
        self._stalls: deque[dict] = deque(maxlen=max(1, keep))   # a bench keeps them all
        self._count = 0
        self._max_ms = 0.0
        self._gc_started = 0.0
        self._gc_last = (0.0, 0.0)                # (start, end) of the last full collection
        self._gc_count = 0
        self._gc_max_ms = 0.0

    # ----------------------------------------------------------------------- #
    # Life cycle
    # ----------------------------------------------------------------------- #

    def start(self) -> None:
        if self.threshold_s <= 0 or self._task is not None:
            return
        self._loop_thread_id = threading.get_ident()
        self._beat = time.monotonic()
        gc.callbacks.append(self._on_gc)
        self._task = asyncio.get_running_loop().create_task(self._heartbeat(), name="loop-lag-heartbeat")
        self._thread = threading.Thread(target=self._watch, name="loop-lag-watchdog", daemon=True)
        self._thread.start()

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            gc.callbacks.remove(self._on_gc)
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    # ----------------------------------------------------------------------- #
    # Heartbeat (on the loop) and watchdog (its own thread)
    # ----------------------------------------------------------------------- #

    async def _heartbeat(self) -> None:
        while True:
            self._beat = time.monotonic()
            await asyncio.sleep(INTERVAL_S)

    def _on_gc(self, phase: str, info: dict) -> None:
        if info["generation"] != 2:
            return
        now = time.monotonic()
        if phase == "start":
            self._gc_started = now
            return
        self._gc_last = (self._gc_started, now)
        self._gc_count += 1
        self._gc_max_ms = max(self._gc_max_ms, (now - self._gc_started) * 1000)

    def _gc_during(self, beat: float) -> float:
        """The ms of the full collection that ended after this beat (0.0: none did): the stall's likely cause."""
        started, ended = self._gc_last
        return round((ended - started) * 1000, 1) if ended > beat else 0.0

    def _watch(self) -> None:
        reported_beat = None
        while not self._stop.wait(self.threshold_s / 2):
            beat = self._beat
            late = time.monotonic() - beat - INTERVAL_S
            if late < self.threshold_s:
                if reported_beat is not None and beat != reported_beat:
                    self._close_stall(reported_beat)
                    reported_beat = None
                continue
            if reported_beat != beat:             # a new stall: record the blocking stack once
                reported_beat = beat
                self._open_stall(late)

    def _open_stall(self, late_s: float) -> None:
        # the snapshot holds this thread's own frame, whose locals hold the snapshot: a cycle that kept every thread's
        # frame of the moment (and their locals: an unread cursor blocked its connection's COMMIT) until the next
        # garbage collection. Cleared on the way out, the frames are freed as soon as their calls return.
        frames = sys._current_frames()
        try:
            self._record_stall(late_s, frames)
        finally:
            frames.clear()

    def _record_stall(self, late_s: float, frames: dict) -> None:
        frame = frames.get(self._loop_thread_id or 0)
        stack = "".join(traceback.format_stack(frame)[-STACK_LINES:] if frame is not None else [])
        found = origin(frame)
        if found and found not in stack:          # an import / a library deep below: CarlEgid's own line that led there
            stack += f"  origin: {found}\n"
        others = ""
        if blind(frame):                          # the GIL is elsewhere: show who holds the CPU
            names = {thread.ident: thread.name for thread in threading.enumerate()}
            others = busy_threads(frames, {self._loop_thread_id, threading.get_ident()}, names)
        collected = self._gc_during(self._beat)
        self._count += 1
        self._stalls.append({"at": time.time(), "lag_ms": round(late_s * 1000, 1), "stack": stack,
                             **({"other_threads": others} if others else {}),
                             **({"gc_ms": collected} if collected else {})})
        logger.warning("Event loop blocked for more than %.0f ms; blocking code:\n%s%s%s", late_s * 1000, stack,
                       f"\nthe loop waited; busy threads:\n{others}" if others else "",
                       f"\na full garbage collection took {collected:.0f} ms" if collected else "")

    def _close_stall(self, beat: float) -> None:
        """The stall ended: its full length replaces the length seen when it was detected."""
        total_ms = round((self._beat - beat - INTERVAL_S) * 1000, 1)
        if self._stalls and total_ms > self._stalls[-1]["lag_ms"]:
            self._stalls[-1]["lag_ms"] = total_ms
        if self._stalls and "gc_ms" not in self._stalls[-1] and (collected := self._gc_during(beat)):
            self._stalls[-1]["gc_ms"] = collected
        self._max_ms = max(self._max_ms, self._stalls[-1]["lag_ms"] if self._stalls else 0.0)

    # ----------------------------------------------------------------------- #
    # Read-out
    # ----------------------------------------------------------------------- #

    def stats(self) -> dict:
        last = list(self._stalls)
        return {"threshold_ms": round(self.threshold_s * 1000), "stalls": self._count,
                "max_ms": max([self._max_ms] + [stall["lag_ms"] for stall in last]), "last": last[::-1],
                "full_collections": self._gc_count, "full_collection_max_ms": round(self._gc_max_ms, 1)}
