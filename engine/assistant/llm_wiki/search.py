"""
Search of the wiki's pages: the BM25 index of the chat archive (engine/agents/virtual_context/index.py, code-aware
tokens, inverted postings) over each page's title (counted TITLE_WEIGHT times) and body, kept in memory per wiki.

A rewritten page is added again under a new number and its old entry is skipped (a tombstone), so a write costs one
page's tokens, not a rebuild; the index is rebuilt when a quarter of its entries are dead (the BM25 statistics stay
close to those of a fresh index). Not thread-safe by itself: the Wiki calls it under its lock.
"""

from __future__ import annotations

from engine.agents.virtual_context.index import Bm25Index, tokenize

TITLE_WEIGHT = 3
REBUILD_DEAD_SHARE = 0.25


class PageIndex:
    def __init__(self):
        self._index = Bm25Index()
        self._number_of: dict[str, int] = {}          # slug -> its live entry
        self._slug_of: dict[int, str] = {}            # entry -> slug (live entries only)
        self._next = 1
        self._dead = 0

    def __len__(self) -> int:
        return len(self._number_of)

    def put(self, slug: str, title: str, body: str) -> None:
        """Adds a page, or its new text (the old entry becomes a tombstone)."""
        old = self._number_of.pop(slug, None)
        if old is not None:
            self._slug_of.pop(old, None)
            self._dead += 1
        number = self._next
        self._next += 1
        self._index.add(number, " ".join([title] * TITLE_WEIGHT) + "\n" + body)
        self._number_of[slug] = number
        self._slug_of[number] = slug

    def needs_rebuild(self) -> bool:
        total = len(self._number_of) + self._dead
        return total > 0 and self._dead / total > REBUILD_DEAD_SHARE

    def search(self, query: str, top_k: int) -> list[tuple[str, float]]:
        """(slug, score) best first, tombstones skipped."""
        tokens = tokenize(query or "")
        if not tokens or not self._number_of:
            return []
        wanted = top_k + self._dead                                   # every dead entry could rank among the best
        found = []
        for number, score in self._index.search(tokens, wanted):
            slug = self._slug_of.get(number)
            if slug is not None:
                found.append((slug, round(score, 4)))
            if len(found) >= top_k:
                break
        return found
