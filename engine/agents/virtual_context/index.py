"""
BM25 index of the archived chunks of a chat (in memory, rebuilt incrementally from the archive).

Tokens are code-aware: an identifier counts whole and by its parts (timeout_ms -> timeout_ms, timeout, ms;
parseConfig -> parseconfig, parse, config), a path whole and by its components, so a query with a symbol, a file
name or an error class finds the chunk that defines or prints it. Pure Python, no extra dependency.
"""

from __future__ import annotations

import math
import re
import threading
from collections import Counter, OrderedDict

from engine.core.ports import resolve

K1 = 1.4
B = 0.75
MAX_INDEXES = 32                       # chats whose index stays in memory
WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+(?:\.\d+)*")
PATHLIKE = re.compile(r"[\w.-]+(?:/[\w.-]+)+|[\w-]+\.[A-Za-z]{1,5}\b")
CAMEL = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")
STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "to", "in", "is", "it", "for", "on", "with", "as", "at", "by", "be", "this",
    "that", "from", "are", "was", "if", "not", "no", "self", "none", "true", "false", "return", "def", "class",
    "import", "line", "lines", "il", "la", "di", "che", "e", "un", "una", "per", "con", "del", "della",
}


def tokenize(text: str) -> list[str]:
    """The port "tokenize" (engine/core/ports.py): tokenize_reference unless a faster implementation passes its contract."""
    return resolve("tokenize")(text)


RUN = re.compile(r"[\w./-]+")          # a path can only lie inside such a run, holding "/" or a "." with text after
MEMO_WORDS = 50_000                    # distinct words whose expansion is kept (a chat's vocabulary is far smaller)
_expansions: dict[str, tuple[str, ...]] = {}


def _expand(word: str) -> tuple[str, ...]:
    lowered = word.lower()
    if lowered in STOPWORDS or len(lowered) < 2:
        return ()
    found = [lowered]
    if "_" in word or not word.islower():
        parts = [p.lower() for piece in word.split("_") for p in CAMEL.findall(piece)]
        if len(parts) > 1:
            found += [p for p in parts if len(p) > 1 and p not in STOPWORDS]
    return tuple(found)


def tokenize_fast(text: str) -> list[str]:
    """
    tokenize_reference's exact tokens, 2.2x faster (a candidate of the port "tokenize"; tests/unit/core/
    test_ports_contract.py): PATHLIKE runs only inside the runs of path characters that hold "/" or a "." followed by
    something (its matches can contain no other character, and its final \\b sees the same neighbour), instead of at
    every position of the text (266 of 425 ms on 2000 real archive chunks); each distinct word's expansion is
    computed once (MEMO_WORDS). Measured 2026-10-25 on the owner's 2914 archive chunks: 457 -> 199-233 ms for
    2000 chunks, 0 differences there and on 20000 random texts.
    """
    tokens: list[str] = []
    for run in RUN.findall(text):
        if "/" in run or "." in run.rstrip("."):
            tokens.extend(match.lower() for match in PATHLIKE.findall(run))
    expansions = _expansions
    for word in WORD.findall(text):
        found = expansions.get(word)
        if found is None:
            found = _expand(word)
            if len(expansions) < MEMO_WORDS:
                expansions[word] = found
        tokens.extend(found)
    return tokens


def tokenize_reference(text: str) -> list[str]:
    tokens: list[str] = []
    for match in PATHLIKE.finditer(text):
        tokens.append(match.group(0).lower())
    for word in WORD.findall(text):
        lowered = word.lower()
        if lowered in STOPWORDS or len(lowered) < 2:
            continue
        tokens.append(lowered)
        parts = [p.lower() for piece in word.split("_") for p in CAMEL.findall(piece)] if ("_" in word or not word.islower()) else []
        if len(parts) > 1:
            tokens += [p for p in parts if len(p) > 1 and p not in STOPWORDS]
    return tokens


class Bm25Index:
    """
    Inverted postings (P2-2, 2026-10-24): a search reads only the chunks holding a query term, not every chunk per
    term (5000 real chunks: 10.3 ms a query before). The scores and their order are the ones of the full scan: each
    chunk sums its terms in the query's order and ties keep the archive order.
    """

    def __init__(self):
        self.ids: list[int] = []
        self.freqs: list[Counter] = []
        self.lengths: list[int] = []
        self.df: Counter = Counter()
        self.postings: dict[str, list[int]] = {}          # term -> positions of the chunks holding it, in order
        self.total_length = 0
        self.last_id = 0

    def add(self, chunk_id: int, text: str) -> None:
        counts = Counter(tokenize(text))
        position = len(self.ids)
        self.ids.append(chunk_id)
        self.freqs.append(counts)
        self.lengths.append(sum(counts.values()))
        self.total_length += self.lengths[-1]
        self.df.update(counts.keys())
        for term in counts:
            self.postings.setdefault(term, []).append(position)
        self.last_id = max(self.last_id, chunk_id)

    def search(self, query_tokens: list[str], top_k: int = 20) -> list[tuple[int, float]]:
        """(chunk id, score) best first."""
        if not self.ids or not query_tokens:
            return []
        count = len(self.ids)
        average = (self.total_length / count) or 1.0
        terms = Counter(query_tokens)
        scores: dict[int, float] = {}
        for term, weight in terms.items():
            positions = self.postings.get(term)
            if not positions:
                continue
            idf = math.log(1 + (count - self.df[term] + 0.5) / (self.df[term] + 0.5))
            for index in positions:
                tf = self.freqs[index][term]
                scores[index] = scores.get(index, 0.0) + weight * idf * tf * (K1 + 1) / (
                    tf + K1 * (1 - B + B * self.lengths[index] / average))
        ranked = [(self.ids[index], score) for index, score in sorted(scores.items()) if score > 0]
        ranked.sort(key=lambda item: item[1], reverse=True)
        return ranked[:top_k]

    def terms_of(self, chunk_id: int, meta: dict) -> frozenset:
        """The distinct words of a chunk's text (min_words of the search), tokenized once and kept with its meta."""
        terms = meta.get("_terms")
        if terms is None:
            terms = meta["_terms"] = frozenset(tokenize(meta["text"]))
        return terms


class IndexCache:
    """
    One BM25 index per chat, kept in memory and extended with the chunks archived since the last search. The callers
    run get() in a thread (a first search of a long chat tokenises its whole archive: up to 291 ms on the event loop,
    2026-10-24); the lock keeps two searches of one chat from adding the same chunks twice.
    """

    def __init__(self):
        self._indexes: "OrderedDict[str, Bm25Index]" = OrderedDict()
        self._lock = threading.Lock()

    def get(self, conversation_id: str, archive) -> tuple[Bm25Index, dict[int, dict]]:
        with self._lock:
            return self._get(conversation_id, archive)

    def _get(self, conversation_id: str, archive) -> tuple[Bm25Index, dict[int, dict]]:
        index = self._indexes.get(conversation_id)
        if index is None:
            index = self._indexes[conversation_id] = Bm25Index()
            index.meta = {}
            while len(self._indexes) > MAX_INDEXES:
                self._indexes.popitem(last=False)
        elif index.ids and _shrunk(archive, conversation_id, index):
            # A deleted (edited/regenerated) message took its archived chunks with it (ON DELETE CASCADE): the index
            # only grows, so it is rebuilt or the recall would bring the deleted branch back (review 2026-10-29)
            index = self._indexes[conversation_id] = Bm25Index()
            index.meta = {}
        self._indexes.move_to_end(conversation_id)
        for chunk in archive.chunks(conversation_id, after_id=index.last_id):
            index.add(chunk["id"], f"{chunk.get('label') or ''} {chunk.get('path') or ''}\n{chunk['text']}")
            index.meta[chunk["id"]] = chunk
        return index, index.meta

    def forget(self, conversation_id: str) -> None:
        with self._lock:
            self._indexes.pop(conversation_id, None)


def _shrunk(archive, conversation_id: str, index: Bm25Index) -> bool:
    """True when the archive holds fewer of the indexed chunks than the index (some were deleted since)."""
    count = getattr(archive, "chunk_count", None)
    return count is not None and count(conversation_id, index.last_id) < len(index.ids)
