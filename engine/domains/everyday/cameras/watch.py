"""
Unattended capture of RTSP / ONVIF cameras for a bounded time ("watch the garden camera tonight"): the answer to
"what happened last night?" needs pictures taken while nobody was asking.

A watch is an asyncio task of the engine. Every interval it checks each camera for motion with the same local frame
difference as camera_motion (engine/domains/everyday/cameras/motion.py: no model, no network beyond the camera) and, when there is
motion, takes ONE snapshot into CarlEgid's camera archive as a "motion" item (score, whole-picture change flag, the
watch id). Nothing else is recorded: no continuous video, no clip, no upload, no analysis (camera_analyze describes
the items afterwards with the local vision model, when asked).

Bounds (cameras.* settings): at most watch_max_hours long, checks no closer than watch_min_interval_s, at most
watch_max_snapshots_per_hour snapshots per camera per hour (a tree in the wind cannot fill the disk), a camera that
fails watch_max_failures checks in a row is left out (said in the status). A watch ends at its end time, on stop, or
when CarlEgid stops (it is not resumed after a restart: the status says so). Started only on the user's confirmation.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Awaitable, Callable

WATCHES: dict[str, "Watch"] = {}


@dataclass
class Watch:
    id: str
    cameras: list[str]                          # camera ids
    names: dict[str, str]
    started: datetime
    until: datetime
    interval_s: float
    max_per_hour: int
    checks: int = 0
    captures: int = 0
    failures: dict[str, int] = field(default_factory=dict)
    dropped: list[str] = field(default_factory=list)
    last_error: str = ""
    stopped: str = ""
    recent: dict[str, list[float]] = field(default_factory=dict)      # capture times per camera (rate limit)
    task: asyncio.Task | None = None

    def public(self) -> dict:
        return {"id": self.id, "cameras": [self.names.get(c, c) for c in self.cameras],
                "started": self.started.isoformat(timespec="seconds"), "until": self.until.isoformat(timespec="seconds"),
                "interval_s": self.interval_s, "checks": self.checks, "motion_snapshots": self.captures,
                "cameras_left_out": [self.names.get(c, c) for c in self.dropped], "last_error": self.last_error,
                "state": self.stopped or ("running" if self.task is not None and not self.task.done() else "ended")}


# check(camera_id) -> (motion?, score, global_change); capture(camera_id, data) -> archive item id
CheckFn = Callable[[str], Awaitable[tuple[bool, float, bool]]]
CaptureFn = Callable[[str, dict], Awaitable[str]]


def _allowed(watch: Watch, camera: str, now: float) -> bool:
    window = [t for t in watch.recent.get(camera, []) if now - t < 3600]
    watch.recent[camera] = window
    return len(window) < watch.max_per_hour


async def run_watch(watch: Watch, check: CheckFn, capture: CaptureFn, max_failures: int,
                    clock: Callable[[], datetime] = lambda: datetime.now().astimezone(),
                    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep) -> None:
    """The loop of one watch (tests drive it with their own check / capture / clock / sleep)."""
    try:
        while clock() < watch.until and not watch.stopped:
            active = [c for c in watch.cameras if c not in watch.dropped]
            if not active:
                watch.stopped = "ended: every camera failed"
                break
            for camera in active:
                try:
                    motion, score, global_change = await check(camera)
                    watch.failures[camera] = 0
                except Exception as exc:                      # a camera off line: counted, never the whole watch
                    watch.failures[camera] = watch.failures.get(camera, 0) + 1
                    watch.last_error = f"{watch.names.get(camera, camera)}: {exc}"[:300]
                    if watch.failures[camera] >= max_failures:
                        watch.dropped.append(camera)
                    continue
                watch.checks += 1
                now = time.monotonic()
                if motion and _allowed(watch, camera, now):
                    try:
                        await capture(camera, {"score": round(score, 4), "global_change": global_change,
                                               "watch": watch.id})
                        watch.captures += 1
                        watch.recent.setdefault(camera, []).append(now)
                    except Exception as exc:
                        watch.last_error = f"{watch.names.get(camera, camera)} snapshot: {exc}"[:300]
            remaining = (watch.until - clock()).total_seconds()
            if remaining <= 0:
                break
            await sleep(min(watch.interval_s, remaining))
        if not watch.stopped:
            watch.stopped = "ended at its end time"
    except asyncio.CancelledError:
        watch.stopped = watch.stopped or "stopped"
        raise


def start(cameras: list[str], names: dict[str, str], hours: float, interval_s: float, settings: Any,
          check: CheckFn, capture: CaptureFn) -> Watch:
    max_hours = float(getattr(settings, "watch_max_hours", 12))
    if not 0 < hours <= max_hours:
        raise ValueError(f"a watch lasts up to {max_hours:g} hours (cameras.watch_max_hours)")
    interval = max(float(interval_s or 0), float(getattr(settings, "watch_min_interval_s", 15)))
    if not cameras:
        raise ValueError("no camera to watch")
    busy = {c for w in WATCHES.values() if w.task is not None and not w.task.done() for c in w.cameras}
    if busy & set(cameras):
        raise ValueError("a watch is already running on " + ", ".join(names.get(c, c) for c in busy & set(cameras))
                         + ": stop it first")
    now = datetime.now().astimezone()
    watch = Watch(uuid.uuid4().hex[:8], list(cameras), dict(names), now, now + timedelta(hours=hours), interval,
                  int(getattr(settings, "watch_max_snapshots_per_hour", 60)))
    watch.task = asyncio.get_running_loop().create_task(
        run_watch(watch, check, capture, int(getattr(settings, "watch_max_failures", 10))), name=f"camera-watch-{watch.id}")
    WATCHES[watch.id] = watch
    return watch


def stop(watch_id: str) -> Watch | None:
    watch = WATCHES.get(watch_id)
    if watch is None:
        return None
    watch.stopped = "stopped by the user"
    if watch.task is not None and not watch.task.done():
        watch.task.cancel()
    return watch


def listing() -> list[dict]:
    return [w.public() for w in WATCHES.values()]
