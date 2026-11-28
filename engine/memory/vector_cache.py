"""
Cached embedding matrix of a table with JSON vectors (memories, skills), one per user.

The vectors stay stored as JSON TEXT (format unchanged); parsing them and computing the
cosine in pure Python at every search was the slow part. Here they are parsed once into a
normalised numpy matrix, so a search is a single matrix-vector product.

The cache of a user is rebuilt when:
  - the owner (LongTermMemory / SkillLibrary) calls invalidate() after one of its writes;
  - the cheap signature of the user's rows (count and sum of rowids, read from the user_id
    index) changes, which catches inserts and deletes made by other code (account cleanup);
  - the database is restored (Database.generation).
Writes made elsewhere that only change vectors (the embedding migration) call invalidate().

I218 P1-6: the owner's own writes patch the cached matrix instead of dropping it (appended / replaced / removed: a
new memory after a turn no longer costs the next search a full rebuild, 218 ms at 2000 rows, 1.2 s at 10000,
measured), each checked against the expected signature (any other change meanwhile: a plain rebuild), so the matrix
is always the one a rebuild would read; a cold rebuild from async code runs in a worker thread (scores_async).
"""

from __future__ import annotations

import asyncio
import threading
from typing import Any

import numpy as np
from pydantic_core import from_json

from engine.storage.database import Database

_ALL = object()


class _Entry:
    __slots__ = ("signature", "ids", "rowids", "matrix", "dimension")

    def __init__(self, signature: tuple, ids: list[str], matrix: np.ndarray | None, dimension: int | None,
                 rowids: list[int] | None = None):
        self.signature, self.ids, self.matrix, self.dimension = signature, ids, matrix, dimension
        self.rowids = rowids or []


def _normalised(vectors) -> np.ndarray:
    """Unit rows (zero rows stay zero): the one normalisation of a rebuild and of a patched row, bit for bit."""
    matrix = np.asarray(vectors, dtype=np.float64)
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    return np.divide(matrix, norms, out=np.zeros_like(matrix), where=norms > 0)


def _unit(vector: list[float]) -> np.ndarray:
    return _normalised([vector])[0]


class EmbeddingMatrixCache:
    """Normalised embedding matrix per user of `table` (a trusted constant: "memories" or "skills")."""

    def __init__(self, database: Database, table: str):
        self._db = database
        self._table = table
        self._entries: dict[Any, _Entry] = {}
        self._lock = threading.Lock()
        self._writes = 0

    def invalidate(self, user_id: Any = _ALL) -> None:
        """Drops the matrix of a user (no argument = of every user)."""
        with self._lock:
            self._writes += 1
            if user_id is _ALL:
                self._entries.clear()
            else:
                self._entries.pop(self._key(user_id), None)

    def _key(self, user_id: str | None) -> Any:
        """A user's rows in the current chat space (storage.chat_spaces: each space its own); the user alone with one
        space."""
        space = getattr(self._db, "space", "")
        return (space, user_id) if isinstance(space, str) and space else user_id

    def _signature(self, user_id: str | None) -> tuple:
        row = self._db.query(f"SELECT COUNT(*), TOTAL(rowid) FROM {self._table} WHERE user_id IS ?", (user_id,))[0]
        return getattr(self._db, "generation", 0), row[0], row[1]

    def _load(self, user_id: str | None, signature: tuple) -> _Entry:
        rows = self._db.query(f"SELECT rowid, id, embedding FROM {self._table} WHERE embedding IS NOT NULL "
                              "AND user_id IS ? ORDER BY rowid", (user_id,))
        ids, rowids = [row["id"] for row in rows], [row["rowid"] for row in rows]
        # pydantic-core's JSON reader: the same doubles as json.loads (correctly rounded), ~3.7x faster (I217 M1 b)
        vectors = [from_json(row["embedding"]) for row in rows]
        dimensions = {len(v) for v in vectors}
        if len(dimensions) != 1:
            # No rows, or vectors of different models mixed (during a migration): no fast path
            return _Entry(signature, ids, None, None)
        matrix = _normalised(vectors)
        return _Entry(signature, ids, matrix, matrix.shape[1], rowids)

    def _cached(self, user_id: str | None) -> tuple[_Entry | None, tuple, int]:
        signature = self._signature(user_id)
        with self._lock:
            entry = self._entries.get(self._key(user_id))
            return (entry if entry is not None and entry.signature == signature else None), signature, self._writes

    def _entry(self, user_id: str | None) -> _Entry:
        entry, signature, writes_before = self._cached(user_id)
        if entry is not None:
            return entry
        return self._build(user_id, signature, writes_before)

    def _build(self, user_id: str | None, signature: tuple, writes_before: int) -> _Entry:
        entry = self._load(user_id, signature)
        with self._lock:
            if self._writes == writes_before:       # no write happened while reading: safe to keep
                self._entries[self._key(user_id)] = entry
        return entry

    # -- the owner's own writes: the cached matrix patched, never stale (I218 P1-6) ------------------------------ #

    def _patch(self, user_id: str | None, expected: Any, change) -> None:
        """
        Applies `change(entry) -> entry | None` to the cached matrix when the table now has exactly the signature
        `expected(old signature)` (no other write meanwhile); otherwise (or None) the matrix is dropped and rebuilt
        at the next search, as before. Nothing cached: nothing to do (the next search builds it).
        """
        with self._lock:
            entry = self._entries.get(self._key(user_id))
            self._writes += 1                           # a rebuild reading before this write is not kept
        if entry is None:
            return
        signature = self._signature(user_id)
        patched = change(entry) if signature == expected(entry.signature) else None
        with self._lock:
            if self._entries.get(self._key(user_id)) is not entry:
                return                                  # changed meanwhile: the signature check of the next search decides
            if patched is None:
                self._entries.pop(self._key(user_id), None)
            else:
                patched.signature = signature
                self._entries[self._key(user_id)] = patched

    def appended(self, user_id: str | None, row_id: str, rowid: int, vector: list[float] | None) -> None:
        """A row was inserted (vector None: a row without embedding, only the signature moves)."""
        def change(entry: _Entry) -> _Entry | None:
            if vector is None:
                return _Entry(entry.signature, entry.ids, entry.matrix, entry.dimension, entry.rowids)
            if entry.matrix is None or len(vector) != entry.dimension or (entry.rowids and rowid <= entry.rowids[-1]):
                return None                             # no matrix yet, another size, or not the last row: rebuild
            return _Entry(entry.signature, entry.ids + [row_id], np.vstack([entry.matrix, _unit(vector)]),
                          entry.dimension, entry.rowids + [rowid])
        self._patch(user_id, lambda old: (old[0], old[1] + 1, old[2] + rowid), change)

    def replaced(self, user_id: str | None, row_id: str, vector: list[float]) -> None:
        """The vector of an existing row changed (same rowid: same order)."""
        def change(entry: _Entry) -> _Entry | None:
            if entry.matrix is None or len(vector) != entry.dimension or row_id not in entry.ids:
                return None
            matrix = entry.matrix.copy()                # copy on write: a reader of the old matrix is never disturbed
            matrix[entry.ids.index(row_id)] = _unit(vector)
            return _Entry(entry.signature, entry.ids, matrix, entry.dimension, entry.rowids)
        self._patch(user_id, lambda old: old, change)

    def removed(self, user_id: str | None, rows: list[tuple[str, int]]) -> None:
        """Rows [(id, rowid)] were deleted."""
        gone = {row_id for row_id, _ in rows}

        def change(entry: _Entry) -> _Entry | None:
            keep = [index for index, row_id in enumerate(entry.ids) if row_id not in gone]
            if entry.matrix is None or not keep:
                return None
            return _Entry(entry.signature, [entry.ids[i] for i in keep], entry.matrix[keep], entry.dimension,
                          [entry.rowids[i] for i in keep])
        self._patch(user_id, lambda old: (old[0], old[1] - len(rows), old[2] - sum(rowid for _, rowid in rows)), change)

    # -- searching ------------------------------------------------------------------------------------------------ #

    async def scores_async(self, user_id: str | None, query: list[float]) -> list[tuple[str, float]] | None:
        """scores() for async code: a cold rebuild (seconds at 10k rows) runs in a worker thread, never on the loop."""
        entry, signature, writes_before = self._cached(user_id)
        if entry is None:
            entry = await asyncio.to_thread(self._build, user_id, signature, writes_before)
        return self._scored(entry, query)

    def scores(self, user_id: str | None, query: list[float]) -> list[tuple[str, float]] | None:
        """
        (id, cosine similarity) of every row of the user with a vector, in rowid order.
        None when the fast path does not apply (no rows, mixed or different vector sizes): use the slow one.
        """
        return self._scored(self._entry(user_id), query)

    @staticmethod
    def _scored(entry: _Entry, query: list[float]) -> list[tuple[str, float]] | None:
        if entry.matrix is None or len(query) != entry.dimension:
            return None
        vector = np.asarray(query, dtype=np.float64)
        norm = float(np.linalg.norm(vector))
        if norm == 0.0:
            return [(memory_id, 0.0) for memory_id in entry.ids]
        return list(zip(entry.ids, (entry.matrix @ (vector / norm)).tolist()))
