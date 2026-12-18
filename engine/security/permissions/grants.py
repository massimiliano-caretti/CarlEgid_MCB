"""
Narrow, revocable permission grants made of an impact (permissions/impact.py).

The permission dialog of an impact-aware call (run_shell, shell_session, run_python) offers:

  allow_command   this exact call, until the end of the turn (memory)
  allow_turn      the same categories AND targets (hosts, packages, folders, remotes) for the rest of the turn (memory)
  allow_hour      the same, in this chat, for one hour (database: survives a restart, expires by itself)
  allow_project   the same, in every chat of the project, for agent.impact_project_grant_days (database)

A grant never widens beyond what was shown: network to pypi.org does not cover example.com, a read of
~/data/x.csv covers ~/data but not ~/.ssh. A grant never covers the whole home, / or a system folder (a file there
is granted alone), and the home's dot-files and secret-looking names (~/.ssh, ~/.bashrc, *.pem...) are always asked. Every active grant is listed in Settings > Folder permissions
with Revoke; expired ones are dropped when read.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from engine.core.ids import new_id

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from engine.storage.database import Database

KIND_COMMAND, KIND_TURN, KIND_HOUR, KIND_PROJECT = "command", "turn", "hour", "project"
KINDS = (KIND_COMMAND, KIND_TURN, KIND_HOUR, KIND_PROJECT)
HOUR_S = 3600
DEFAULT_PROJECT_DAYS = 30
EXPIRED_CLEANUP_S = 600                  # how often the reads delete the expired grants
PATH_CATEGORIES = {"file_write", "file_read_outside", "delete"}
# "no_sandbox" (impact/model.py): its target names WHY nothing isolates the call here ("unisolated:missing",
# "unisolated:apparmor"...). A grant covers only the same reason, never "*": an old "allow for this project" given
# while bubblewrap was missing does not cover a later breakage of the isolation (e.g. after an AppArmor update).
EXACT_CATEGORIES = {"no_sandbox"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS permission_grants (
    id TEXT PRIMARY KEY,
    user_id TEXT,
    conversation_id TEXT,
    project_key TEXT,
    kind TEXT NOT NULL,
    categories TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    expires_at REAL
);
CREATE INDEX IF NOT EXISTS idx_permission_grants_user ON permission_grants(user_id);
"""


def normalize_target(category: str, target: str) -> str:
    """The comparable form of a target: folders for paths, the host (or remote name) for git remotes."""
    text = str(target or "").strip()
    if category in PATH_CATEGORIES and text:
        real = Path(os.path.realpath(os.path.expanduser(text)))
        return str(real)
    if category == "git_remote":
        if "(" in text and text.endswith(")"):
            return text.rsplit("(", 1)[1][:-1].strip().lower()
        parts = text.split()
        return (parts[-1] if parts else text).lower()
    return text.lower() if category == "network" else text


def too_broad(path: Path) -> bool:
    """Folders a grant never covers as a whole: /, its direct children (/etc, /tmp...), the home and its parents."""
    home = Path(os.path.realpath(os.path.expanduser("~")))
    return path == path.parent or path.parent == Path(path.anchor) or path == home or home.is_relative_to(path)


def sensitive_target(path: Path) -> bool:
    """Paths no grant covers (always asked): hidden entries of the home (~/.ssh, ~/.bashrc, ~/.config...) and names of secrets."""
    from engine.tools.files.files import SENSITIVE_NAME_PATTERN

    home = Path(os.path.realpath(os.path.expanduser("~")))
    if path != home and path.is_relative_to(home) and path.relative_to(home).parts[0].startswith("."):
        return True
    return bool(SENSITIVE_NAME_PATTERN.search(path.name))


def grant_targets(category: str, targets: list[str]) -> list[str]:
    """
    What a grant made of these targets covers (files -> their folder). A grant never widens to the home, / or a
    system folder: a file there is granted alone.
    """
    result = []
    for target in targets:
        value = normalize_target(category, target)
        if category in PATH_CATEGORIES and value:
            path = Path(value)
            if not path.is_dir() and not too_broad(path.parent):
                path = path.parent
            value = str(path)
        if value and value not in result:
            result.append(value)
    return result


def _covers(category: str, granted: list[str], target: str) -> bool:
    value = normalize_target(category, target)
    if category in PATH_CATEGORIES and value and sensitive_target(Path(value)):
        return False                                   # secrets and the home's dot-files: asked every time
    for item in granted:
        if item == value or (item == "*" and category not in EXACT_CATEGORIES):
            return True
        if category in PATH_CATEGORIES:
            try:
                if not too_broad(Path(item)) and Path(value).is_relative_to(Path(item)):
                    return True
            except ValueError:
                continue
    return False


@dataclass
class Grant:
    id: str
    kind: str
    categories: dict[str, list[str]]
    user_id: str | None = None
    conversation_id: str | None = None
    project_key: str | None = None
    label: str = ""
    created_at: float = field(default_factory=time.time)
    expires_at: float | None = None
    turn: int = 0
    command_key: str = ""

    def expired(self, now: float | None = None) -> bool:
        return self.expires_at is not None and (now or time.time()) >= self.expires_at

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "kind": self.kind, "categories": self.categories, "conversation_id": self.conversation_id,
                "project_key": self.project_key, "label": self.label, "created_at": self.created_at,
                "expires_at": self.expires_at}


class GrantStore:
    """Grants in memory (command, turn) and in the database (hour, project)."""

    def __init__(self, database: "Database | None" = None):
        self._db: "Database | None" = None
        self._memory: dict[str, Grant] = {}
        self._turns: dict[str, int] = {}
        self._lock = threading.RLock()
        self._last_cleanup = 0.0                  # time.time() of the last deletion of the expired rows
        if database is not None:
            self.attach_database(database)

    def attach_database(self, database: "Database") -> None:
        with database.transaction() as conn:
            conn.executescript(SCHEMA)
        self._db = database

    def _write(self, sql: str, params: tuple) -> int:
        """One statement; the table is created again when a restored backup lacks it."""
        assert self._db is not None
        for attempt in (0, 1):
            try:
                with self._db.transaction() as conn:
                    return conn.execute(sql, params).rowcount
            except sqlite3.OperationalError:
                if attempt:
                    raise
                with self._db.transaction() as conn:
                    conn.executescript(SCHEMA)
        return 0

    # ---------------------------------------------------------------- turns
    def begin_turn(self, conversation_id: str) -> int:
        """A new turn of the chat: its command and turn grants end."""
        with self._lock:
            self._turns[conversation_id] = self._turns.get(conversation_id, 0) + 1
            for grant_id, grant in list(self._memory.items()):
                if grant.conversation_id == conversation_id:
                    del self._memory[grant_id]
            return self._turns[conversation_id]

    def end_turn_grants(self, conversation_id: str) -> int:
        """The chat's "this command" / "this turn" grants end now, its turn going on ("Stop everything of mine" on a
        run of the chat); how many ended. The hour and project grants stay (Settings lists them, with Revoke)."""
        with self._lock:
            ended = [grant_id for grant_id, grant in self._memory.items() if grant.conversation_id == conversation_id
                     and grant.kind in (KIND_COMMAND, KIND_TURN)]
            for grant_id in ended:
                del self._memory[grant_id]
        return len(ended)

    def current_turn(self, conversation_id: str) -> int:
        return self._turns.get(conversation_id, 0)

    # ---------------------------------------------------------------- storage
    def add(self, kind: str, categories: dict[str, list[str]], *, user_id: str | None, conversation_id: str | None,
            project_key: str | None = None, label: str = "", command_key: str = "", project_days: float | None = None) -> Grant:
        if kind not in KINDS:
            raise ValueError(f"invalid grant kind: {kind}")
        covered = {category: grant_targets(category, targets) or ["*"] for category, targets in categories.items()}
        now = time.time()
        expires = None
        if kind == KIND_HOUR:
            expires = now + HOUR_S
        elif kind == KIND_PROJECT:
            expires = now + float(project_days or DEFAULT_PROJECT_DAYS) * 86400
        grant = Grant(new_id(), kind, covered, user_id, conversation_id, project_key if kind == KIND_PROJECT else None,
                      label[:300], now, expires, self.current_turn(conversation_id or ""), command_key)
        if kind in (KIND_COMMAND, KIND_TURN) or self._db is None:
            with self._lock:
                self._memory[grant.id] = grant
            return grant
        self._drop_expired(now, force=True)
        self._write("INSERT INTO permission_grants (id, user_id, conversation_id, project_key, kind, categories, label, "
                    "created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (grant.id, user_id, conversation_id if kind == KIND_HOUR else None, grant.project_key, kind,
                     json.dumps(covered), grant.label, now, expires))
        return grant

    def _drop_expired(self, now: float, force: bool = False) -> None:
        """
        Deletes the expired rows, at most once every EXPIRED_CLEANUP_S (or at once with force, on a write): the
        reads already leave them out, so the permission checks of every call need no write of their own.
        """
        if not force and now - self._last_cleanup < EXPIRED_CLEANUP_S:
            return
        self._last_cleanup = now
        try:
            self._write("DELETE FROM permission_grants WHERE expires_at IS NOT NULL AND expires_at <= ?", (now,))
        except sqlite3.Error as exc:                  # housekeeping: never blocks a permission check
            logger.warning("Expired permission grants not deleted: %s", exc)

    def _stored(self, user_id: str | None) -> list[Grant]:
        if self._db is None:
            return []
        now = time.time()
        self._drop_expired(now)
        sql = ("SELECT * FROM permission_grants WHERE user_id IS ? AND (expires_at IS NULL OR expires_at > ?) "
               "ORDER BY created_at")
        try:
            rows = self._db.query(sql, (user_id, now))
        except sqlite3.OperationalError:              # a restored backup without the table: created again
            with self._db.transaction() as conn:
                conn.executescript(SCHEMA)
            rows = self._db.query(sql, (user_id, now))
        grants = []
        for row in rows:
            try:
                categories = json.loads(row["categories"] or "{}")
            except ValueError:
                categories = {}
            grants.append(Grant(row["id"], row["kind"], categories, row["user_id"], row["conversation_id"],
                                row["project_key"], row["label"] or "", row["created_at"], row["expires_at"]))
        return grants

    def active(self, user_id: str | None, conversation_id: str | None = None) -> list[Grant]:
        """Active grants of the user (memory ones only of the current turn of their chat)."""
        now = time.time()
        with self._lock:
            memory = [g for g in self._memory.values() if g.user_id == user_id and not g.expired(now)
                      and g.turn == self.current_turn(g.conversation_id or "")]
        if conversation_id is not None:
            memory = [g for g in memory if g.conversation_id == conversation_id]
        return memory + self._stored(user_id)

    def revoke(self, grant_id: str, user_id: str | None) -> bool:
        with self._lock:
            grant = self._memory.get(grant_id)
            if grant is not None and grant.user_id == user_id:
                del self._memory[grant_id]
                return True
        if self._db is None:
            return False
        return self._write("DELETE FROM permission_grants WHERE id = ? AND user_id IS ?", (grant_id, user_id)) > 0

    # ---------------------------------------------------------------- coverage
    def applicable(self, user_id: str | None, conversation_id: str, project_key: str | None,
                   command_key: str = "") -> list[Grant]:
        result = []
        for grant in self.active(user_id):
            if grant.kind == KIND_COMMAND and (grant.conversation_id != conversation_id or grant.command_key != command_key):
                continue
            if grant.kind in (KIND_TURN, KIND_HOUR) and grant.conversation_id != conversation_id:
                continue
            if grant.kind == KIND_PROJECT and (not project_key or grant.project_key != project_key):
                continue
            result.append(grant)
        return result

    def uncovered(self, categories: dict[str, list[str]], *, user_id: str | None, conversation_id: str,
                  project_key: str | None, command_key: str = "") -> dict[str, list[str]]:
        """The categories/targets of an impact that no active grant covers."""
        if not categories:
            return {}
        grants = self.applicable(user_id, conversation_id, project_key, command_key)
        missing: dict[str, list[str]] = {}
        for category, targets in categories.items():
            for target in targets or ["*"]:
                if not any(_covers(category, grant.categories.get(category, []), target) for grant in grants):
                    missing.setdefault(category, []).append(target)
        return missing
