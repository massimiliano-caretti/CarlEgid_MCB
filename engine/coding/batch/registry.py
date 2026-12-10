"""
The `carlegid batch` runs the engine knows of, for `carlegid monitor` and GET /api/coding-batches (owner only).

The CLI drives the items and reports the whole batch (PUT /api/coding-batches/{id}) whenever an item changes and at
least every REPORT_EVERY_S; the engine only keeps the latest report, in memory (a batch is the CLI's: an engine
restart stops its turns, and the CLI keeps its own JSON summary). A running batch whose CLI has not reported for
STALE_AFTER_S is shown as "no news" (the CLI was killed, or lost the engine), never as running forever; finished
batches are kept KEEP_FINISHED_S, then dropped. At most MAX_BATCHES are kept (the oldest finished go first).
"""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from engine.core.service_views import SettingsView

STALE_AFTER_S = 120.0
KEEP_FINISHED_S = 3600.0
MAX_BATCHES = 20
MAX_ITEMS = 500
ITEM_FIELDS = ("n", "title", "state", "branch", "conversation_id", "files", "insertions", "deletions", "tests",
               "pr_url", "error")
STATES = {"queued", "starting", "running", "committing", "done", "failed", "denied", "stopped", "not_started"}
BUSY = {"starting", "running", "committing"}


class BatchRegistry:
    def __init__(self, clock: Callable[[], float] = time.time):
        self._clock = clock
        self._lock = threading.Lock()
        self._batches: dict[str, dict[str, Any]] = {}

    def report(self, batch_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """The CLI's latest report of the batch replaces the previous one."""
        items = [clean_item(item) for item in list(body.get("items") or [])[:MAX_ITEMS] if isinstance(item, dict)]
        now = self._clock()
        with self._lock:
            entry = self._batches.get(batch_id) or {"id": batch_id, "started_at": now}
            entry.update(title=str(body.get("title") or "")[:200], folder=str(body.get("folder") or "")[:500],
                         jobs=int(body.get("jobs") or 0), finished=bool(body.get("finished")), items=items,
                         reported_at=now)
            self._batches[batch_id] = entry
            self._prune(now)
            return self._view(entry, now)

    def list(self) -> list[dict[str, Any]]:
        now = self._clock()
        with self._lock:
            self._prune(now)
            return [self._view(entry, now) for entry in sorted(self._batches.values(), key=lambda e: -e["started_at"])]

    def _prune(self, now: float) -> None:
        for batch_id, entry in list(self._batches.items()):
            if now - entry["reported_at"] > KEEP_FINISHED_S:
                self._batches.pop(batch_id)
        while len(self._batches) > MAX_BATCHES:
            oldest = min(self._batches.values(), key=lambda e: (not e["finished"], e["reported_at"]))
            self._batches.pop(oldest["id"])

    def _view(self, entry: dict[str, Any], now: float) -> dict[str, Any]:
        items = entry["items"]
        counts: dict[str, int] = {}
        for item in items:
            counts[item["state"]] = counts.get(item["state"], 0) + 1
        stale = not entry["finished"] and now - entry["reported_at"] > STALE_AFTER_S
        return {"id": entry["id"], "title": entry["title"], "folder": entry["folder"], "jobs": entry["jobs"],
                "state": "finished" if entry["finished"] else ("no_news" if stale else "running"),
                "elapsed_s": int(max(0.0, now - entry["started_at"])), "total": len(items), "counts": counts,
                "items": items}


def clean_item(item: dict[str, Any]) -> dict[str, Any]:
    """Only the known fields, short, and a known state ("failed" for anything else)."""
    clean = {key: item.get(key) for key in ITEM_FIELDS if item.get(key) is not None}
    for key in ("title", "branch", "conversation_id", "pr_url", "error"):
        if key in clean:
            clean[key] = str(clean[key])[:300]
    for key in ("n", "files", "insertions", "deletions"):
        if key in clean:
            try:
                clean[key] = int(clean[key])
            except (TypeError, ValueError):
                clean.pop(key)
    if "tests" in clean:
        clean["tests"] = str(clean["tests"])[:20]
    if clean.get("state") not in STATES:
        clean["state"] = "failed"
    return clean


def registry_of(services: SettingsView) -> BatchRegistry:
    """One registry per engine, kept on the services (made on first use)."""
    found = getattr(services, "_coding_batches", None)
    if found is None:
        found = BatchRegistry()
        setattr(services, "_coding_batches", found)
    return found


def monitor_part(services: SettingsView) -> list[dict[str, Any]] | None:
    """The batches for the monitor snapshot, without the per-item list beyond the busy ones (None: none known)."""
    found = getattr(services, "_coding_batches", None)
    if found is None:
        return None
    batches = found.list()
    for batch in batches:
        batch["items"] = [item for item in batch["items"] if item["state"] in BUSY]
    return batches or None
