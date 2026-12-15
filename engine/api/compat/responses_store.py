"""
Stored responses of POST /v1/responses (A63-04): explicitly enabled, owner-scoped, with retention and a quota.

Off by default (integrations.openai_api.stored_responses = false): the route then stays stateless, exactly as
before. When on, a request with "store": true gets an opaque random id ("resp_" + 32 url-safe characters, never
derived from anything) and is kept as one JSON file under data/v1_responses/<account folder>/<id>.json:

  account folder  a hash of the caller's account (engine/api/media_studio/jobs.owner_key of the /v1 caller): another
                  account never finds the file, so every cross-account lookup is a plain 404 (no existence oracle)
  key_id / scope  the per-user key that created it: a scoped key (anything but "full") sees only its own responses
  conversation    the input items of the turn followed by its output items: what previous_response_id continues
  status          queued / in_progress / completed / failed / cancelled / incomplete

Retention (stored_responses_days) and the per-account quota (stored_responses_max) are applied on every write: expired files
are removed, then the oldest finished ones beyond the quota; when every slot is held by running responses the
caller gets 429. Files are written atomically (temporary file + rename); a file the previous version never had is
simply ignored by it (no schema, no migration).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

FOLDER = "v1_responses"
RESPONSE_ID = re.compile(r"^resp_[A-Za-z0-9_-]{32}$")
RUNNING = ("queued", "in_progress")
TERMINAL = ("completed", "failed", "cancelled", "incomplete")
DEFAULT_RETENTION_DAYS = 30
DEFAULT_QUOTA = 200
FULL_SCOPE = "full"


@dataclass(frozen=True)
class StoreSettings:
    enabled: bool = False
    retention_days: float = DEFAULT_RETENTION_DAYS
    max_per_account: int = DEFAULT_QUOTA


def store_settings(services: SettingsView) -> StoreSettings:
    """integrations.openai_api.stored_responses(_days, _max), with safe defaults for missing or malformed values."""
    raw = services.settings.integrations.get("openai_api", {}) or {}
    try:
        days = max(0.0, float(raw.get("stored_responses_days", DEFAULT_RETENTION_DAYS)))
    except (TypeError, ValueError):
        days = DEFAULT_RETENTION_DAYS
    try:
        quota = max(1, int(raw.get("stored_responses_max", DEFAULT_QUOTA)))
    except (TypeError, ValueError):
        quota = DEFAULT_QUOTA
    return StoreSettings(enabled=raw.get("stored_responses") is True, retention_days=days, max_per_account=quota)


def new_response_id() -> str:
    """An opaque random id: 24 random bytes, url-safe (32 characters). Nothing about the caller is in it."""
    return "resp_" + secrets.token_urlsafe(24)


@dataclass(frozen=True)
class Caller:
    """Who may see a stored response: the account (owner_key) and the per-user key with its scope (None = no key)."""
    account: str
    key_id: str | None = None
    scope: str = FULL_SCOPE

    def sees(self, record: dict) -> bool:
        """A full key, the settings key and a local client see the account's responses; a scoped key only its own."""
        if record.get("account") != self.account:
            return False
        return self.scope == FULL_SCOPE or record.get("key_id") == self.key_id


class ResponseStore:
    def __init__(self, root: Path, clock=time.time) -> None:
        self.root = root
        self._clock = clock

    def _folder(self, account: str) -> Path:
        return self.root / hashlib.sha256(account.encode()).hexdigest()[:24]

    def _path(self, account: str, response_id: str) -> Path:
        return self._folder(account) / f"{response_id}.json"

    # ---------------------------------------------------------------- reading
    def get(self, caller: Caller, response_id: str) -> dict | None:
        if not RESPONSE_ID.match(response_id or ""):
            return None
        record = self._read(self._path(caller.account, response_id))
        return record if record is not None and caller.sees(record) else None

    def _read(self, path: Path) -> dict | None:
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return record if isinstance(record, dict) else None

    def _records(self, account: str) -> list[dict]:
        folder = self._folder(account)
        if not folder.is_dir():
            return []
        found = [self._read(path) for path in folder.glob("resp_*.json")]
        return [record for record in found if record is not None]

    def find_idempotent(self, caller: Caller, idempotency_key: str) -> dict | None:
        """The response a previous request with the same Idempotency-Key created (same account and key)."""
        for record in self._records(caller.account):
            if record.get("idempotency_key") == idempotency_key and record.get("key_id") == caller.key_id:
                return record
        return None

    # ---------------------------------------------------------------- writing
    def put(self, record: dict) -> None:
        path = self._path(record["account"], record["id"])
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(f".{secrets.token_hex(4)}.tmp")
        temporary.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, path)

    def update(self, caller: Caller, response_id: str, **fields: Any) -> dict | None:
        record = self.get(caller, response_id)
        if record is None:
            return None
        record.update(fields)
        self.put(record)
        return record

    def make_room(self, account: str, settings: StoreSettings) -> bool:
        """Retention, then the quota (oldest finished first). False = the account is full of running responses."""
        now = self._clock()
        kept = []
        for record in sorted(self._records(account), key=lambda r: r.get("created", 0)):
            expired = settings.retention_days and now - float(record.get("created", now)) > settings.retention_days * 86400
            if expired and record.get("status") not in RUNNING:
                self._remove(account, record["id"])
            else:
                kept.append(record)
        excess = len(kept) - settings.max_per_account + 1          # one slot for the response being created
        for record in [r for r in kept if r.get("status") not in RUNNING][:max(0, excess)]:
            self._remove(account, record["id"])
            excess -= 1
        return excess <= 0

    def _remove(self, account: str, response_id: str) -> None:
        try:
            self._path(account, response_id).unlink()
        except OSError as exc:
            logger.debug("Stored response %s not removed: %s", response_id, exc)


def store_for(services: SettingsView) -> ResponseStore:
    return ResponseStore((Path(services.settings.paths.data_dir) / FOLDER).resolve())
