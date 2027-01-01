"""
Which vector store a collection uses (FEAT-22) and under which namespace.

    knowledge.pgvector        the switch (OFF): off = every collection stays in the local index, whatever it says
    knowledge.vector_store    local | pgvector: the store of the collections that do not choose one
    knowledge_collections.vector_store     a collection's own choice (NULL = the setting above)
    knowledge_collections.store_namespace  the namespace it reads (NULL = its own id): a collection that another
                                           computer published on the same server, linked here

A link is set by the owner of this computer only (scripts/dev/vector_store_copy.py link), never through the
interface: a namespace is server-wide. And a link to the namespace of a collection of THIS computer is followed only
when the collection's owner may read that collection (the same collection_for_user check as any search), so no link
widens what an account reaches.
"""

from __future__ import annotations

import logging
from typing import Any

from engine.core.ids import new_id
from engine.knowledge.vector_stores.contract import Scope

logger = logging.getLogger(__name__)

LOCAL, PGVECTOR = "local", "pgvector"
STORES = (LOCAL, PGVECTOR)
ORIGIN_META_KEY = "vector_store_origin"
_LOGGED: set[str] = set()


def log_once(reason: str) -> None:
    if reason not in _LOGGED:
        _LOGGED.add(reason)
        logger.warning("Vector store not used (the local index answers): %s", reason)


def collection_store(options: Any, row: dict | None) -> str:
    """The store a collection's searches use: its own choice, else knowledge.vector_store; local while the switch is
    off or for an unknown value."""
    if not getattr(options, "pgvector", False) or row is None:
        return LOCAL
    chosen = str(row.get("vector_store") or getattr(options, "vector_store", LOCAL) or LOCAL).strip().lower()
    return chosen if chosen in STORES else LOCAL


def namespace_of(index: Any, row: dict, user_id: str | None) -> str | None:
    """The namespace the collection reads: its link, else its own id. None: a link to a collection of this computer
    that the collection's owner may not read (then nothing is searched through it)."""
    linked = str(row.get("store_namespace") or "").strip()
    if not linked or linked == row["id"]:
        return row["id"]
    if index.collection_row(linked) is not None and index.collection_for_user(linked, row.get("user_id")) is None:
        log_once(f"collection {row['id']} links {linked}, which its owner may not read")
        return None
    return linked


def store_of(index: Any) -> Any:
    """The store of the collections kept outside the index: the one given to the index (index.vector_store), else the
    PostgreSQL store of its settings (imported here only: the switch is on). Raises StoreUnavailable."""
    given = getattr(index, "vector_store", None)
    if given is not None:
        return given
    from engine.knowledge.vector_stores.pgvector_store import store_for

    return store_for(index.options, getattr(index, "data_dir", None))


def origin_of(index: Any) -> str:
    """This computer's mark on the records its index writes into a store (a random id kept in the index's meta
    table, made once): a copy prunes, and a search scopes, only the records of its own origin."""
    rows = index._db.query("SELECT value FROM meta WHERE key = ?", (ORIGIN_META_KEY,))
    if rows:
        return str(rows[0]["value"])
    with index._db.transaction() as conn:
        conn.execute("INSERT OR IGNORE INTO meta (key, value) VALUES (?, ?)", (ORIGIN_META_KEY, new_id()))
    return str(index._db.query("SELECT value FROM meta WHERE key = ?", (ORIGIN_META_KEY,))[0]["value"])


def collection_scope(index: Any, allowed: set[str] | None) -> Scope:
    """A collection's search scope in its namespace: every record, except this computer's records of folders that
    are not (or no longer) the collection's."""
    return Scope(origin=origin_of(index), origin_sources=frozenset(allowed or ()))


def set_collection_store(index: Any, collection_id: str, store: str | None = None,
                         namespace: str | None = None) -> dict | None:
    """The owner's command: a collection's store (local | pgvector | "" = the setting) and its link ("" = none).
    None = no such collection. Never through a route (a namespace is server-wide)."""
    row = index.collection_row(collection_id)
    if row is None:
        return None
    fields: dict[str, Any] = {}
    if store is not None:
        value = store.strip().lower()
        if value and value not in STORES:
            raise ValueError(f"unknown vector store {store!r}: {', '.join(STORES)}")
        fields["vector_store"] = value or None
    if namespace is not None:
        fields["store_namespace"] = namespace.strip() or None
    if fields:
        assignments = ", ".join(f"{key} = ?" for key in fields)
        with index._db.transaction() as conn:
            conn.execute(f"UPDATE knowledge_collections SET {assignments} WHERE id = ?", (*fields.values(), collection_id))
    return index.collection_row(collection_id)


__all__ = ["LOCAL", "PGVECTOR", "STORES", "collection_scope", "collection_store", "log_once", "namespace_of",
           "origin_of", "set_collection_store", "store_of"]
