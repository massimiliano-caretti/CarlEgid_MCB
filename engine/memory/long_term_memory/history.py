"""
The history of the long-term memories (P32): every change of a memory keeps a version, with who or what made it.

One row of `memory_versions` (engine/storage/schema.py) per change: the whole memory as it was AFTER the change (for a
deletion: as it was before it), the action, the actor and a short detail. The row is written in the same transaction
as the change itself (LongTermMemory), so no change is ever left without its version. A memory written before this
history existed gets a first "earlier" version (its state then) at its first change, so that state can be compared
and restored too. A change that leaves every kept field as it was (a confirm of a confirmed memory, the same text
saved again) adds no version.

Purely additive bookkeeping: nothing of it reaches a prompt. Restoring a version is the user's explicit action
(LongTermMemory.restore) and is itself a version ("restored", "from version N"). The history is bounded: the newest
MAX_VERSIONS_PER_MEMORY versions of each memory, and the histories of the newest MAX_DELETED_KEPT deleted memories of
each user; what a bound drops is logged. Deleting an account deletes its history (account_cleanup.PERSONAL_TABLES).
"""

from __future__ import annotations

import difflib
import logging
import re
import sqlite3
from typing import Any

from engine.core.ids import utc_now_iso

logger = logging.getLogger("engine.memory.long_term_memory.history")

# Who / what changed a memory (the `actor` column; the interface translates them)
ACTOR_USER = "user"                    # the user, in the memory panel (or the Undo of a "Learned" notice)
ACTOR_REMEMBER_TOOL = "remember_tool"  # the model's remember / forget tools, during a chat
ACTOR_PHOTO_TOOL = "photo_tool"        # "remember where I put this" with a photo
ACTOR_EXTRACTOR = "extractor"          # learned from a conversation after the turn (memory_extractor.py)
ACTOR_CORRECTION = "correction"        # a rule learned from a correction of the user (correction_learner/)
ACTOR_PROPOSAL = "proposal"            # a proposed rule the user saved (correction_learner/proposals.py)
ACTOR_RATING = "rating"                # the comment of a thumbs-down on an answer (routes/chat/chat.py)
ACTOR_EARLIER = "earlier"              # the memory as it was before its history began
ACTOR_ENGINE = "engine"                # any other writer (a script, a migration)
ACTORS = (ACTOR_USER, ACTOR_REMEMBER_TOOL, ACTOR_PHOTO_TOOL, ACTOR_EXTRACTOR, ACTOR_CORRECTION, ACTOR_PROPOSAL,
          ACTOR_RATING, ACTOR_EARLIER, ACTOR_ENGINE)

# What the change was (the `action` column)
ACTIONS = ("earlier", "created", "updated", "merged", "edited", "confirmed", "kept", "reverted", "deleted",
           "forgotten", "restored")
DELETING_ACTIONS = ("deleted", "forgotten")

# The fields a version keeps (and compares): what the user sees of a memory. Not the embedding (recomputed from the
# text on a restore) nor the use counts (a search is not a change). Each version also keeps the memory's origin
# (SR26-31; NULL in the versions of before), restored with it but never compared: an edit keeps the origin. EV-4: the
# day a fact holds until is a field (NULL in the versions of before main migration step 41); the day it was stated
# (as_of) is kept like the origin, restored with it but never compared (saying a fact again is no new version)
FIELDS = ("name", "type", "description", "content", "why", "scope", "review_at", "confirmed", "valid_until")

# Storage bound: a memory edited every day for a month keeps a month of versions; beyond, the oldest go. A memory is
# a few hundred characters, so the worst case of a user is about MAX_VERSIONS_PER_MEMORY x (memories + deleted kept)
# rows of that size (a few MB), never an unbounded log
MAX_VERSIONS_PER_MEMORY = 30
# Deleted memories whose history is kept (so they can be restored), per user: the newest deletions
MAX_DELETED_KEPT = 200
# The deleted memories listed at once in the panel
DELETED_LIST_LIMIT = 50
# Above this many words a comparison is not computed word by word (the two texts are shown whole)
MAX_DIFF_TOKENS = 20000
_TOKEN = re.compile(r"\s+|\w+|[^\w\s]")


# --------------------------------------------------------------------------- #
# Writing (inside the caller's transaction)
# --------------------------------------------------------------------------- #

def _last(conn: sqlite3.Connection, memory_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM memory_versions WHERE memory_id = ? ORDER BY version DESC LIMIT 1",
                        (memory_id,)).fetchone()


def _same(version: sqlite3.Row, row: sqlite3.Row) -> bool:
    return all(version[field] == row[field] for field in FIELDS)


def record(conn: sqlite3.Connection, memory_id: str, action: str, actor: str, detail: str | None = None,
           always: bool = False, at: str | None = None) -> int | None:
    """
    A version of the memory as it is now in `memories` (read in the same transaction). None when the memory does not
    exist or nothing kept changed since the last version (always=True: a deletion or a restore is recorded anyway).
    """
    row = conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
    if row is None:
        return None
    last = _last(conn, memory_id)
    if last is not None and not always and _same(last, row):
        return None
    version = (last["version"] if last is not None else 0) + 1
    conn.execute(
        f"""INSERT INTO memory_versions (memory_id, version, user_id, action, actor, detail, {", ".join(FIELDS)},
                                         source_conversation_id, origin, as_of, created_at)
            VALUES (?, ?, ?, ?, ?, ?, {", ".join("?" for _ in FIELDS)}, ?, ?, ?, ?)""",
        (memory_id, version, row["user_id"], action, actor, (detail or None) and str(detail)[:200],
         *(row[field] for field in FIELDS), row["source_conversation_id"], row["origin"], row["as_of"],
         at or utc_now_iso()))
    _prune(conn, memory_id, version)
    return version


def ensure_earlier(conn: sqlite3.Connection, memory_id: str) -> None:
    """Before the first change of a memory written before its history began: its state then, as version 1."""
    if conn.execute("SELECT 1 FROM memory_versions WHERE memory_id = ? LIMIT 1", (memory_id,)).fetchone():
        return
    row = conn.execute("SELECT updated_at FROM memories WHERE id = ?", (memory_id,)).fetchone()
    if row is not None:
        record(conn, memory_id, "earlier", ACTOR_EARLIER, always=True, at=row["updated_at"])


def _prune(conn: sqlite3.Connection, memory_id: str, newest: int) -> None:
    dropped = conn.execute("DELETE FROM memory_versions WHERE memory_id = ? AND version <= ?",
                           (memory_id, newest - MAX_VERSIONS_PER_MEMORY)).rowcount
    if dropped:
        logger.info("Memory history %s: %d oldest versions dropped (kept the newest %d)", memory_id, dropped,
                    MAX_VERSIONS_PER_MEMORY)


def prune_deleted(conn: sqlite3.Connection, user_id: str | None) -> None:
    """Only the histories of the user's newest MAX_DELETED_KEPT deleted memories are kept."""
    stale = [row[0] for row in conn.execute(
        """SELECT memory_id FROM memory_versions v WHERE user_id IS ?
               AND NOT EXISTS (SELECT 1 FROM memories m WHERE m.id = v.memory_id)
           GROUP BY memory_id ORDER BY max(created_at) DESC, max(rowid) DESC LIMIT -1 OFFSET ?""",
        (user_id, MAX_DELETED_KEPT))]
    if stale:
        conn.executemany("DELETE FROM memory_versions WHERE memory_id = ?", [(memory_id,) for memory_id in stale])
        logger.info("Memory history: the histories of %d deleted memories dropped (kept the newest %d)", len(stale),
                    MAX_DELETED_KEPT)


# --------------------------------------------------------------------------- #
# Reading (the user's own memories only)
# --------------------------------------------------------------------------- #

def _version_dict(row: sqlite3.Row) -> dict[str, Any]:
    data = {key: row[key] for key in ("memory_id", "version", "user_id", "action", "actor", "detail", *FIELDS,
                                      "source_conversation_id", "created_at")}
    data["confirmed"] = 1 if data["confirmed"] is None else int(data["confirmed"])
    data["scope"] = data["scope"] or "user"
    data["origin"] = row["origin"] if "origin" in row.keys() else None     # NULL: a version of before (SR26-31)
    data["as_of"] = row["as_of"] if "as_of" in row.keys() else None        # NULL: unknown (EV-4)
    return data


class MemoryHistory:
    """The versions of the memories of one database (the memories' own: the framework's file or the person's)."""

    def __init__(self, database):
        self._db = database

    def versions(self, memory_id: str, user_id: str | None) -> list[dict[str, Any]]:
        """Every kept version of the user's memory, newest first ([] for another user's memory)."""
        rows = self._db.query("SELECT * FROM memory_versions WHERE memory_id = ? AND user_id IS ? ORDER BY version DESC",
                              (memory_id, user_id))
        return [_version_dict(row) for row in rows]

    def version(self, memory_id: str, version: int, user_id: str | None) -> dict[str, Any] | None:
        rows = self._db.query("SELECT * FROM memory_versions WHERE memory_id = ? AND version = ? AND user_id IS ?",
                              (memory_id, int(version), user_id))
        return _version_dict(rows[0]) if rows else None

    def first_at(self, memory_id: str) -> str | None:
        rows = self._db.query("SELECT min(created_at) FROM memory_versions WHERE memory_id = ?", (memory_id,))
        return rows[0][0] if rows else None

    def deleted(self, user_id: str | None, limit: int = DELETED_LIST_LIMIT) -> list[dict[str, Any]]:
        """The user's deleted memories (their last version, the deletion), newest first: they can be restored."""
        rows = self._db.query(
            """SELECT v.* FROM memory_versions v
               WHERE v.user_id IS ? AND v.action IN ('deleted', 'forgotten')
                 AND v.version = (SELECT max(version) FROM memory_versions w WHERE w.memory_id = v.memory_id)
                 AND NOT EXISTS (SELECT 1 FROM memories m WHERE m.id = v.memory_id)
               ORDER BY v.created_at DESC, v.rowid DESC LIMIT ?""", (user_id, int(limit)))
        return [_version_dict(row) for row in rows]

    def compare(self, memory_id: str, older: int, newer: int, user_id: str | None) -> dict[str, Any] | None:
        """Two versions side by side: the fields that differ and the word-by-word changes of the texts."""
        before, after = self.version(memory_id, older, user_id), self.version(memory_id, newer, user_id)
        if before is None or after is None:
            return None
        return {"memory_id": memory_id, "older": before, "newer": after,
                "changed": [field for field in FIELDS if before[field] != after[field]],
                "description": word_diff(before["description"], after["description"]),
                "content": word_diff(before["content"], after["content"])}


def word_diff(before: str | None, after: str | None) -> list[dict[str, str]]:
    """The changes from `before` to `after` as runs of {"op": "equal" | "delete" | "insert", "text"}."""
    old, new = _TOKEN.findall(before or ""), _TOKEN.findall(after or "")
    if len(old) + len(new) > MAX_DIFF_TOKENS:
        return [{"op": "delete", "text": before or ""}, {"op": "insert", "text": after or ""}]
    runs: list[dict[str, str]] = []

    def add(op: str, tokens: list[str]) -> None:
        if not tokens:
            return
        if runs and runs[-1]["op"] == op:
            runs[-1]["text"] += "".join(tokens)
        else:
            runs.append({"op": op, "text": "".join(tokens)})

    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag == "equal":
            add("equal", old[i1:i2])
        else:
            add("delete", old[i1:i2])
            add("insert", new[j1:j2])
    return runs
