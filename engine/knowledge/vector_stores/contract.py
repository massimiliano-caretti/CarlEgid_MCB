"""
The contract of a vector store of the document collections (FEAT-22): what the index's own SQLite store and a
PostgreSQL + pgvector server both implement, with the same results, so the search never knows which one it talks to.

A store keeps records in NAMESPACES (a collection's store key: its id, or the key of a collection another machine
published, knowledge_collections.store_namespace). A record is one chunk: its ids, the fields a search hit shows and
its embedding, kept NORMALISED (unit length, float32) so the similarity is the inner product, exactly the cosine the
local search computes (index_search.py). Chunk ids never change meaning: a file indexed again gets new chunk ids, so
adding a known id changes nothing (every write is idempotent). Each record remembers its ORIGIN, the computer whose
index wrote it (several computers may fill one namespace): a computer copies and prunes only its own records.

    add(namespace, model, records, origin)  records stored (a known chunk id is left as it is); how many are new
    delete(namespace, chunk_ids)            those records removed (None = the whole namespace); how many
    search(namespace, model, vectors, k,    per query vector the k most similar records inside the scope (Scope:
           scope, score_ids)                only some sources; this computer's records only for the collection's own
                                            sources), highest first, and the best score of score_ids too
    check_model(namespace, model)           raises when the namespace holds vectors of another embedding model
    count(namespace)                        records stored
    keys(namespace, origin)                 {chunk id: source id} of every record (of one origin when given)
    fetch(namespace, chunk_ids)             the records themselves, embeddings included
    health()                                {"backend", "ok", "detail", ...}: never raises

A store that cannot answer raises StoreUnavailable (server down, model mismatch, helper missing): the search then uses
the local index for that query (a read, safe to repeat), and the copy stops without touching anything else.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Iterable

import numpy as np

# The fields of a record a search hit shows (the columns index_search._chunk_rows reads), besides the ids
PAYLOAD_FIELDS = ("source_id", "file_id", "chunk_index", "path", "location", "header", "text", "title", "author",
                  "doc_date")


class StoreUnavailable(RuntimeError):
    """The store cannot answer now (why is the message): the caller keeps the local path."""


@dataclass(frozen=True)
class Scope:
    """
    The records a search may return. sources: only these sources (None = every source). origin, origin_sources: the
    records written from `origin` (this computer) count only when their source is one of origin_sources (the
    collection's folders here): a folder taken out of the collection, or removed, is never searched through the
    namespace, even before the next copy prunes its records; records other computers wrote are unaffected.
    """
    sources: frozenset[str] | None = None
    origin: str = ""
    origin_sources: frozenset[str] = frozenset()

    def admits(self, source_id: str, origin: str) -> bool:
        if self.sources is not None and source_id not in self.sources:
            return False
        return not (self.origin and origin == self.origin and source_id not in self.origin_sources)


# --------------------------------------------------------------------------- #
# Records and results
# --------------------------------------------------------------------------- #

@dataclass
class VectorRecord:
    """One chunk in a store: ids, what a hit shows, its normalised embedding (float32)."""
    chunk_id: str
    source_id: str
    file_id: str
    chunk_index: int
    path: str
    location: str = ""
    header: str = ""
    text: str = ""
    title: str = ""
    author: str = ""
    doc_date: str = ""
    embedding: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float32))

    def payload(self) -> dict:
        """The row a search hit is made from (index_search's _chunk_rows shape, "id" included)."""
        row = {name: getattr(self, name) for name in PAYLOAD_FIELDS}
        row["id"] = self.chunk_id
        return row

    def to_wire(self) -> dict:
        data = asdict(self)
        data["embedding"] = np.asarray(self.embedding, dtype=np.float32).tolist()   # float32 values, exact in JSON
        return data

    @classmethod
    def from_wire(cls, data: dict) -> "VectorRecord":
        values = {name: data.get(name) for name in ("chunk_id", *PAYLOAD_FIELDS)}
        for name in ("location", "header", "text", "title", "author", "doc_date"):
            values[name] = values[name] or ""
        values["chunk_index"] = int(values["chunk_index"] or 0)
        return cls(**values, embedding=np.asarray(data.get("embedding") or [], dtype=np.float32))


@dataclass
class DenseResult:
    """
    What a search returns. rankings: per query vector [(chunk id, similarity)], highest first. scores: the best
    similarity over ALL the query vectors of every ranked id and of the asked score_ids found in the namespace (what
    the local search's cosine of a candidate is). rows: the
    payload of each of those ids. empty: the namespace holds no record (the caller may keep the local path).
    """
    rankings: list[list[tuple[str, float]]] = field(default_factory=list)
    scores: dict[str, float] = field(default_factory=dict)
    rows: dict[str, dict] = field(default_factory=dict)
    empty: bool = False


def normalised(vector) -> np.ndarray:
    """The unit-length float32 vector the local search uses (index_search: v / (|v| + 1e-9))."""
    array_ = np.asarray(vector, dtype=np.float32)
    return array_ / (np.linalg.norm(array_) + 1e-9)


def merge_scores(rankings: Iterable[list[tuple[str, float]]], extra: dict[str, float] | None = None) -> dict[str, float]:
    """{chunk id: best similarity} over every ranking and the extra scores."""
    best: dict[str, float] = dict(extra or {})
    for ranking in rankings:
        for chunk_id, score in ranking:
            if score > best.get(chunk_id, -2.0):
                best[chunk_id] = score
    return best


# --------------------------------------------------------------------------- #
# The interface
# --------------------------------------------------------------------------- #

class VectorStore(ABC):
    """A vector store of the document collections (see the module docstring for the contract)."""

    backend = "abstract"

    @abstractmethod
    async def add(self, namespace: str, model: str, records: list[VectorRecord], origin: str = "") -> int:
        """Stores the records written from `origin` (a known chunk id is left as it is); how many were new."""

    @abstractmethod
    async def delete(self, namespace: str, chunk_ids: list[str] | None = None) -> int:
        """Removes those records (None = every record of the namespace); how many."""

    @abstractmethod
    async def search(self, namespace: str, model: str, vectors: list[np.ndarray], k: int, scope: Scope = Scope(),
                     score_ids: Iterable[str] = ()) -> DenseResult:
        """Per normalised query vector the k most similar records of the scope (raises for another model)."""

    async def check_model(self, namespace: str, model: str) -> None:
        """Raises StoreUnavailable when the namespace holds vectors of another embedding model (a search without
        query vectors checks it)."""
        await self.search(namespace, model, [], 1)

    @abstractmethod
    async def count(self, namespace: str) -> int:
        """How many records the namespace holds."""

    @abstractmethod
    async def keys(self, namespace: str, origin: str | None = None) -> dict[str, str]:
        """{chunk id: source id} of every record of the namespace (only those written from `origin` when given; a
        store that keeps no origin, the local one, returns every record)."""

    @abstractmethod
    async def fetch(self, namespace: str, chunk_ids: list[str]) -> list[VectorRecord]:
        """The records with these ids (unknown ids are left out), embeddings included."""

    @abstractmethod
    async def health(self) -> dict:
        """{"backend", "ok", "detail", ...}; never raises."""


__all__ = ["DenseResult", "PAYLOAD_FIELDS", "Scope", "StoreUnavailable", "VectorRecord", "VectorStore", "merge_scores",
           "normalised"]
