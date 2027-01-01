"""
Copies between two vector stores (FEAT-22): a collection from the local index to PostgreSQL and back, and the copy
that keeps a collection's namespace in step with this computer's index after every indexing run.

    copy_namespace(source, ns, target, ns2, model)   the source's records missing in the target, added
    push_collection(index, collection)                the collection's local chunks into its namespace (this
                                                      computer's stale records there pruned)
    pull_collection(index, collection)                the namespace's records missing in the local collection, added
    mirror_source(index, source_id)                   push_collection for every store-kept collection of a folder
                                                      that was just indexed (never raises)

Idempotent (a second run adds and removes nothing) and never destructive for the side read: nothing is ever deleted
in the source. The target loses only what `prune_origin` allows: its records written from this computer whose chunk
no longer exists here (a file re-indexed, deleted, a folder taken out of the collection); other computers' records
are never touched. The embedding model is checked on both sides first: vectors of two models are never mixed.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Awaitable, Callable

from engine.knowledge.vector_stores.contract import StoreUnavailable, VectorStore
from engine.knowledge.vector_stores.selection import (
    LOCAL, collection_store, log_once, namespace_of, origin_of, store_of
)

logger = logging.getLogger(__name__)

COPY_BATCH = 500
Progress = Callable[[str], Awaitable[None]] | None


async def copy_namespace(source: VectorStore, source_ns: str, target: VectorStore, target_ns: str, model: str,
                         origin: str = "", prune_origin: str | None = None, on_progress: Progress = None) -> dict:
    """
    Adds to target_ns the records of source_ns it lacks (written with `origin`); prune_origin: the target's records
    of that origin missing from the source are removed (None = nothing removed). Returns the figures.
    """
    started = time.monotonic()
    await source.check_model(source_ns, model)
    await target.check_model(target_ns, model)
    have = await source.keys(source_ns)
    there = await target.keys(target_ns)
    missing = [chunk_id for chunk_id in have if chunk_id not in there]
    copied = 0
    for start in range(0, len(missing), COPY_BATCH):
        records = await source.fetch(source_ns, missing[start:start + COPY_BATCH])
        copied += await target.add(target_ns, model, records, origin)
        if on_progress:
            await on_progress(f"{min(start + COPY_BATCH, len(missing))}/{len(missing)} records copied")
    removed = 0
    if prune_origin is not None:
        own = await target.keys(target_ns, prune_origin)
        stale = [chunk_id for chunk_id in own if chunk_id not in have]
        removed = await target.delete(target_ns, stale) if stale else 0
    return {"source": len(have), "target_before": len(there), "copied": copied, "removed": removed,
            "target": len(there) + copied - removed, "seconds": round(time.monotonic() - started, 3)}


def _local(index: Any):
    from engine.knowledge.vector_stores.local_store import LocalVectorStore

    return LocalVectorStore(index)


async def push_collection(index: Any, row: dict, on_progress: Progress = None) -> dict:
    """The collection's chunks of this computer into its namespace on the store; this computer's stale records
    there are pruned. Raises StoreUnavailable."""
    namespace = namespace_of(index, row, row.get("user_id"))
    if namespace is None:
        raise StoreUnavailable(f"collection {row['id']} links a namespace its owner may not read")
    origin = origin_of(index)
    result = await copy_namespace(_local(index), row["id"], store_of(index), namespace, index._model, origin=origin,
                                  prune_origin=origin, on_progress=on_progress)
    return {**result, "namespace": namespace}


async def pull_collection(index: Any, row: dict, on_progress: Progress = None) -> dict:
    """The namespace's records the local collection lacks, added to it (store sources for records of folders that
    are not on this computer); nothing is removed on either side. Raises StoreUnavailable."""
    namespace = namespace_of(index, row, row.get("user_id"))
    if namespace is None:
        raise StoreUnavailable(f"collection {row['id']} links a namespace its owner may not read")
    result = await copy_namespace(store_of(index), namespace, _local(index), row["id"], index._model,
                                  on_progress=on_progress)
    return {**result, "namespace": namespace}


async def mirror_source(index: Any, source_id: str) -> list[dict]:
    """After a folder was indexed: push_collection for each of its collections kept in a store. Never raises (the
    indexing stands; the next run copies again)."""
    done = []
    for row in index._db.query(
            "SELECT c.* FROM knowledge_collections c JOIN knowledge_collection_sources cs ON cs.collection_id = c.id "
            "WHERE cs.source_id = ?", (source_id,)):
        row = dict(row)
        if collection_store(index.options, row) == LOCAL:
            continue
        try:
            done.append(await push_collection(index, row))
        except StoreUnavailable as exc:
            log_once(str(exc))
        except Exception:                                      # never the indexing's failure
            logger.exception("Copy of collection %s to its vector store failed", row["id"])
    return done


__all__ = ["copy_namespace", "mirror_source", "pull_collection", "push_collection"]
