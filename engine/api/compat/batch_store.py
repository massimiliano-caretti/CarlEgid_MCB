"""
The batches of POST /v1/batches (A63-07) on disk: explicitly enabled, owner-scoped, crash-safe, with retention.

Off by default (integrations.openai_api.batches = false): the routes then answer 404 and nothing is written. When on,
a batch gets an opaque random id ("batch_" + 32 url-safe characters, never derived from anything) and a folder
data/v1_batches/<account folder>/<id>/ holding

  batch.json      the batch object (status, counts, times, metadata) and who may see it (account, key, scope);
                  rewritten atomically (temporary file + rename) at every change
  input.jsonl     the requests as validated at creation (never changed afterwards)
  results/<n>.json  the result of request n (0-based), written atomically ONCE: a request with a result file is
                  never run again, also after a restart; one without is still to do

The same state machine as the nightly batch jobs (engine/assistant/scheduler/batch_jobs.py: pending -> running ->
done / error, the rows left running by a stop go back to pending, finished items are never processed again), kept in
files of its own: those jobs are folder runs of the owner in SQLite rows, these are an API client's requests. A
request started twice without leaving a result (the engine stopped under it twice: MAX_ATTEMPTS) is marked failed
with the reason "interrupted" instead of being tried a third time.

  account folder  a hash of the caller's account (the /v1 caller's owner_key, as the stored responses): another
                  account never finds the folder, so every cross-account lookup is a plain 404
  key_id / scope  the per-user key that created it: a scoped key sees only its own batches

Finished batches older than batches_days are removed when the account creates a new one, then the oldest finished
beyond batches_max; an account whose every slot holds a batch still running gets 429. A previous version never reads
this folder (no schema, no migration).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from engine.api.compat.responses_store import Caller
from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

FOLDER = "v1_batches"
BATCH_ID = re.compile(r"^batch_[A-Za-z0-9_-]{32}$")
RUNNING = ("validating", "in_progress", "finalizing", "cancelling")
TERMINAL = ("completed", "failed", "expired", "cancelled")
PRIVATE = ("account", "key_id", "scope", "owner", "attempts")
WINDOW_S = {"24h": 24 * 3600}
MAX_ATTEMPTS = 2
DEFAULT_RETENTION_DAYS = 30
DEFAULT_QUOTA = 20
DEFAULT_MAX_REQUESTS = 500


@dataclass(frozen=True)
class BatchSettings:
    enabled: bool = False
    retention_days: float = DEFAULT_RETENTION_DAYS
    max_per_account: int = DEFAULT_QUOTA
    max_requests: int = DEFAULT_MAX_REQUESTS


def _number(raw: dict, key: str, default, kind, minimum):
    try:
        return max(minimum, kind(raw.get(key, default)))
    except (TypeError, ValueError):
        return default


def batch_settings(services: SettingsView) -> BatchSettings:
    """integrations.openai_api.batches(_days, _max, _max_requests), safe defaults for missing or malformed values."""
    raw = services.settings.integrations.get("openai_api", {}) or {}
    return BatchSettings(enabled=raw.get("batches") is True,
                         retention_days=_number(raw, "batches_days", DEFAULT_RETENTION_DAYS, float, 0.0),
                         max_per_account=_number(raw, "batches_max", DEFAULT_QUOTA, int, 1),
                         max_requests=_number(raw, "batches_max_requests", DEFAULT_MAX_REQUESTS, int, 1))


def new_batch_id() -> str:
    return "batch_" + secrets.token_urlsafe(24)


def public(record: dict) -> dict:
    """The OpenAI batch object: the record without who may see it and the run's bookkeeping."""
    return {key: value for key, value in record.items() if key not in PRIVATE}


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


class BatchStore:
    def __init__(self, root: Path, clock=time.time) -> None:
        self.root = root
        self._clock = clock

    def _account_folder(self, account: str) -> Path:
        return self.root / hashlib.sha256(account.encode()).hexdigest()[:24]

    def folder(self, record: dict) -> Path:
        return self._account_folder(record["account"]) / record["id"]

    # ---------------------------------------------------------------- reading
    def get(self, caller: Caller, batch_id: str) -> dict | None:
        """The caller's batch (None for an unknown id, another account's, or another key's for a scoped key)."""
        if not BATCH_ID.match(batch_id or ""):
            return None
        record = read_json(self._account_folder(caller.account) / batch_id / "batch.json")
        return record if isinstance(record, dict) and caller.sees(record) else None

    def reload(self, record: dict) -> dict | None:
        found = read_json(self.folder(record) / "batch.json")
        return found if isinstance(found, dict) else None

    def listed(self, caller: Caller) -> list[dict]:
        """The caller's batches, newest first."""
        return sorted((r for r in self._records(self._account_folder(caller.account)) if caller.sees(r)),
                      key=lambda r: r.get("created_at", 0), reverse=True)

    def _records(self, account_folder: Path) -> Iterator[dict]:
        if not account_folder.is_dir():
            return
        for path in account_folder.glob("batch_*/batch.json"):
            record = read_json(path)
            if isinstance(record, dict):
                yield record

    def unfinished(self) -> list[dict]:
        """Every account's batches still to run, oldest first (what the worker takes, also after a restart)."""
        if not self.root.is_dir():
            return []
        found = [r for folder in self.root.iterdir() if folder.is_dir()
                 for r in self._records(folder) if r.get("status") in RUNNING]
        return sorted(found, key=lambda r: r.get("created_at", 0))

    def requests(self, record: dict) -> list[dict]:
        lines = []
        try:
            with open(self.folder(record) / "input.jsonl", encoding="utf-8") as handle:
                lines = [json.loads(line) for line in handle if line.strip()]
        except (OSError, ValueError) as exc:
            logger.warning("Batch %s: its input is not readable: %s", record.get("id"), exc)
        return lines

    def results(self, record: dict) -> dict[int, dict]:
        folder = self.folder(record) / "results"
        found = {}
        if folder.is_dir():
            for path in folder.glob("*.json"):
                if path.stem.isdigit() and isinstance(result := read_json(path), dict):
                    found[int(path.stem)] = result
        return found

    # ---------------------------------------------------------------- writing
    def create(self, record: dict, requests: list[dict]) -> dict:
        folder = self.folder(record)
        folder.mkdir(parents=True, exist_ok=True)
        temporary = folder / f".input.{secrets.token_hex(4)}.tmp"
        temporary.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in requests), encoding="utf-8")
        os.replace(temporary, folder / "input.jsonl")
        write_json(folder / "batch.json", record)
        return record

    def update(self, record: dict, **fields: Any) -> dict | None:
        """Re-reads the batch and writes the fields (the route and the worker both write: never a stale copy)."""
        current = self.reload(record)
        if current is None:
            return None
        current.update(fields)
        write_json(self.folder(current) / "batch.json", current)
        return current

    def put_result(self, record: dict, index: int, result: dict) -> bool:
        """Writes the result of request `index` once; False when it already had one (never overwritten)."""
        path = self.folder(record) / "results" / f"{index}.json"
        if path.exists():
            return False
        write_json(path, result)
        return True

    def make_room(self, account: str, settings: BatchSettings) -> bool:
        """Retention, then the quota (oldest finished first). False = every slot holds a batch still running."""
        now = self._clock()
        kept = []
        for record in sorted(self._records(self._account_folder(account)), key=lambda r: r.get("created_at", 0)):
            old = settings.retention_days and now - float(record.get("created_at", now)) > settings.retention_days * 86400
            if old and record.get("status") in TERMINAL:
                self._remove(record)
            else:
                kept.append(record)
        excess = len(kept) - settings.max_per_account + 1             # one slot for the batch being created
        for record in [r for r in kept if r.get("status") in TERMINAL][:max(0, excess)]:
            self._remove(record)
            excess -= 1
        return excess <= 0

    def _remove(self, record: dict) -> None:
        try:
            shutil.rmtree(self.folder(record))
        except OSError as exc:
            logger.debug("Batch %s not removed: %s", record.get("id"), exc)


def store_for(services: SettingsView) -> BatchStore:
    return BatchStore((Path(services.settings.paths.data_dir) / FOLDER).resolve())
