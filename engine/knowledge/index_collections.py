"""
Collections of the knowledge index ("Home", "Work", "Papers"...): named groups of sources a chat selects, their
members, groups (PC-4.3, index_collection_groups.py) and excluded files (a mixin of KnowledgeIndex); the files found
by name and their chunks in order for the whole-document reading, and the small files of a collection that sends them
whole (FEAT-6, whole_document.py).
"""

from __future__ import annotations

from typing import Any


from engine.core.i18n import msg
from engine.core.ids import new_id, utc_now_iso
from engine.knowledge.index_collection_groups import ACCESS_OWNER_GROUP, GRANTS, CollectionGroupsMixin
from engine.knowledge.text_chunker import OVERLAP_CHARS

# A collection's own limit for its whole small documents (FEAT-6), in characters
MIN_WHOLE_LIMIT, MAX_WHOLE_LIMIT = 500, 100_000


class CollectionsMixin(CollectionGroupsMixin):
    """Collections: named groups of sources, shared with members and groups, with excluded files."""

    # ------------------------------------------------------------------ #
    # Collections ("Home", "Work", "Papers"...): named groups of sources a chat can select
    # ------------------------------------------------------------------ #

    def _collection_rows(self, collection_ids: list[str]) -> dict[str, list[str]]:
        """Source ids of the given collections."""
        if not collection_ids:
            return {}
        marks = ",".join("?" * len(collection_ids))
        sources: dict[str, list[str]] = {}
        for row in self._db.query(f"SELECT collection_id, source_id FROM knowledge_collection_sources WHERE collection_id IN ({marks})",
                                  tuple(collection_ids)):
            sources.setdefault(row["collection_id"], []).append(row["source_id"])
        return sources

    def list_collections(self, user_id: str | None) -> list[dict[str, Any]]:
        """
        The user's own collections (with their members and the number of groups they are shared with) and the ones
        other users shared with them, as a member or through a group (shared_by, access read | write, via_groups),
        within the account's groups' limit (FEAT-19).
        """
        own = [dict(row) for row in self._db.query(
            "SELECT * FROM knowledge_collections WHERE user_id IS ? ORDER BY name COLLATE NOCASE", (user_id,))]
        shared = self.reached_collections(user_id)
        sources = self._collection_rows([c["id"] for c in own + shared])
        groups = self.shared_group_counts([c["id"] for c in own])
        result = [{**row, "source_ids": sources.get(row["id"], []), "members": self.collection_members(row["id"]),
                   "access": ACCESS_OWNER_GROUP, "shared_groups": groups.get(row["id"], 0)} for row in own]
        for row in shared:
            access = self.collection_access(row["id"], user_id, row)
            if access in GRANTS:
                via = [name for name, _ in self._group_levels(row["id"], user_id)]
                result.append({**row, "source_ids": sources.get(row["id"], []), "shared_by": row["user_id"],
                               "access": access, "via_groups": via})
        return result

    def shared_collections(self) -> list[dict[str, Any]]:
        """Every collection shared with at least one other account or group (id, name, user_id): what a group can
        limit."""
        return [dict(row) for row in self._db.query(
            """SELECT c.id, c.name, c.user_id FROM knowledge_collections c
               WHERE EXISTS (SELECT 1 FROM knowledge_collection_members m WHERE m.collection_id = c.id)
                  OR EXISTS (SELECT 1 FROM knowledge_collection_groups g WHERE g.collection_id = c.id)
               ORDER BY c.name COLLATE NOCASE""")]

    def get_collection(self, collection_id: str | None, user_id: str | None) -> dict[str, Any] | None:
        if not collection_id:
            return None
        rows = self._db.query("SELECT * FROM knowledge_collections WHERE id = ? AND user_id IS ?", (collection_id, user_id))
        return dict(rows[0]) if rows else None

    def collection_for_user(self, collection_id: str | None, user_id: str | None) -> dict[str, Any] | None:
        """A collection the user may search: their own, or one shared with them as a member or through one of their
        groups (its user_id is the owner) that the groups of the user do not leave out (collection_gate)."""
        own = self.get_collection(collection_id, user_id)
        if own or not collection_id or user_id is None:
            return own
        row = self.collection_row(collection_id)
        return row if row and self.collection_access(collection_id, user_id, row) in GRANTS else None

    def update_collection(self, collection_id: str, user_id: str | None, **fields: Any) -> dict[str, Any] | None:
        """Description, standing instructions (added to the turns of the chats that select it), preferred model and
        the whole-small-documents switch with its limit in characters (FEAT-6; 0 / None = the global setting). Its
        owner, or an account whose group may write it (PC-4.3)."""
        if not self.writable_collection(collection_id, user_id):
            return None
        allowed: dict[str, Any] = {
            key: (str(value or "").strip()[:4000] if key == "instructions" else str(value or "").strip()[:300])
            for key, value in fields.items() if key in ("description", "instructions", "model")}
        if fields.get("whole_small_documents") is not None:
            allowed["whole_small_documents"] = int(bool(fields["whole_small_documents"]))
        if "whole_document_limit" in fields:
            limit = int(fields["whole_document_limit"] or 0)
            allowed["whole_document_limit"] = min(max(limit, MIN_WHOLE_LIMIT), MAX_WHOLE_LIMIT) if limit > 0 else None
        if allowed:
            assignments = ", ".join(f"{k} = ?" for k in allowed)
            with self._db.transaction() as conn:
                conn.execute(f"UPDATE knowledge_collections SET {assignments} WHERE id = ?", (*allowed.values(), collection_id))
        return next((c for c in self.list_collections(user_id) if c["id"] == collection_id), None)

    def collection_members(self, collection_id: str) -> list[str]:
        return [row["user_id"] for row in self._db.query(
            "SELECT user_id FROM knowledge_collection_members WHERE collection_id = ? ORDER BY added_at", (collection_id,))]

    def add_collection_member(self, collection_id: str, member_id: str, owner_id: str | None) -> bool:
        """Shares the collection with another user of this computer (only the owner can; read-only for the member)."""
        if not member_id or member_id == owner_id or not self.get_collection(collection_id, owner_id):
            return False
        with self._db.transaction() as conn:
            conn.execute("INSERT OR IGNORE INTO knowledge_collection_members (collection_id, user_id, added_at) VALUES (?, ?, ?)",
                         (collection_id, member_id, utc_now_iso()))
        return True

    def remove_collection_member(self, collection_id: str, member_id: str, owner_id: str | None) -> bool:
        if not self.get_collection(collection_id, owner_id):
            return False
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM knowledge_collection_members WHERE collection_id = ? AND user_id = ?", (collection_id, member_id))
        return True

    def find_collection(self, name_or_id: str, user_id: str | None) -> dict[str, Any] | None:
        """A collection of the user by id or by name (case-insensitive)."""
        value = (name_or_id or "").strip()
        if not value:
            return None
        rows = self._db.query("SELECT * FROM knowledge_collections WHERE user_id IS ? AND (id = ? OR name = ? COLLATE NOCASE)",
                              (user_id, value, value))
        return dict(rows[0]) if rows else None

    def create_collection(self, name: str, user_id: str | None) -> dict[str, Any]:
        name = " ".join((name or "").split())[:60]
        if not name:
            raise ValueError(msg("The collection needs a name"))
        if self.find_collection(name, user_id):
            raise ValueError(msg("A collection with this name already exists: {name}", name=name))
        collection_id = new_id()
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO knowledge_collections (id, user_id, name, created_at) VALUES (?, ?, ?, ?)",
                         (collection_id, user_id, name, utc_now_iso()))
        return {**self.get_collection(collection_id, user_id), "source_ids": [], "members": [],
                "access": ACCESS_OWNER_GROUP, "shared_groups": 0}

    def rename_collection(self, collection_id: str, name: str, user_id: str | None) -> dict[str, Any] | None:
        """Its owner, or an account whose group may write it (the name stays unique among its owner's collections)."""
        name = " ".join((name or "").split())[:60]
        row = self.writable_collection(collection_id, user_id)
        if not row:
            return None
        if not name:
            raise ValueError(msg("The collection needs a name"))
        other = self.find_collection(name, row["user_id"])
        if other and other["id"] != collection_id:
            raise ValueError(msg("A collection with this name already exists: {name}", name=name))
        with self._db.transaction() as conn:
            conn.execute("UPDATE knowledge_collections SET name = ? WHERE id = ?", (name, collection_id))
        return self.collection_row(collection_id)

    def delete_collection(self, collection_id: str, user_id: str | None) -> bool:
        """Deletes the group only: its folders stay indexed (chats that selected it search all documents again)."""
        if not self.get_collection(collection_id, user_id):
            return False
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM knowledge_collection_sources WHERE collection_id = ?", (collection_id,))
            conn.execute("DELETE FROM knowledge_collection_members WHERE collection_id = ?", (collection_id,))
            conn.execute("DELETE FROM knowledge_collection_exclusions WHERE collection_id = ?", (collection_id,))
            conn.execute("DELETE FROM knowledge_collection_groups WHERE collection_id = ?", (collection_id,))
            conn.execute("DELETE FROM knowledge_collections WHERE id = ?", (collection_id,))
        return True

    def set_collection_sources(self, collection_id: str, source_ids: list[str], user_id: str | None) -> dict | None:
        """The folders of a collection (only its owner's folders are accepted), set by its owner or by an account
        whose group may write it (PC-4.3)."""
        row = self.writable_collection(collection_id, user_id)
        if not row:
            return None
        owner = row["user_id"]
        own = {s["id"] for s in self._db.query("SELECT id FROM knowledge_sources WHERE user_id IS ?", (owner,))}
        wanted = [sid for sid in dict.fromkeys(source_ids or []) if sid in own]
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM knowledge_collection_sources WHERE collection_id = ?", (collection_id,))
            conn.executemany("INSERT INTO knowledge_collection_sources (collection_id, source_id) VALUES (?, ?)",
                             [(collection_id, sid) for sid in wanted])
        return next((c for c in self.list_collections(user_id) if c["id"] == collection_id), None)

    def collection_exclusions(self, collection_id: str | None) -> set[str]:
        """
        Paths of the files left out of a shared collection: hidden from its MEMBERS only (never searched or opened
        through it); the owner's own chats that use the collection keep seeing them (search(owner_view=True)).
        """
        if not collection_id:
            return set()
        return {row["path"] for row in self._db.query(
            "SELECT path FROM knowledge_collection_exclusions WHERE collection_id = ?", (collection_id,))}

    def set_collection_exclusions(self, collection_id: str, paths: list[str], user_id: str | None) -> set[str] | None:
        """The files left out of a collection of the user (only indexed files of its folders are accepted)."""
        if not self.get_collection(collection_id, user_id):
            return None
        indexed = {row["path"] for row in self._db.query(
            """SELECT f.path FROM knowledge_files f JOIN knowledge_collection_sources cs ON cs.source_id = f.source_id
               WHERE cs.collection_id = ?""", (collection_id,))}
        wanted = [path for path in dict.fromkeys(paths or []) if path in indexed]
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM knowledge_collection_exclusions WHERE collection_id = ?", (collection_id,))
            conn.executemany("INSERT INTO knowledge_collection_exclusions (collection_id, path) VALUES (?, ?)",
                             [(collection_id, path) for path in wanted])
        return set(wanted)

    def collection_texts(self, collection_id: str, user_id: str | None) -> list[tuple[str, str]] | None:
        """(file path, chunk text) of every indexed chunk of a collection of the user (sensitive-data check)."""
        if not self.get_collection(collection_id, user_id):
            return None
        return [(row["path"], row["text"]) for row in self._db.query(
            """SELECT f.path, c.text FROM knowledge_chunks c JOIN knowledge_files f ON f.id = c.file_id
               JOIN knowledge_collection_sources cs ON cs.source_id = c.source_id
               WHERE cs.collection_id = ? ORDER BY f.path, c.chunk_index""", (collection_id,))]

    def collection_source_ids(self, collection_id: str | None, user_id: str | None) -> set[str] | None:
        """Source ids of a collection of the user, own or shared (None = none selected, or it no longer exists: all)."""
        if not collection_id or not self.collection_for_user(collection_id, user_id):
            return None
        return {r["source_id"] for r in self._db.query(
            "SELECT source_id FROM knowledge_collection_sources WHERE collection_id = ?", (collection_id,))}

    def files_named(self, user_id: str | None, text: str, source_ids: set[str] | None, limit: int = 200) -> list[dict]:
        """The user's indexed files whose path contains `text` (in `source_ids` when given), shortest path first."""
        pattern = "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        sql = ("SELECT f.id, f.path, f.size, f.source_id FROM knowledge_files f JOIN knowledge_sources s ON s.id = "
               "f.source_id WHERE s.user_id IS ? AND f.path LIKE ? ESCAPE '\\'")
        params: list[Any] = [user_id, pattern]
        if source_ids is not None:
            sql += f" AND f.source_id IN ({','.join('?' * len(source_ids))})"
            params += sorted(source_ids)
        return [dict(row) for row in self._db.query(sql + " ORDER BY length(f.path), f.path LIMIT ?",
                                                    (*params, limit))]

    def small_files(self, source_ids: set[str], max_chars: int, limit: int, paths: set[str] | None = None) -> list[dict]:
        """
        {id, path, chunks, chars} of the indexed files of `source_ids` (only `paths` when given) whose text can be at
        most `max_chars` long once the chunker's overlap is removed (a bound from the chunk lengths: the caller checks
        the joined text), shortest first: the candidates of the whole small documents (FEAT-6). One query; it reads
        every chunk of the scope (whole_document.small_documents keeps its result until the folders change).
        """
        if not source_ids or max_chars <= 0 or (paths is not None and not paths):
            return []
        marks = ",".join("?" * len(source_ids))
        only = f" AND f.path IN ({','.join('?' * len(paths))})" if paths else ""
        return [dict(row) for row in self._db.query(
            f"""SELECT f.id, f.path, COUNT(*) AS chunks, SUM(length(c.text)) AS chars FROM knowledge_files f
                JOIN knowledge_chunks c ON c.file_id = f.id WHERE f.source_id IN ({marks}){only} GROUP BY f.id
                HAVING SUM(length(c.text)) - (COUNT(*) - 1) * ? <= ? ORDER BY chars, f.path LIMIT ?""",
            (*sorted(source_ids), *sorted(paths or ()), OVERLAP_CHARS, max_chars, limit))]

    def files_signature(self, source_ids: set[str]) -> tuple:
        """What changes whenever a file of these folders is indexed, re-indexed or removed (a cache key; one row)."""
        if not source_ids:
            return ()
        marks = ",".join("?" * len(source_ids))
        row = self._db.query(f"SELECT COUNT(*), MAX(indexed_at), SUM(size), SUM(mtime) FROM knowledge_files "
                             f"WHERE source_id IN ({marks})", tuple(sorted(source_ids)))[0]
        return tuple(row)

    def file_chunk_texts(self, file_id: str) -> list[str]:
        """The texts of one file's chunks, in order (FEAT-6 whole-document reading)."""
        return [row["text"] for row in self._db.query(
            "SELECT text FROM knowledge_chunks WHERE file_id = ? ORDER BY chunk_index", (file_id,))]
