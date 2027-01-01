"""
The index's own SQLite store behind the vector-store contract (contract.py): a namespace is a collection of this
index, its records the embedded chunks of the collection's sources (knowledge_collection_sources).

The search is the local search's own dense step (index_search.py): the rows normalised, the vectors of the most common
size only (an older model's are skipped), the scores by one matrix product, the order by dense_order. The chat's
search keeps its cached per-user matrix (unchanged); this class is the same computation per collection, for the copy
between stores, the contract tests and the benchmark.

Writes never touch what the indexer owns: add() fills missing chunks only, creating for records whose source is not
on this computer a source of kind "store" (no folder to walk, never synced, linked to the collection); delete()
removes records of such store sources only (a folder's chunks belong to its next indexing run).
"""

from __future__ import annotations

import asyncio
from collections import Counter
from typing import Iterable

import numpy as np

from engine.core.ids import utc_now_iso
from engine.knowledge.index_model import INDEX_VERSION, SOURCE_STORE, STATUS_READY, _to_blob
from engine.knowledge.index_search import dense_order
from engine.knowledge.vector_stores.contract import (
    DenseResult, Scope, StoreUnavailable, VectorRecord, VectorStore, merge_scores, normalised
)

BATCH = 400                                   # ids per IN (...) list
STORE_PATH = "store://"                       # path of a store source: store://<namespace>/<source id>

_RECORD_SQL = """SELECT c.id, c.source_id, c.file_id, c.chunk_index, c.location, c.header, c.text, c.embedding,
                        f.path, f.title, f.author, f.doc_date FROM knowledge_chunks c
                 JOIN knowledge_files f ON f.id = c.file_id"""


# --------------------------------------------------------------------------- #
# Rows to records
# --------------------------------------------------------------------------- #

def _record(row) -> VectorRecord:
    return VectorRecord(row["id"], row["source_id"], row["file_id"], int(row["chunk_index"]), row["path"],
                        row["location"] or "", row["header"] or "", row["text"] or "", row["title"] or "",
                        row["author"] or "", row["doc_date"] or "",
                        normalised(np.frombuffer(row["embedding"], dtype=np.float32)))


def _batches(items: list, size: int = BATCH) -> Iterable[list]:
    for start in range(0, len(items), size):
        yield items[start:start + size]


class LocalVectorStore(VectorStore):
    """The knowledge index's SQLite file as a vector store (namespace = a collection id of this index)."""

    backend = "local"

    def __init__(self, index):
        self._index = index
        self._db = index._db

    # ------------------------------------------------------------------ #
    # Namespace -> sources
    # ------------------------------------------------------------------ #

    def _collection(self, namespace: str) -> dict:
        rows = self._db.query("SELECT * FROM knowledge_collections WHERE id = ?", (namespace,))
        if not rows:
            raise StoreUnavailable(f"no collection {namespace} in the local index")
        return dict(rows[0])

    def _sources(self, namespace: str) -> list[str]:
        return list(self._source_kinds(namespace))

    def _source_kinds(self, namespace: str) -> dict[str, str]:
        """{source id: kind} of the collection's sources."""
        self._collection(namespace)
        return {row["source_id"]: row["kind"] or "" for row in self._db.query(
            "SELECT cs.source_id, s.kind FROM knowledge_collection_sources cs LEFT JOIN knowledge_sources s "
            "ON s.id = cs.source_id WHERE cs.collection_id = ? ORDER BY cs.source_id", (namespace,))}

    def _check_model(self, model: str) -> None:
        if model and model != self._index._model:
            raise StoreUnavailable(f"the local index holds vectors of {self._index._model}, not {model}")

    def _rows(self, sources: list[str], extra: str = "", params: tuple = ()) -> list:
        if not sources:
            return []
        marks = ",".join("?" * len(sources))
        return self._db.query(f"{_RECORD_SQL} WHERE c.source_id IN ({marks}) AND c.embedding IS NOT NULL{extra}",
                              (*sources, *params))

    # ------------------------------------------------------------------ #
    # Reads
    # ------------------------------------------------------------------ #

    async def count(self, namespace: str) -> int:
        return len(await self.keys(namespace))

    async def keys(self, namespace: str, origin: str | None = None) -> dict[str, str]:
        sources = self._sources(namespace)
        if not sources:
            return {}
        marks = ",".join("?" * len(sources))
        rows = await asyncio.to_thread(self._db.query, f"SELECT id, source_id FROM knowledge_chunks WHERE source_id IN "
                                       f"({marks}) AND embedding IS NOT NULL", tuple(sources))
        return {row["id"]: row["source_id"] for row in rows}

    async def fetch(self, namespace: str, chunk_ids: list[str]) -> list[VectorRecord]:
        sources = self._sources(namespace)
        found: list[VectorRecord] = []
        for batch in _batches(list(chunk_ids)):
            rows = await asyncio.to_thread(self._rows, sources, f" AND c.id IN ({','.join('?' * len(batch))})",
                                           tuple(batch))
            found += [_record(row) for row in rows]
        return found

    async def search(self, namespace: str, model: str, vectors: list[np.ndarray], k: int, scope: Scope = Scope(),
                     score_ids: Iterable[str] = ()) -> DenseResult:
        self._check_model(model)
        # The index's own folders were written here (origin = this computer); copies from a store came from elsewhere
        kept = [s for s, kind in self._source_kinds(namespace).items()
                if scope.admits(s, "" if kind == SOURCE_STORE else scope.origin)]
        if not vectors:
            return DenseResult()
        return await asyncio.to_thread(self._search, kept, vectors, k, set(score_ids))

    def _search(self, scope: list[str], vectors: list[np.ndarray], k: int, score_ids: set[str]) -> DenseResult:
        rows = self._rows(scope)
        if not rows:
            return DenseResult(rankings=[[] for _ in vectors], empty=True)
        size = Counter(len(r["embedding"]) for r in rows).most_common(1)[0][0]
        rows = [r for r in rows if len(r["embedding"]) == size]        # as index_search._build_matrix
        matrix = np.vstack([np.frombuffer(r["embedding"], dtype=np.float32) for r in rows])
        matrix /= np.linalg.norm(matrix, axis=1, keepdims=True) + 1e-9
        ids = [r["id"] for r in rows]
        same = [v for v in vectors if v.shape[0] == matrix.shape[1]]
        block = matrix @ np.stack(same, axis=1) if same else np.zeros((len(ids), 0), dtype=np.float32)
        rankings, column = [], 0
        for vector in vectors:
            if vector.shape[0] != matrix.shape[1]:
                rankings.append([])
                continue
            scores = np.ascontiguousarray(block[:, column])
            column += 1
            rankings.append([(ids[i], float(scores[i])) for i in dense_order(scores, k)])
        extra = {}
        if block.shape[1]:                     # the best score over every query vector (index_search's best_cosine)
            wanted = score_ids | {cid for ranking in rankings for cid, _ in ranking}
            best = block.max(axis=1)
            extra = {cid: float(best[i]) for i, cid in enumerate(ids) if cid in wanted}
        scores_ = merge_scores(rankings, extra)
        wanted = set(scores_)
        rows_ = {r["id"]: _record(r).payload() for r in rows if r["id"] in wanted}
        return DenseResult(rankings=rankings, scores=scores_, rows=rows_)

    async def health(self) -> dict:
        try:
            total = self._db.query("SELECT COUNT(*) AS n FROM knowledge_chunks WHERE embedding IS NOT NULL")[0]["n"]
            return {"backend": self.backend, "ok": True, "detail": "the index's own SQLite file", "records": int(total)}
        except Exception as exc:                          # a closed database: reported, never raised
            return {"backend": self.backend, "ok": False, "detail": f"{type(exc).__name__}: {exc}"}

    # ------------------------------------------------------------------ #
    # Writes (missing chunks only; store sources only)
    # ------------------------------------------------------------------ #

    async def add(self, namespace: str, model: str, records: list[VectorRecord], origin: str = "") -> int:
        self._check_model(model)
        collection = self._collection(namespace)
        return await asyncio.to_thread(self._add, namespace, collection["user_id"], records)

    def _add(self, namespace: str, owner: str | None, records: list[VectorRecord]) -> int:
        known = {row["id"]: row for row in self._db.query("SELECT id, user_id FROM knowledge_sources")}
        new = 0
        with self._db.transaction() as conn:
            for source_id in dict.fromkeys(r.source_id for r in records):
                if source_id not in known:
                    conn.execute("INSERT INTO knowledge_sources (id, user_id, path, status, created_at, kind, sync_enabled) "
                                 "VALUES (?, ?, ?, ?, ?, ?, 0)", (source_id, owner, f"{STORE_PATH}{namespace}/{source_id}",
                                                                 STATUS_READY, utc_now_iso(), SOURCE_STORE))
                elif known[source_id]["user_id"] != owner:
                    raise StoreUnavailable(f"source {source_id} belongs to another account of this computer")
                conn.execute("INSERT OR IGNORE INTO knowledge_collection_sources (collection_id, source_id) VALUES (?, ?)",
                             (namespace, source_id))
            for record in records:
                conn.execute("INSERT OR IGNORE INTO knowledge_files (id, source_id, path, mtime, size, indexed_at, "
                             "index_version, title, author, doc_date) VALUES (?, ?, ?, 0, 0, ?, ?, ?, ?, ?)",
                             (record.file_id, record.source_id, record.path, utc_now_iso(), INDEX_VERSION,
                              record.title or None, record.author or None, record.doc_date or None))
                cursor = conn.execute(
                    "INSERT OR IGNORE INTO knowledge_chunks (id, file_id, source_id, chunk_index, text, location, "
                    "embedding, header) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (record.chunk_id, record.file_id, record.source_id, record.chunk_index, record.text,
                     record.location, _to_blob(np.asarray(record.embedding, dtype=np.float32).tolist()), record.header))
                new += cursor.rowcount
            self._recount(conn, {r.source_id for r in records})
        if new:
            self._index.invalidate_cache()
        return new

    async def delete(self, namespace: str, chunk_ids: list[str] | None = None) -> int:
        self._collection(namespace)
        return await asyncio.to_thread(self._delete, namespace, chunk_ids)

    def _delete(self, namespace: str, chunk_ids: list[str] | None) -> int:
        stores = [row["id"] for row in self._db.query(
            "SELECT s.id FROM knowledge_sources s JOIN knowledge_collection_sources cs ON cs.source_id = s.id "
            "WHERE cs.collection_id = ? AND s.kind = ?", (namespace, SOURCE_STORE))]
        if not stores:
            return 0
        marks = ",".join("?" * len(stores))
        removed = 0
        with self._db.transaction() as conn:
            if chunk_ids is None:
                removed = conn.execute(f"DELETE FROM knowledge_chunks WHERE source_id IN ({marks})", tuple(stores)).rowcount
            else:
                for batch in _batches(list(chunk_ids)):
                    removed += conn.execute(
                        f"DELETE FROM knowledge_chunks WHERE source_id IN ({marks}) AND id IN ({','.join('?' * len(batch))})",
                        (*stores, *batch)).rowcount
            conn.execute(f"DELETE FROM knowledge_files WHERE source_id IN ({marks}) AND NOT EXISTS "
                         f"(SELECT 1 FROM knowledge_chunks c WHERE c.file_id = knowledge_files.id)", tuple(stores))
            self._recount(conn, set(stores))
        if removed:
            self._index.invalidate_cache()
        return removed

    @staticmethod
    def _recount(conn, source_ids: set[str]) -> None:
        """file_count / chunk_count of the store sources written (the Documents panel's figures)."""
        for source_id in source_ids:
            conn.execute("""UPDATE knowledge_sources SET
                file_count = (SELECT COUNT(*) FROM knowledge_files WHERE source_id = ?),
                chunk_count = (SELECT COUNT(*) FROM knowledge_chunks WHERE source_id = ?),
                last_indexed_at = ? WHERE id = ? AND kind = ?""",
                         (source_id, source_id, utc_now_iso(), source_id, SOURCE_STORE))


__all__ = ["LocalVectorStore", "STORE_PATH"]
