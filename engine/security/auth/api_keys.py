"""
Per-user API keys of the client-compatible APIs (/v1: OpenAI chat completions, Responses, Anthropic Messages,
and the inbound automation trigger).

Each key belongs to a user (NULL = the owner at this computer, as the guest is) and is shown ONCE when it is created:
only its sha256 is stored, with the first characters (the prefix, "gk_xxxxxxxx") to recognise it in the list.
A key has an optional expiry, can be revoked at any time, records when it was last used, and carries a scope:

  full        everything its user may do through the API (the agent with the user's own rights)
  chat        only the local models answer (/v1 forwarding): the "carlegid" agent, with the user's memories,
              documents and tools, is refused
  no_tools    the agent answers without any tool
  read_only   the agent uses only read-only tools (nothing is written, run or sent)
  project     the agent works only inside one project (its chats are created there); the raw local models
              are refused (403): only the "carlegid" agent
  collection  the agent answers only from one document collection of the user (no tools, no memories,
              "Documents only" mode); the raw local models are refused (403): only the "carlegid" agent
  trigger     only starts one automation (POST /v1/triggers/{id}); nothing else of the API

The single integrations.openai_api.api_key of settings.yaml keeps working exactly as before (it acts as the owner
at this computer); these keys are an addition. A key never gives more than its user has: a network user's key runs
restricted turns (no computer access) like that user's own chats. Keys are checked in constant time and a key
whose user was deleted stops working.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from engine.security.auth.access_policy import user_is_owner
from engine.core.ids import new_id, utc_now_iso
from engine.storage.database import Database

KEY_PREFIX = "gk_"
PREFIX_CHARS = len(KEY_PREFIX) + 8          # visible part: "gk_" + 8 characters
MAX_KEYS_PER_USER = 20
MAX_NAME_CHARS = 80
MAX_EXPIRY_DAYS = 3650
LAST_USED_RESOLUTION_S = 60                 # "last used" is written at most once a minute per key (no write per request)

SCOPE_FULL = "full"
SCOPE_CHAT = "chat"
SCOPE_NO_TOOLS = "no_tools"
SCOPE_READ_ONLY = "read_only"
SCOPE_PROJECT = "project"
SCOPE_COLLECTION = "collection"
SCOPE_TRIGGER = "trigger"
SCOPES = (SCOPE_FULL, SCOPE_CHAT, SCOPE_NO_TOOLS, SCOPE_READ_ONLY, SCOPE_PROJECT, SCOPE_COLLECTION, SCOPE_TRIGGER)
TARGET_SCOPES = (SCOPE_PROJECT, SCOPE_COLLECTION, SCOPE_TRIGGER)      # scopes that name one object


def key_hash(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8", "surrogateescape")).hexdigest()


def looks_like_key(value: str | None) -> bool:
    return bool(value) and value.startswith(KEY_PREFIX)


@dataclass(frozen=True)
class ApiCaller:
    """Who is calling with a per-user key: the key's user (None = the owner at this computer) and its scope."""
    key_id: str
    user: dict[str, Any] | None
    scope: str
    target: str | None = None

    @property
    def user_id(self) -> str | None:
        return self.user["id"] if self.user else None

    @property
    def owner(self) -> bool:
        return user_is_owner(self.user)


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _public(row) -> dict[str, Any]:
    """A key as the list shows it: never the hash."""
    item = {key: row[key] for key in ("id", "name", "prefix", "scope", "target", "expires_at", "last_used", "created_at")}
    expiry = _parse_time(row["expires_at"])
    item["expired"] = bool(expiry and expiry <= datetime.now(timezone.utc))
    return item


class ApiKeyStore:
    def __init__(self, database: Database, users: Any = None):
        self._db = database
        self._users = users                 # UserStore: the key's user is read at every use (role changes, deletion)

    def create(self, user_id: str | None, name: str, scope: str, target: str | None = None,
               expires_in_days: int | None = None) -> tuple[dict[str, Any], str]:
        """New key; returns (public record, plain key). The plain key is returned only here."""
        if scope not in SCOPES:
            raise ValueError(f"invalid scope: {scope}")
        if (scope in TARGET_SCOPES) != bool(target):
            raise ValueError("this scope needs a target" if scope in TARGET_SCOPES else "this scope takes no target")
        if len(self.list(user_id)) >= MAX_KEYS_PER_USER:
            raise ValueError("too many keys")
        expires_at = None
        if expires_in_days:
            days = int(expires_in_days)
            if not 1 <= days <= MAX_EXPIRY_DAYS:
                raise ValueError("invalid expiry")
            expires_at = (datetime.now(timezone.utc) + timedelta(days=days)).isoformat(timespec="seconds")
        key = KEY_PREFIX + secrets.token_urlsafe(32)
        key_id = new_id()
        clean_name = (name or "").strip()[:MAX_NAME_CHARS] or scope
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO api_keys (id, user_id, name, prefix, key_hash, scope, target, expires_at, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (key_id, user_id, clean_name, key[:PREFIX_CHARS], key_hash(key), scope, target, expires_at, utc_now_iso()))
        return self.get(key_id, user_id), key

    def get(self, key_id: str, user_id: str | None) -> dict[str, Any] | None:
        rows = self._db.query("SELECT * FROM api_keys WHERE id = ? AND user_id IS ?", (key_id, user_id))
        return _public(rows[0]) if rows else None

    def list(self, user_id: str | None) -> list[dict[str, Any]]:
        rows = self._db.query("SELECT * FROM api_keys WHERE user_id IS ? ORDER BY created_at DESC", (user_id,))
        return [_public(row) for row in rows]

    def revoke(self, key_id: str, user_id: str | None) -> bool:
        """Only the key's own user can revoke it (another user's key is "not found")."""
        with self._db.transaction() as conn:
            return conn.execute("DELETE FROM api_keys WHERE id = ? AND user_id IS ?", (key_id, user_id)).rowcount > 0

    def revoke_target(self, scope: str, target: str) -> int:
        """Keys bound to an object that no longer exists (a deleted automation, project or collection)."""
        with self._db.transaction() as conn:
            return conn.execute("DELETE FROM api_keys WHERE scope = ? AND target = ?", (scope, target)).rowcount

    def verify(self, key: str | None) -> ApiCaller | None:
        """
        The caller of a key, or None (unknown, expired, or its user no longer exists). The row is found by the hash
        (an index lookup), then the hashes are compared in constant time.
        """
        if not looks_like_key(key):
            return None
        digest = key_hash(key)
        rows = self._db.query("SELECT * FROM api_keys WHERE key_hash = ?", (digest,))
        if not rows or not secrets.compare_digest(rows[0]["key_hash"].encode(), digest.encode()):
            return None
        row = rows[0]
        now = datetime.now(timezone.utc)
        expiry = _parse_time(row["expires_at"])
        if expiry is not None and expiry <= now:
            return None
        user = None
        if row["user_id"] is not None:
            user = self._users.get(row["user_id"]) if self._users is not None else None
            if user is None or user.get("disabled"):                    # FEAT-20: a disabled account's keys too
                return None
        last = _parse_time(row["last_used"])
        if last is None or (now - last).total_seconds() >= LAST_USED_RESOLUTION_S:
            with self._db.transaction() as conn:
                conn.execute("UPDATE api_keys SET last_used = ? WHERE id = ?", (utc_now_iso(), row["id"]))
        return ApiCaller(key_id=row["id"], user=user, scope=row["scope"], target=row["target"])
