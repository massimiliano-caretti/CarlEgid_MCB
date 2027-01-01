"""
The subtask experience store (RSN-8): table subtask_experiences of the engine's database, created here additively
(CREATE IF NOT EXISTS), as the Workflow Examples' table (engine/agents/tool_choice/workflow_examples.py
WorkflowExampleStore): one row per versioned entry, JSON columns, bounded, newest first. Unlike a workflow example an
entry belongs to no user and no chat: it is CarlEgid's own, distilled from its own verified lab runs (sources.py).

  add          a candidate (or an entry of any status, the tests); the same id@version again is ignored
  by_status    the entries of one status, newest first (retrieval reads only ACTIVE ones)
  set_status   candidate -> active | retired, with the validation that decided it (promotion.py)
  version      the active set's version: its count and a hash of its keys (the exposure record, RSN-DATA's rows)

Parsed entries are kept by (id, version, updated_at, status): an entry's data never change after its INSERT, so the
turn path does not parse the same JSON at every hard turn.
"""

from __future__ import annotations

import hashlib
import json
import weakref
from collections import OrderedDict
from typing import Any

from engine.agents.reasoning.experience.entry import ACTIVE, CANDIDATE, STATUSES, Experience, validate
from engine.core.ids import utc_now_iso

MAX_ACTIVE = 200                     # read by retrieval at most
MAX_CANDIDATES = 500                 # the oldest candidates beyond it are dropped (never an active entry)
_PARSED: OrderedDict[tuple[str, int, str, str], Experience] = OrderedDict()
MAX_PARSED = 2 * (MAX_ACTIVE + MAX_CANDIDATES)
_ENSURED: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()   # database -> generation its table exists in

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS subtask_experiences (
        id              TEXT NOT NULL,
        version         INTEGER NOT NULL,
        status          TEXT NOT NULL,          -- candidate | active | retired
        category        TEXT NOT NULL,
        data            TEXT NOT NULL,          -- JSON: entry.Experience (intent, principle, signature, sources...)
        validation      TEXT,                   -- JSON: the LAB-2c verdict that promoted or retired it
        created_at      TEXT NOT NULL,
        updated_at      TEXT NOT NULL,
        PRIMARY KEY (id, version)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_subtask_experiences_status ON subtask_experiences(status, updated_at)",
)


def _parsed(row) -> Experience:
    key = (row["id"], int(row["version"]), row["updated_at"], row["status"])
    entry = _PARSED.get(key)
    if entry is None:
        entry = _PARSED[key] = Experience.from_dict({**json.loads(row["data"]), "status": row["status"]})
        while len(_PARSED) > MAX_PARSED:
            _PARSED.popitem(last=False)
    else:
        _PARSED.move_to_end(key)
    return entry


class ExperienceStore:
    """Table subtask_experiences (module docstring)."""

    def __init__(self, database):
        self._db = database
        generation = getattr(database, "generation", 0)
        if _ENSURED.get(database) != generation:       # once per database (and restore): no write on every turn
            with self._db.transaction() as conn:
                for statement in SCHEMA:
                    conn.execute(statement)
            _ENSURED[database] = generation

    def add(self, entry: Experience) -> str | None:
        """Stores a valid entry; its key, or None when the same id@version is already there. ValueError when invalid."""
        problems = validate(entry)
        if problems:
            raise ValueError("; ".join(problems))
        now = utc_now_iso()
        data = {k: v for k, v in entry.to_dict().items() if k != "status"}
        with self._db.transaction() as conn:
            done = conn.execute(
                "INSERT OR IGNORE INTO subtask_experiences (id, version, status, category, data, validation, created_at,"
                " updated_at) VALUES (?, ?, ?, ?, ?, NULL, ?, ?)",
                (entry.id, entry.version, entry.status, entry.category, json.dumps(data, ensure_ascii=False), now, now))
            conn.execute("DELETE FROM subtask_experiences WHERE rowid IN (SELECT rowid FROM subtask_experiences "
                         "WHERE status = ? ORDER BY created_at DESC, rowid DESC LIMIT -1 OFFSET ?)",
                         (CANDIDATE, MAX_CANDIDATES))
        return entry.key if done.rowcount else None

    def by_status(self, status: str = ACTIVE, limit: int = MAX_ACTIVE) -> list[Experience]:
        rows = self._db.query("SELECT * FROM subtask_experiences WHERE status = ? ORDER BY updated_at DESC, rowid DESC "
                              "LIMIT ?", (status, limit))
        return [_parsed(row) for row in rows]

    def get(self, key: str) -> Experience | None:
        entry_id, _, version = key.partition("@")
        rows = self._db.query("SELECT * FROM subtask_experiences WHERE id = ? AND version = ?",
                              (entry_id, int(version or 0)))
        return _parsed(rows[0]) if rows else None

    def validation(self, key: str) -> dict[str, Any] | None:
        entry_id, _, version = key.partition("@")
        rows = self._db.query("SELECT validation FROM subtask_experiences WHERE id = ? AND version = ?",
                              (entry_id, int(version or 0)))
        return json.loads(rows[0]["validation"]) if rows and rows[0]["validation"] else None

    def set_status(self, key: str, status: str, validation: dict[str, Any] | None = None) -> bool:
        if status not in STATUSES:
            raise ValueError(f"unknown status {status}")
        entry_id, _, version = key.partition("@")
        with self._db.transaction() as conn:
            done = conn.execute("UPDATE subtask_experiences SET status = ?, validation = COALESCE(?, validation), "
                                "updated_at = ? WHERE id = ? AND version = ?",
                                (status, json.dumps(validation) if validation is not None else None, utc_now_iso(),
                                 entry_id, int(version or 0)))
        return bool(done.rowcount)

    def version(self, entries: list[Experience] | None = None) -> str:
        """The active set's version (count and a hash of the keys)."""
        keys = sorted(e.key for e in (self.by_status(ACTIVE) if entries is None else entries))
        return f"{len(keys)} active {hashlib.sha256(json.dumps(keys).encode()).hexdigest()[:12]}"
