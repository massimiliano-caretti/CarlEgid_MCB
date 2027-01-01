"""
UNS-1: the queue of the Training page. Runs the owner confirmed wait here and start one after another, never two on the
GPU: the next one is handed to finetune_run start (page_bridge.call, the same checks as a chat's start) only when no
run holds the GPU. <training_root>/queue.json keeps the entries, oldest first:

  {"id", "args" (the start's arguments), "user_id", "added", "state": waiting | held | refused, "reason",
   "attempts", "next_try"}

A start refused for a passing reason (the GPU busy, the VRAM the chat model holds) is HELD and tried again after
RETRY_S, at most MAX_ATTEMPTS times; any other refusal leaves the entry REFUSED with the reason (it never blocks the
ones behind it). A started entry leaves the queue: its run is in the runs list. The worker runs only while the queue
has entries to start, looks at the GPU every POLL_S, and stops when the queue is empty; after an engine restart it
resumes when the Training page is opened again (nothing starts on the GPU before the owner looks).
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Awaitable, Callable

from engine.domains.science.mlresearch.training import run_files as files

logger = logging.getLogger(__name__)

QUEUE = "queue.json"
WAITING, HELD, REFUSED = "waiting", "held", "refused"
POLL_S = 15.0
RETRY_S = 300.0
MAX_ATTEMPTS = 12
PASSING = ("one GPU job at a time", "VRAM", "is running")       # a refusal that a later try may not meet
_lock = threading.Lock()


# --------------------------------------------------------------------------- #
# The file
# --------------------------------------------------------------------------- #

def entries(root: Path) -> list[dict]:
    return list(files.read_json(Path(root) / QUEUE).get("entries") or [])


def _write(root: Path, items: list[dict]) -> None:
    files.write_json(Path(root) / QUEUE, {"entries": items})


def add(root: Path, args: dict, user_id: str | None) -> dict:
    entry = {"id": f"q_{secrets.token_hex(6)}", "args": dict(args), "user_id": user_id, "added": time.time(),
             "state": WAITING, "reason": "", "attempts": 0, "next_try": 0.0}
    with _lock:
        _write(root, [*entries(root), entry])
    return entry


def remove(root: Path, entry_id: str) -> bool:
    with _lock:
        items = entries(root)
        kept = [item for item in items if item.get("id") != entry_id]
        if len(kept) == len(items):
            return False
        _write(root, kept)
    return True


def _update(root: Path, entry_id: str, **changes) -> None:
    with _lock:
        _write(root, [{**item, **changes} if item.get("id") == entry_id else item for item in entries(root)])


def pending(items: list[dict]) -> list[dict]:
    return [item for item in items if item.get("state") in (WAITING, HELD)]


def due(items: list[dict], now: float) -> dict | None:
    """The oldest entry that may be tried now."""
    return next((item for item in pending(items) if float(item.get("next_try") or 0) <= now), None)


def settle(root: Path, entry: dict, ok: bool, reason: str, now: float) -> str:
    """After a try: started (out of the queue), held for a later try, or refused. Returns the entry's new state."""
    if ok:
        remove(root, entry["id"])
        return "started"
    attempts = int(entry.get("attempts") or 0) + 1
    passing = any(marker in reason for marker in PASSING) and attempts < MAX_ATTEMPTS
    state = HELD if passing else REFUSED
    _update(root, entry["id"], state=state, reason=reason, attempts=attempts, next_try=now + RETRY_S if passing else 0)
    return state


# --------------------------------------------------------------------------- #
# The worker
# --------------------------------------------------------------------------- #

_worker: asyncio.Task | None = None


async def drain(root: Path, busy: Callable[[], Awaitable[bool]],
                start: Callable[[dict], Awaitable[tuple[bool, str]]], sleep=asyncio.sleep) -> None:
    """Starts the queued runs one at a time while any is pending; returns when the queue has nothing to start."""
    while True:
        items = await asyncio.to_thread(entries, root)
        if not pending(items):
            return
        now = time.time()
        entry = due(items, now)
        if entry is None or await busy():
            await sleep(POLL_S)
            continue
        try:
            ok, reason = await start(entry)
        except Exception as exc:                          # noqa: BLE001 - a broken start never stops the queue
            logger.warning("Queued fine-tuning run %s not started: %s", entry.get("id"), exc)
            ok, reason = False, f"not started: {exc}"
        await asyncio.to_thread(settle, root, entry, ok, reason, now)
        if ok:
            await sleep(POLL_S)                           # its supervisor marks the run active


def ensure_worker(root: Path, busy: Callable[[], Awaitable[bool]],
                  start: Callable[[dict], Awaitable[tuple[bool, str]]]) -> bool:
    """Starts the worker when the queue has something to start and none runs; True when one runs now."""
    global _worker
    if _worker is not None and not _worker.done():
        return True
    if not pending(entries(root)):
        return False
    _worker = asyncio.get_running_loop().create_task(drain(root, busy, start), name="training-queue")
    return True


def worker_running() -> bool:
    return _worker is not None and not _worker.done()


def public(items: list[dict]) -> list[dict[str, Any]]:
    """The entries as the page shows them (what each would train, its state and reason)."""
    keys = ("base_model", "data", "name", "rank", "epochs", "kind")
    return [{"id": item["id"], "state": item.get("state"), "reason": item.get("reason") or "",
             "added": item.get("added"), "attempts": item.get("attempts") or 0, "next_try": item.get("next_try") or 0,
             **{key: item["args"].get(key) for key in keys if item.get("args", {}).get(key) is not None}}
            for item in items]
