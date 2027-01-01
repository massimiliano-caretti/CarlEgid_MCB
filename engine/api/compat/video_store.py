"""
The records of the /v1/videos API (engine/api/compat/videos.py): one small JSON file under the data folder
(<data>/v1_videos/videos.json), so a client's list survives a restart. It holds what the API reports and where the
files are, never the prompt.

  store_for(settings)               the process's store of that data folder (read at its first use, not at start-up)
  VideoStore.get(owner, video_id)   a record of that account, else None (another account's record does not exist)
  VideoStore.page(owner, after, limit, order)   (records, has_more); KeyError when `after` is not one of its own
  VideoStore.add / update / drop    in memory; save() writes the file (in a worker thread, the newest version wins),
                                    save_now() at once (a cancelled job)
  public(record)                    the OpenAI video object (spec 2.3.0)

At the first read, a record still queued or in progress belongs to a run of the engine that ended: it is reported as
failed ("interrupted"). drop() forgets a record only: the video and its pictures stay on disk (the user's files are
never removed by the API). At most MAX_RECORDS are kept: past it the oldest finished ones are forgotten the same way.
A progress change stays in memory (the status reads cost nothing); every change of status is written.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

QUEUED, IN_PROGRESS, COMPLETED, FAILED = "queued", "in_progress", "completed", "failed"
ACTIVE = (QUEUED, IN_PROGRESS)
MAX_RECORDS = 2000
FOLDER, FILE = "v1_videos", "videos.json"
INTERRUPTED = {"code": "interrupted", "message": "CarlEgid stopped before this video was finished: create it again"}
PUBLIC_FIELDS = ("id", "model", "status", "progress", "created_at", "completed_at", "size", "seconds", "quality",
                 "error", "remixed_from_video_id")


def public(record: dict) -> dict[str, Any]:
    found = {name: record.get(name) for name in PUBLIC_FIELDS}
    return {"id": found.pop("id"), "object": "video", **found, "expires_at": None}


class VideoStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._records: dict[str, dict] | None = None
        self._version = self._written = 0
        self._write_lock = threading.Lock()

    # ---------------------------------------------------------------- reading
    @property
    def records(self) -> dict[str, dict]:
        if self._records is None:
            self._records = self._load()
        return self._records

    def _load(self) -> dict[str, dict]:
        try:
            listed = json.loads(self.path.read_text(encoding="utf-8")).get("videos") or []
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, AttributeError) as exc:      # unreadable: kept aside, a new list begins
            logger.warning("The /v1/videos records cannot be read (%s): kept as %s.unreadable", exc, FILE)
            try:
                self.path.replace(self.path.with_name(FILE + ".unreadable"))
            except OSError:
                pass
            return {}
        records = {}
        interrupted = False
        for record in listed:
            if not isinstance(record, dict) or not isinstance(record.get("id"), str):
                continue
            if record.get("status") in ACTIVE:                    # a run of the engine that ended
                record.update(status=FAILED, error=dict(INTERRUPTED))
                interrupted = True
            records[record["id"]] = record
        if interrupted:
            self._records = records
            self.save_now()
        return records

    def get(self, owner: str, video_id: str) -> dict | None:
        record = self.records.get(video_id)
        return record if record is not None and record.get("owner") == owner else None

    def page(self, owner: str, after: str | None, limit: int, order: str) -> tuple[list[dict], bool]:
        mine = [record for record in self.records.values() if record.get("owner") == owner]
        mine.sort(key=lambda record: record.get("seq") or 0, reverse=order == "desc")
        start = 0
        if after:
            ids = [record["id"] for record in mine]
            if after not in ids:
                raise KeyError(after)
            start = ids.index(after) + 1
        return mine[start:start + limit], len(mine) > start + limit

    # ---------------------------------------------------------------- changing
    def add(self, record: dict) -> None:
        records = self.records
        record["seq"] = max((item.get("seq") or 0 for item in records.values()), default=0) + 1
        records[record["id"]] = record
        while len(records) > MAX_RECORDS:
            oldest = next((key for key, item in records.items() if item.get("status") not in ACTIVE), None)
            if oldest is None:
                break
            records.pop(oldest)

    def update(self, video_id: str, **fields: Any) -> dict | None:
        record = self.records.get(video_id)
        if record is not None:
            record.update(fields)
        return record

    def drop(self, video_id: str) -> None:
        self.records.pop(video_id, None)

    # ---------------------------------------------------------------- the file
    def _snapshot(self) -> tuple[int, str]:
        self._version += 1
        return self._version, json.dumps({"videos": list(self.records.values())}, ensure_ascii=False)

    def _write(self, version: int, payload: str) -> None:
        from engine.core.atomic_write import atomic_write

        with self._write_lock:
            if version <= self._written:                          # a newer version is already on disk
                return
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                atomic_write(self.path, payload)
                self._written = version
            except OSError as exc:                                # the list stays in memory: the next change retries
                logger.warning("The /v1/videos records cannot be written: %s", exc)

    async def save(self) -> None:
        await asyncio.to_thread(self._write, *self._snapshot())

    def save_now(self) -> None:
        self._write(*self._snapshot())


_STORES: dict[Path, VideoStore] = {}


def store_for(settings: Any) -> VideoStore:
    path = (Path(settings.paths.data_dir) / FOLDER / FILE).resolve()
    store = _STORES.get(path)
    if store is None:
        store = _STORES[path] = VideoStore(path)
    return store
