"""
Search of the knowledge index: the cached embedding matrix per user, dense and full-text candidates fused with
Reciprocal Rank Fusion, sub-questions, the optional reranker and the neighbour chunks (a mixin of KnowledgeIndex).
"""

from __future__ import annotations

import asyncio
from collections import Counter

import numpy as np

from engine.core.ports import resolve

from engine.knowledge.retrieval import MAX_SUBQUESTIONS, contains_exact, exact_terms, fts_query, phrase_query, rrf_fuse
from engine.knowledge.index_model import DENSE_CANDIDATES, SPARSE_CANDIDATES, SearchHit, logger, passes_filters

OFFLOAD_ROWS = 20000          # a dense matrix larger than this is multiplied in a worker thread (the loop keeps streaming)


def dense_order(scores: np.ndarray, k: int) -> np.ndarray:
    """The port "dense_order" (engine/core/ports.py): dense_order_reference unless a faster one passes its contract."""
    return resolve("dense_order")(scores, k)


def dense_order_reference(scores: np.ndarray, k: int) -> np.ndarray:
    """
    Indices of the k highest scores, highest first, equal scores by position: exactly
    np.argsort(-scores, kind="stable")[:k], in O(n + k log k) instead of a full sort (I217 M1 c: 85 ms -> ~4 ms at
    500k rows). A pure function: the port a native version would replace (I217 M5).
    """
    count = scores.shape[0]
    if k <= 0 or count == 0:
        return np.empty(0, dtype=np.intp)
    if k >= count:
        return np.argsort(-scores, kind="stable")
    negated = -scores
    kth = np.partition(negated, k - 1)[k - 1]                       # the k-th highest score, negated
    better = np.flatnonzero(negated < kth)
    tied = np.flatnonzero(negated == kth)[: k - better.size]        # ties at the boundary: the first positions
    chosen = np.concatenate([better, tied])
    return chosen[np.lexsort((chosen, negated[chosen]))]            # by score, then by position


def search_queries(query: str, subqueries: list[str] | None) -> list[str]:
    """The question first, then its distinct sub-questions (at most MAX_SUBQUESTIONS)."""
    return [query] + [q for q in dict.fromkeys(subqueries or []) if q.strip() and q.strip() != query.strip()][:MAX_SUBQUESTIONS]


class RankBook:
    """The rank of every chunk in each ranking kind (dense, bm25, exact, fused, reranked): the best position over the
    sub-questions. Called with (kind, chunk ids), it records them and returns the ids."""

    def __init__(self):
        self.ranks: dict[str, dict[str, int]] = {}

    def __call__(self, kind: str, chunk_ids: list[str]) -> list[str]:
        for position, cid in enumerate(chunk_ids, 1):
            self.ranks.setdefault(cid, {}).setdefault(kind, position)
        return chunk_ids


class SearchMixin:
    """Hybrid search over the indexed chunks."""

    # ------------------------------------------------------------------ #
    # Search
    # ------------------------------------------------------------------ #

    def _build_matrix(self, user_id: str | None) -> tuple[np.ndarray, list[str], np.ndarray]:
        """Normalised matrix of the user's embeddings, chunk ids and source ids, read from the database."""
        rows = self._db.query(
            """SELECT c.id, c.source_id, c.embedding FROM knowledge_chunks c JOIN knowledge_sources s ON s.id = c.source_id
               WHERE s.user_id IS ? AND c.embedding IS NOT NULL""", (user_id,))
        if rows:
            size = Counter(len(r["embedding"]) for r in rows).most_common(1)[0][0]
            rows = [r for r in rows if len(r["embedding"]) == size]       # vectors of an older model are skipped
            matrix = np.vstack([np.frombuffer(r["embedding"], dtype=np.float32) for r in rows])
            matrix /= np.linalg.norm(matrix, axis=1, keepdims=True) + 1e-9
        else:
            matrix = np.zeros((0, 1), dtype=np.float32)
        return matrix, [r["id"] for r in rows], np.array([r["source_id"] for r in rows])

    def _fresh_after_restore(self) -> None:
        """A database restored from a backup (its generation moved): every cached matrix is stale (review 2026-10-29:
        the restored documents were missing from the dense results until some indexing ran)."""
        generation = getattr(self._db, "generation", None)
        if generation != getattr(self, "_db_generation_seen", generation):
            self.invalidate_cache()
        self._db_generation_seen = generation

    def _matrix(self, user_id: str | None) -> tuple[np.ndarray, list[str], np.ndarray]:
        """The user's search matrix (cached until the index changes); synchronous, for callers off the event loop."""
        self._fresh_after_restore()
        if user_id not in self._matrix_cache:
            self._positions.pop(user_id, None)
            self._matrix_cache[user_id] = self._build_matrix(user_id)
        return self._matrix_cache[user_id]

    async def _matrix_async(self, user_id: str | None) -> tuple[np.ndarray, list[str], np.ndarray]:
        """
        _matrix for the event loop: the build (a full read of the user's embeddings and a vstack, seconds on a large
        index) runs in a worker thread, one per user at a time (concurrent searches wait for it and share it). A build
        that an invalidation overtook (an index finished meanwhile) is returned to its caller but not cached.
        """
        self._fresh_after_restore()
        cached = self._matrix_cache.get(user_id)
        if cached is not None:
            return cached
        lock = self._matrix_locks.setdefault(user_id, asyncio.Lock())
        async with lock:
            cached = self._matrix_cache.get(user_id)
            if cached is not None:
                return cached
            generation = self._matrix_generation
            built = await asyncio.to_thread(self._build_matrix, user_id)
            if generation == self._matrix_generation:
                self._positions.pop(user_id, None)
                self._matrix_cache[user_id] = built
            return built

    def _row_positions(self, user_id: str | None, ids: list[str]) -> dict[str, int]:
        """Chunk id -> row of the cached matrix (built once per matrix, not at every search)."""
        cached = self._positions.get(user_id)
        if cached is None or cached[0] is not ids:
            cached = self._positions[user_id] = (ids, {cid: index for index, cid in enumerate(ids)})
        return cached[1]

    def has_sources(self, user_id: str | None) -> bool:
        """The user has documents to search: an indexed folder, or (FEAT-22, the switch on) a collection that reads a
        namespace another computer published."""
        if self._db.query("SELECT 1 FROM knowledge_sources WHERE user_id IS ? AND chunk_count > 0", (user_id,)):
            return True
        return bool(getattr(self.options, "pgvector", False) and self._db.query(
            "SELECT 1 FROM knowledge_collections WHERE user_id IS ? AND store_namespace IS NOT NULL", (user_id,)))

    @property
    def reranker(self):
        if self._reranker is None:
            from engine.knowledge.reranker import Reranker
            llama = getattr(self, "reranker_llama", None)
            self._reranker = Reranker(self.options.reranker, self.options.reranker_model, self._client, self.residency,
                                      self._gpu_probe, self.options.rerank_candidates, llama() if llama else None)
        return self._reranker

    async def shutdown_reranker(self) -> None:
        """Stops the reranker's llama-server, if one was started (with the engine)."""
        stop = getattr(self._reranker, "shutdown", None)
        if stop is not None:
            await stop()

    async def reset_reranker(self) -> None:
        """knowledge.reranker changed (Settings > Models and engines): its llama-server stops and the next search
        makes the reranker again with the new mode."""
        await self.shutdown_reranker()
        self._reranker = None

    async def _query_vectors(self, queries: list[str]) -> list[np.ndarray]:
        # The main query alone first: the turn already embedded it (cache hit); sub-questions in one more call
        vectors = await self._client.embed(self._model, [self._query_prefix + queries[0]])
        if len(queries) > 1:
            vectors += await self._client.embed(self._model, [self._query_prefix + q for q in queries[1:]])
        result = []
        for vector in vectors:
            array_ = np.asarray(vector, dtype=np.float32)
            result.append(array_ / (np.linalg.norm(array_) + 1e-9))
        return result

    async def search(self, query: str, user_id: str | None, top_k: int = 6, min_score: float = 0.0,
                     only_source_id: str | None = None, collection_id: str | None = None,
                     subqueries: list[str] | None = None, rerank: bool = True, filters: dict | None = None,
                     neighbours: int = 0, trace: dict | None = None, owner_view: bool = False) -> list[SearchHit]:
        """
        Hybrid search. only_source_id: keep only the hits of that source (documents of a project shared with another
        user); collection_id: only the sources of that collection of the user. subqueries: parts of a complex question
        (each retrieved separately, all fused with RRF). min_score: cosine threshold of the automatic context, which a
        chunk containing an exact code/ID/name of the query passes anyway. rerank: cross-encoder on the fused top.
        filters (passes_filters): date_from / date_to on the document date, types, name, author. neighbours: chunks
        before and after each hit returned with it (SearchHit.before / after). trace: a dict filled with the queries,
        the rank of every chunk in each ranking (dense, bm25, exact, fused, reranked) and the reranker used (evidence).
        owner_view: the searcher is user_id itself (the owner of the documents and of the collection): the files left
        out of the collection for its members are searched too. False (a member, or unknown) keeps them hidden.
        """
        self._ensure_schema()
        retrieved = None
        if getattr(self.options, "pgvector", False) and collection_id and not only_source_id and query.strip():
            # FEAT-22: a collection kept in another vector store (vector_stores/); None = it failed or holds nothing
            from engine.knowledge.vector_stores.search_path import store_retrieval
            retrieved = await store_retrieval(self, query, user_id, collection_id, subqueries)
        if retrieved is None:
            retrieved = await self._local_retrieval(query, user_id, only_source_id, collection_id, subqueries)
            if retrieved is None:
                return []
        queries, rankings, ranked, cosine_of, extra_rows = retrieved
        ranks = ranked.ranks
        fused = [cid for cid, _ in rrf_fuse(rankings)]
        if trace is not None:
            trace.update({"queries": list(queries), "ranks": ranks, "reranker": ""})
        if not fused:
            return []
        ranked("fused", fused)
        exact = exact_terms(query) + [term for q in queries[1:] for term in exact_terms(q)]
        pool_size = max(top_k * 3, self.options.rerank_candidates if rerank else 0)
        head = fused[: max(pool_size * 2, top_k * 4) * (3 if filters else 1)]
        rows = self._chunk_rows(head)
        rows.update({cid: extra_rows[cid] for cid in head if cid not in rows and cid in extra_rows})
        if filters:
            rows = {cid: row for cid, row in rows.items() if passes_filters(row, filters)}
        candidates: list[tuple[str, dict, float]] = []
        seen = set()
        left_out = (self.collection_exclusions(collection_id)
                    if collection_id and not only_source_id and not owner_view else set())
        for cid in fused:
            row = rows.get(cid)
            if row is None or (left_out and row["path"] in left_out):
                continue
            cosine = cosine_of(cid)
            if cosine < min_score and not contains_exact(f"{row['header'] or ''}\n{row['text']}", exact):
                continue
            key = (row["path"], row["location"], row["text"][:80])
            if key in seen:                                   # no duplicate excerpts
                continue
            seen.add(key)
            candidates.append((cid, row, cosine))
            if len(candidates) >= pool_size:
                break
        if rerank and len(candidates) > 1 and self.options.reranker != "off":
            order = await self.reranker.rerank(query, [(cid, f"{row['header'] or ''}\n{row['text']}")
                                                       for cid, row, _ in candidates])
            if order:
                by_id = {cid: (cid, row, cosine) for cid, row, cosine in candidates}
                candidates = [by_id[cid] for cid in order if cid in by_id]
                ranked("reranked", [cid for cid, _, _ in candidates])
                if trace is not None:
                    status = getattr(self.reranker, "_status", None)
                    trace["reranker"] = f"{status.backend}:{status.model}" if status and status.available else "reranker"
        hits = []
        for cid, row, cosine in candidates[:top_k]:
            before, after = self._neighbour_texts(row["file_id"], int(row["chunk_index"]), neighbours) if neighbours > 0 else ("", "")
            hits.append(SearchHit(row["text"], row["path"], row["location"], round(max(cosine, 0.0), 3), row["header"] or "",
                                  cid, before, after, row.get("doc_date") or "", row.get("author") or "", row.get("title") or ""))
        if trace is not None:
            trace["all_ranks"] = ranks                     # every candidate (document inspector: knowledge/inspector.py)
            trace["ranks"] = {hit.chunk_id: ranks.get(hit.chunk_id, {}) for hit in hits}     # the returned chunks only
        return hits

    async def _local_retrieval(self, query: str, user_id: str | None, only_source_id: str | None,
                               collection_id: str | None, subqueries: list[str] | None) -> tuple | None:
        """
        The dense and sparse rankings of the local index: (queries, rankings, ranked, cosine of a chunk id, extra
        rows {}), or None when there is nothing to search (no embedded chunk, an empty scope, a blank query).
        """
        matrix, ids, sources = await self._matrix_async(user_id)
        if not ids or not query.strip():
            return None
        allowed = {only_source_id} if only_source_id else self.collection_source_ids(collection_id, user_id)
        mask = np.isin(sources, list(allowed)) if allowed is not None else None
        if mask is not None and not mask.any():
            return None
        queries = search_queries(query, subqueries)
        vectors = await self._query_vectors(queries)
        rankings: list[list[str]] = []
        ranked = RankBook()
        best_cosine = np.full(len(ids), -1.0, dtype=np.float32)

        # I219-12: the dense scores of every query in ONE matrix x queries product (2-5x faster than one scan per
        # sub-question, 2k-50k rows; the same top-60 orders in 250 random trials, |diff| <= 1e-7); the fusion unchanged
        same = [j for j, vector in enumerate(vectors) if vector.shape[0] == matrix.shape[1]]
        queried = np.stack([vectors[j] for j in same], axis=1) if same else None
        if queried is not None:
            block = (await asyncio.to_thread(np.matmul, matrix, queried) if matrix.shape[0] > OFFLOAD_ROWS
                     else matrix @ queried)
        column = {j: n for n, j in enumerate(same)}

        for index, (text, vector) in enumerate(zip(queries, vectors)):
            # Dense and sparse candidates are retrieved separately; the fusion merges the rankings
            rankings += self._sparse_rankings(text, user_id, allowed, ranked)
            if index not in column:
                continue                                  # the embedding model changed: dense part not comparable
            scores = np.ascontiguousarray(block[:, column[index]])
            if mask is not None:
                scores = np.where(mask, scores, -2.0)
            best_cosine = np.maximum(best_cosine, scores)
            order = dense_order(scores, DENSE_CANDIDATES)
            rankings.append(ranked("dense", [ids[i] for i in order if scores[i] > -2.0]))
        position = self._row_positions(user_id, ids)

        def cosine_of(cid: str) -> float:
            return float(best_cosine[position[cid]]) if cid in position else 0.0
        return queries, rankings, ranked, cosine_of, {}

    def _sparse_rankings(self, text: str, user_id: str | None, allowed: set[str] | None,
                         ranked: "RankBook") -> list[list[str]]:
        """The full-text rankings of one query: BM25, then its exact codes / IDs / names when it has some."""
        found = [ranked("bm25", self._fts_ranked(text, user_id, allowed, SPARSE_CANDIDATES))]
        phrases = exact_terms(text)
        if phrases:
            # Exact codes / IDs / names of the question: their own ranking (an ID has no "meaning" to embed)
            found.append(ranked("exact", self._fts_ranked(text, user_id, allowed, SPARSE_CANDIDATES,
                                                          expression=" OR ".join(phrase_query(p) for p in phrases))))
        return found

    def _chunk_rows(self, chunk_ids: list[str]) -> dict[str, dict]:
        rows: dict[str, dict] = {}
        for start in range(0, len(chunk_ids), 400):
            batch = chunk_ids[start:start + 400]
            marks = ",".join("?" * len(batch))
            for row in self._db.query(
                    f"""SELECT c.id, c.text, c.location, c.header, c.source_id, c.file_id, c.chunk_index, f.path,
                               f.doc_date, f.author, f.title FROM knowledge_chunks c
                        JOIN knowledge_files f ON f.id = c.file_id WHERE c.id IN ({marks})""", tuple(batch)):
                rows[row["id"]] = dict(row)
        return rows

    def _fts_ranked(self, query: str, user_id: str | None, allowed: set[str] | None, limit: int,
                    expression: str | None = None) -> list[str]:
        """Chunk ids ranked by BM25 (FTS5), header weighted less than the text; [] without FTS5 or terms."""
        expression = expression or fts_query(query)
        if not expression:
            return []
        source_filter, params = "", [expression, user_id]
        if allowed is not None:
            if not allowed:
                return []
            source_filter = f" AND c.source_id IN ({','.join('?' * len(allowed))})"
            params += list(allowed)
        try:
            rows = self._db.query(
                f"""SELECT c.id FROM knowledge_chunks_fts JOIN knowledge_chunks c ON c.rowid = knowledge_chunks_fts.rowid
                    JOIN knowledge_sources s ON s.id = c.source_id
                    WHERE knowledge_chunks_fts MATCH ? AND s.user_id IS ?{source_filter}
                    ORDER BY bm25(knowledge_chunks_fts, 0.4, 1.0) LIMIT ?""", (*params, limit))
        except Exception as exc:
            logger.debug("Full-text search not available: %s", exc)
            return []
        return [r["id"] for r in rows]
