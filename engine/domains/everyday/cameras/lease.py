"""
A shared lease of THIS computer's webcam and microphone between the user's features and the self's senses
(TODO_PERSONALITY R11.14; docs/PERSONALITY_RUNTIME_REVIEW_2026-10-13.md 4.G). One process-wide table, no I/O.

  the user's features   always get the device: `async with lease.user("camera")` around a capture (the engine's
                        webcam photo, local_webcam.capture), or hold(device, holder, ttl_s) / release(device,
                        holder) for something long (a meeting recording: renewed by each chunk, so a recording that
                        is abandoned without its end frees the device by itself after ttl_s). A reading of the self
                        in progress on that device is CANCELLED first (its ffmpeg killed and reaped by the capture's
                        own cancellation path) and waited for at most PREEMPT_WAIT_S: the user never waits longer
                        and never gets "busy" because of the self.
  the self's senses     `run_as_self(device, coroutine)`: while a user's feature holds the device the coroutine is
                        not started at all (DeviceBusy: the channel's health says "busy", its backoff applies, no
                        ffmpeg is spawned); else it runs as the device's self holder, cancellable by a user's feature
                        (DeviceBusy too: it gave way).
Only the self's senses check the lease, and only with personality.perception.device_lease on: off, the self behaves
exactly as before and the user's features are unchanged (holding a lease nobody checks costs nothing).
"""

from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Awaitable

DEVICES = ("camera", "microphone")
PREEMPT_WAIT_S = 3.0          # a user's feature waits at most this long for a reading of the self to give way

_holds: dict[str, dict[str, float | None]] = {name: {} for name in DEVICES}   # device -> holder -> expiry (None: held)
_self: dict[str, dict[str, Any]] = {}                                           # device -> {"task", "preempted"}
_seq = 0


class DeviceBusy(RuntimeError):
    """The device is used by one of the user's features: the self skips this reading."""


def _clean(device: str, now: float | None = None) -> dict:
    now = time.monotonic() if now is None else now
    holds = _holds.setdefault(device, {})
    for holder in [name for name, until in holds.items() if until is not None and until <= now]:
        del holds[holder]
    return holds


def in_use(device: str) -> bool:
    """True while one of the user's features holds the device."""
    return bool(_clean(device))


def holders(device: str) -> list[str]:
    return sorted(_clean(device))


def _give_way(device: str) -> asyncio.Task | None:
    """A reading of the self on the device is told to give way (cancelled); its task, to wait for, or None."""
    found = _self.get(device)
    task = (found or {}).get("task")
    if task is None or task.done():
        return None
    found["preempted"] = True
    task.cancel()
    return task


def hold(device: str, holder: str, ttl_s: float | None = None) -> None:
    """A user's feature takes the device (again: renewed) without waiting (a sync caller: a recording's start or
    chunk); `ttl_s` = the hold lapses by itself unless renewed. A reading of the self in progress is cancelled."""
    _clean(device)[holder] = None if ttl_s is None else time.monotonic() + max(0.1, float(ttl_s))
    _give_way(device)


async def acquire(device: str, holder: str, ttl_s: float | None = None) -> None:
    """hold(), then wait (at most PREEMPT_WAIT_S) until a reading of the self in progress has given the device back."""
    hold(device, holder, ttl_s)
    task = _self.get(device, {}).get("task")
    if task is not None and not task.done():
        await asyncio.wait({task}, timeout=PREEMPT_WAIT_S)


def release(device: str, holder: str) -> None:
    _clean(device).pop(holder, None)


@asynccontextmanager
async def user(device: str) -> AsyncIterator[None]:
    """A short use of the device by a user's feature (a photo): held for the block, the self given way first."""
    global _seq
    _seq += 1
    holder = f"use-{_seq}"
    await acquire(device, holder)
    try:
        yield
    finally:
        release(device, holder)


async def run_as_self(device: str, work: Awaitable) -> Any:
    """Run the self's capture on the device unless a user's feature holds it (DeviceBusy; see the docstring)."""
    if in_use(device):
        close = getattr(work, "close", None)
        if close is not None:
            close()                                  # never started: no "never awaited" warning
        raise DeviceBusy(f"the {device} is in use by one of your features")
    task = asyncio.ensure_future(work)
    entry = {"task": task, "preempted": False}
    _self[device] = entry
    try:
        return await task
    except asyncio.CancelledError:
        current = asyncio.current_task()
        if entry["preempted"] and not (current is not None and current.cancelling()):
            raise DeviceBusy(f"the {device} was given to one of your features") from None
        raise
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if _self.get(device) is entry:
            del _self[device]


def reset() -> None:
    """Forget every hold (tests, engine restart)."""
    for device in DEVICES:
        _holds[device] = {}
    _self.clear()


__all__ = ["DEVICES", "PREEMPT_WAIT_S", "DeviceBusy", "in_use", "holders", "hold", "acquire", "release", "user",
           "run_as_self", "reset"]
