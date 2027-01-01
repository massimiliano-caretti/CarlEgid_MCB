"""
The search of a collection kept in another vector store (FEAT-22): the dense step goes to the store, the rest of the
hybrid search is the local one (index_search.py), with the same results contract.

The permission check is the one of every search: collection_for_user (owner, member, group, the groups' limit); a
collection the account does not reach is left to the local path, which searches what it always searched. The
full-text rankings (BM25, exact codes) come from the local index over the collection's own folders, in the order the
local search builds them; the store ranks the namespace's records (this computer's records of folders that are not
the collection's are left out: contract.Scope) and also scores the full-text candidates, so every candidate has its
cosine as before. Rows the local index lacks (records another computer added) come from the store. The files left out of a shared
collection stay hidden from its members (the common tail of the search, by path).

None (the local search answers): the store is off for this collection, unreachable, refuses the model, or holds
nothing yet (e.g. switched on before the first copy).
"""

from __future__ import annotations

from typing import Any

from engine.knowledge.index_model import DENSE_CANDIDATES
from engine.knowledge.index_search import RankBook, search_queries
from engine.knowledge.vector_stores.contract import StoreUnavailable
from engine.knowledge.vector_stores.selection import (
    LOCAL, collection_scope, collection_store, log_once, namespace_of, store_of
)


async def store_retrieval(index: Any, query: str, user_id: str | None, collection_id: str,
                          subqueries: list[str] | None) -> tuple | None:
    """(queries, rankings, ranked, cosine of a chunk id, rows the local index lacks) through the collection's store,
    or None for the local search."""
    row = index.collection_for_user(collection_id, user_id)
    if row is None or collection_store(index.options, row) == LOCAL:
        return None
    namespace = namespace_of(index, row, user_id)
    if namespace is None:
        return None
    try:
        store = store_of(index)
    except StoreUnavailable as exc:
        log_once(str(exc))
        return None
    allowed = index.collection_source_ids(collection_id, user_id) or set()
    queries = search_queries(query, subqueries)
    vectors = await index._query_vectors(queries)
    ranked = RankBook()
    sparse = [index._sparse_rankings(text, user_id, allowed, ranked) for text in queries]
    candidates = list(dict.fromkeys(cid for rankings in sparse for ranking in rankings for cid in ranking))
    try:
        dense = await store.search(namespace, index._model, vectors, DENSE_CANDIDATES,
                                   collection_scope(index, allowed), score_ids=candidates)
    except StoreUnavailable as exc:
        log_once(str(exc))
        return None
    if dense.empty:
        return None
    rankings: list[list[str]] = []
    for position, found in enumerate(sparse):
        rankings += found
        ranking = dense.rankings[position] if position < len(dense.rankings) else []
        rankings.append(ranked("dense", [cid for cid, _ in ranking]))
    scores = dense.scores

    def cosine_of(cid: str) -> float:
        return float(scores.get(cid, 0.0))
    return queries, rankings, ranked, cosine_of, dense.rows


__all__ = ["store_retrieval"]
