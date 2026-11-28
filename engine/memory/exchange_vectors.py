"""
Cached embedding matrix of the past-chats recall (conversation_exchanges), one per user (I218 P1-6, recall part).

Before, every recall search read every exchange's BLOB, decoded and normalised the whole matrix ON the event loop
(measured: 400 exchanges 15 ms, 2000 71 ms, 5000 205 ms, 20000 450 ms of loop blocked a search). Here the
normalised rows stay in memory keyed by rowid; a search reads only the light columns (which rows are visible now,
their chat's title) and multiplies the rows it admits. The matrix is never stale:

  - the cheap signature of the user's rows (count and sum of rowids, from the user_id index) and the database
    generation (a restore) are checked at every search;
  - the rows this process (re)indexes are marked (`written`): a search reads only them and the rows past the
    cached maximum rowid, and patches the matrix when the signature then adds up; anything else (a deletion, a
    write made elsewhere) is a full rebuild;
  - a write made elsewhere that only changes vectors (the embedding migration) calls invalidate().

Every row is normalised exactly as the old search did (float32, norm + 1e-9), and a search multiplies the same
sub-matrix in the same (rowid) order, so the scores are bit-identical to the old ones.
"""

from __future__ import annotations

import threading
from typing import Any

import numpy as np

from engine.storage.database import Database

_ALL = object()


def _unit_rows(blobs: list[bytes]) -> np.ndarray:
    """float32 rows normalised like the old search: matrix / (norm + 1e-9)."""
    matrix = np.array([np.frombuffer(blob, dtype=np.float32) for blob in blobs])
    matrix /= np.linalg.norm(matrix, axis=1, keepdims=True) + 1e-9
    return matrix


class _Group:
    """The rows of one vector size, in rowid order."""
    __slots__ = ("rowids", "matrix")

    def __init__(self, rowids: np.ndarray, matrix: np.ndarray):
        self.rowids, self.matrix = rowids, matrix


class _Entry:
    __slots__ = ("signature", "groups", "max_rowid")

    def __init__(self, signature: tuple, groups: dict[int, _Group], max_rowid: int):
        self.signature, self.groups, self.max_rowid = signature, groups, max_rowid


def _grouped(rows) -> dict[int, _Group]:
    by_size: dict[int, tuple[list[int], list[bytes]]] = {}
    for row in rows:
        rowids, blobs = by_size.setdefault(len(row[1]) // 4, ([], []))
        rowids.append(row[0])
        blobs.append(row[1])
    return {size: _Group(np.array(rowids, dtype=np.int64), _unit_rows(blobs)) for size, (rowids, blobs) in by_size.items()}


class ExchangeVectors:
    """Normalised exchange embeddings per user; thread-safe (searches build / patch it in a worker thread)."""

    def __init__(self, database: Database):
        self._db = database
        self._entries: dict[Any, _Entry] = {}
        self._written: dict[Any, set[int]] = {}
        self._lock = threading.Lock()
        self._writes = 0

    def invalidate(self, user_id: Any = _ALL) -> None:
        """Drops the matrix of a user (no argument = of every user)."""
        with self._lock:
            self._writes += 1
            if user_id is _ALL:
                self._entries.clear()
                self._written.clear()
            else:
                key = self._key(user_id)
                self._entries.pop(key, None)
                self._written.pop(key, None)

    def written(self, user_id: str | None, rowids: list[int]) -> None:
        """Rows this process inserted or re-embedded (after their commit): the next search reads them again."""
        key = self._key(user_id)
        with self._lock:
            if key in self._entries:
                self._written.setdefault(key, set()).update(rowids)
            else:
                self._writes += 1                       # nothing cached: a build reading meanwhile is not kept

    def _key(self, user_id: str | None) -> Any:
        """A user's rows in the current chat space (storage.chat_spaces: each space its own); the user alone with one
        space."""
        space = getattr(self._db, "space", "")
        return (space, user_id) if isinstance(space, str) and space else user_id

    def _signature(self, user_id: str | None) -> tuple:
        row = self._db.query("SELECT COUNT(*), TOTAL(rowid) FROM conversation_exchanges WHERE user_id IS ?",
                             (user_id,))[0]
        return getattr(self._db, "generation", 0), row[0], row[1]

    def _load(self, user_id: str | None, signature: tuple) -> _Entry:
        rows = self._db.query("SELECT rowid, embedding FROM conversation_exchanges WHERE user_id IS ? ORDER BY rowid",
                              (user_id,))
        return _Entry(signature, _grouped(rows), rows[-1][0] if rows else 0)

    def _patched(self, user_id: str | None, entry: _Entry, signature: tuple, marked: set[int]) -> _Entry | None:
        """The entry with the rows past its maximum and the marked ones read again; None = rebuild."""
        if signature[0] != entry.signature[0]:
            return None
        marked_list = sorted(marked)
        rows = self._db.query(
            "SELECT rowid, embedding FROM conversation_exchanges WHERE user_id IS ? AND (rowid > ? OR rowid IN "
            "(SELECT value FROM json_each(?))) ORDER BY rowid", (user_id, entry.max_rowid, str(marked_list)))
        new = [row for row in rows if row[0] > entry.max_rowid]
        if signature != (signature[0], entry.signature[1] + len(new), entry.signature[2] + sum(row[0] for row in new)):
            return None                                 # a deletion or a write made elsewhere: rebuild
        groups = dict(entry.groups)
        for size, group in _grouped([row for row in rows if row[0] <= entry.max_rowid]).items():
            old = groups.get(size)
            if old is None:
                return None                             # an existing row changed vector size: rebuild
            positions = np.searchsorted(old.rowids, group.rowids)
            if np.any(positions >= len(old.rowids)) or np.any(old.rowids[np.minimum(positions, len(old.rowids) - 1)]
                                                               != group.rowids):
                return None                             # a re-embedded row not in this size's rows: rebuild
            matrix = old.matrix.copy()                  # copy on write: a reader of the old matrix is not disturbed
            matrix[positions] = group.matrix
            groups[size] = _Group(old.rowids, matrix)
        for size, group in _grouped(new).items():
            old = groups.get(size)
            groups[size] = group if old is None else _Group(np.concatenate([old.rowids, group.rowids]),
                                                            np.vstack([old.matrix, group.matrix]))
        return _Entry(signature, groups, max(entry.max_rowid, rows[-1][0] if rows else 0))

    def group(self, user_id: str | None, size: int) -> _Group | None:
        """The current rows of `size` floats of the user (blocking: call it from a worker thread)."""
        signature, key = self._signature(user_id), self._key(user_id)
        with self._lock:
            entry, writes_before = self._entries.get(key), self._writes
            marked = set(self._written.get(key, ()))
        if entry is None or entry.signature != signature or marked:
            fresh = self._patched(user_id, entry, signature, marked) if entry is not None else None
            entry = fresh if fresh is not None else self._load(user_id, signature)
            with self._lock:
                if self._writes == writes_before:       # no invalidation meanwhile: safe to keep
                    self._entries[key] = entry
                    left = self._written.get(key, set()) - marked
                    if left:
                        self._written[key] = left
                    else:
                        self._written.pop(key, None)
        return entry.groups.get(size)
