"""
Short-lived cache of query embeddings.

In one turn the same user text is embedded by several components (tool selection,
long-term memory, skills, documents, and the memory extractor after the answer).
The chat runner embeds the text ONCE at the start of the turn (one batched request)
and the vectors land here: every later request for the same (model, text) is answered
from memory instead of reaching Ollama again.

Only small requests (queries) are cached: indexing of documents passes through untouched.
"""

from __future__ import annotations

import time
from collections import OrderedDict

MAX_ENTRIES = 256
TTL_SECONDS = 1800           # long enough to cover a long coding turn and the work after it
MAX_CACHED_BATCH = 8         # larger requests are indexing work, not queries


class EmbeddingCache:
    def __init__(self, max_entries: int = MAX_ENTRIES, ttl_s: float = TTL_SECONDS):
        self._entries: OrderedDict[tuple[str, str], tuple[float, list[float]]] = OrderedDict()
        self._max_entries = max_entries
        self._ttl = ttl_s
        self.hits = 0
        self.misses = 0
        self.in_flight: dict[tuple[str, str], int] = {}
        self.flights = 0            # I219-13: query texts sent to the embedding model...
        self.duplicates = 0         # ...while the same (model, text) was already on its way (counted before any fix)

    def lookup(self, model: str, texts: list[str]) -> list[list[float]] | None:
        """The vectors of all the texts, or None if at least one is missing."""
        if not texts or len(texts) > MAX_CACHED_BATCH:
            return None
        now = time.monotonic()
        vectors = []
        for text in texts:
            entry = self._entries.get((model, text))
            if entry is None or now - entry[0] > self._ttl:
                self.misses += 1
                return None
            self._entries.move_to_end((model, text))
            vectors.append(entry[1])
        self.hits += 1
        return vectors

    def peek(self, model: str, text: str) -> list[float] | None:
        """One text's live vector without touching the counters or the order (a cache-only read: RSN-M4's ranker)."""
        entry = self._entries.get((model, text))
        return entry[1] if entry is not None and time.monotonic() - entry[0] <= self._ttl else None

    def partial(self, model: str, texts: list[str]) -> list[list[float] | None] | None:
        """
        Per text: its cached vector or None (P2-3: a request with one new text embeds only that one, not the whole
        list again). None for a request that is not cached at all (empty, or indexing work above MAX_CACHED_BATCH).
        """
        if not texts or len(texts) > MAX_CACHED_BATCH:
            return None
        now = time.monotonic()
        found: list[list[float] | None] = []
        for text in texts:
            entry = self._entries.get((model, text))
            if entry is None or now - entry[0] > self._ttl:
                found.append(None)
                continue
            self._entries.move_to_end((model, text))
            found.append(entry[1])
        if all(vector is not None for vector in found):
            self.hits += 1
        else:
            self.misses += 1
        return found

    def store(self, model: str, texts: list[str], vectors: list[list[float]]) -> None:
        if len(texts) > MAX_CACHED_BATCH or len(texts) != len(vectors):
            return
        now = time.monotonic()
        for text, vector in zip(texts, vectors):
            self._entries[(model, text)] = (now, vector)
            self._entries.move_to_end((model, text))
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)

    def begin(self, model: str, texts: list[str]) -> list[tuple[str, str]]:
        """I219-13 counting: the query texts now on their way; a text already in flight is a duplicate."""
        keys = [(model, text) for text in texts] if texts and len(texts) <= MAX_CACHED_BATCH else []
        for key in keys:
            self.flights += 1
            self.duplicates += key in self.in_flight
            self.in_flight[key] = self.in_flight.get(key, 0) + 1
        return keys

    def end(self, keys: list[tuple[str, str]]) -> None:
        for key in keys:
            left = self.in_flight.get(key, 1) - 1
            if left > 0:
                self.in_flight[key] = left
            else:
                self.in_flight.pop(key, None)

    def stats(self) -> dict:
        return {"entries": len(self._entries), "hits": self.hits, "misses": self.misses, "flights": self.flights,
                "duplicates_in_flight": self.duplicates}
