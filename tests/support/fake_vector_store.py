"""
An in-memory vector store with the contract of engine/knowledge/vector_stores/contract.py (FEAT-22): exact inner
products on the stored unit vectors, the local order (dense_order: score, then insertion), origins kept per record.
The unit tests give it to the index (index.vector_store) in place of the PostgreSQL store.
"""

from __future__ import annotations

from typing import Iterable

import numpy as np

from engine.knowledge.index_search import dense_order
from engine.knowledge.vector_stores.contract import (
    DenseResult, Scope, StoreUnavailable, VectorRecord, VectorStore, merge_scores
)


class FakeVectorStore(VectorStore):
    backend = "fake"

    def __init__(self):
        self.spaces: dict[str, dict[str, tuple[VectorRecord, str]]] = {}   # namespace -> chunk id -> (record, origin)
        self.models: dict[str, str] = {}
        self.calls: list[str] = []
        self.down = ""                                                     # set: every call raises this

    def _check(self, op: str) -> None:
        self.calls.append(op)
        if self.down:
            raise StoreUnavailable(self.down)

    async def add(self, namespace: str, model: str, records: list[VectorRecord], origin: str = "") -> int:
        self._check("add")
        await self.check_model(namespace, model)
        space = self.spaces.setdefault(namespace, {})
        if records:
            self.models.setdefault(namespace, model)
        new = 0
        for record in records:
            if record.chunk_id not in space:
                space[record.chunk_id] = (record, origin)
                new += 1
        return new

    async def delete(self, namespace: str, chunk_ids: list[str] | None = None) -> int:
        self._check("delete")
        space = self.spaces.get(namespace, {})
        if chunk_ids is None:
            self.models.pop(namespace, None)
            return len(self.spaces.pop(namespace, {}))
        return sum(space.pop(cid, None) is not None for cid in chunk_ids)

    async def search(self, namespace: str, model: str, vectors: list[np.ndarray], k: int, scope: Scope = Scope(),
                     score_ids: Iterable[str] = ()) -> DenseResult:
        self._check("search")
        if model and self.models.get(namespace, model) != model:
            raise StoreUnavailable(f"the namespace holds vectors of {self.models[namespace]}, not {model}")
        space = self.spaces.get(namespace, {})
        if not vectors:
            return DenseResult(empty=not space)
        kept = [record for record, origin in space.values() if scope.admits(record.source_id, origin)]
        if not space:
            return DenseResult(rankings=[[] for _ in vectors], empty=True)
        if not kept:
            return DenseResult(rankings=[[] for _ in vectors])
        matrix = np.vstack([record.embedding for record in kept])
        ids = [record.chunk_id for record in kept]
        rankings = []
        for vector in vectors:
            scores = matrix @ vector if vector.shape[0] == matrix.shape[1] else None
            rankings.append([] if scores is None else [(ids[i], float(scores[i])) for i in dense_order(scores, k)])
        same = [v for v in vectors if v.shape[0] == matrix.shape[1]]
        wanted = set(score_ids) | {cid for ranking in rankings for cid, _ in ranking}
        best = (matrix @ np.stack(same, axis=1)).max(axis=1) if same else None
        extra = {cid: float(best[i]) for i, cid in enumerate(ids) if cid in wanted} if best is not None else {}
        scores_ = merge_scores(rankings, extra)
        rows = {record.chunk_id: record.payload() for record in kept if record.chunk_id in scores_}
        return DenseResult(rankings=rankings, scores=scores_, rows=rows)

    async def count(self, namespace: str) -> int:
        self._check("count")
        return len(self.spaces.get(namespace, {}))

    async def keys(self, namespace: str, origin: str | None = None) -> dict[str, str]:
        self._check("keys")
        return {cid: record.source_id for cid, (record, mark) in self.spaces.get(namespace, {}).items()
                if origin is None or mark == origin}

    async def fetch(self, namespace: str, chunk_ids: list[str]) -> list[VectorRecord]:
        self._check("fetch")
        space = self.spaces.get(namespace, {})
        return [space[cid][0] for cid in chunk_ids if cid in space]

    async def health(self) -> dict:
        return {"backend": self.backend, "ok": not self.down, "detail": self.down or "in memory"}
