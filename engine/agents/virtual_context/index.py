"""
BM25 index of the archived chunks of a chat (in memory, rebuilt incrementally from the archive).

Tokens are code-aware: an identifier counts whole and by its parts (timeout_ms -> timeout_ms, timeout, ms;
parseConfig -> parseconfig, parse, config), a path whole and by its components, so a query with a symbol, a file
name or an error class finds the chunk that defines or prints it. Pure Python, no extra dependency; the optional
native library (native_tokens.py, PERF-8) gives the very same tokens faster.
"""

from __future__ import annotations

import math
import re
import threading
from collections import Counter, OrderedDict
from itertools import chain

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


# A path can only lie inside a run of path characters ([\w./-]+) holding "/" or a "." with something after it. PERF-8:
# such runs found by the regex itself, no Python test per run: from a run's start (the look-behind), its first [\w-]
# stretch and the dots after it are passed; the next character is "/" or follows a dot exactly when the run holds one
# of the two (a run of words and trailing dots only, "word." or "..", stops there and is skipped)
PATH_RUN = re.compile(r"(?<![\w./-])[\w-]*+\.*+[/\w-][\w./-]*+")
# PATHLIKE's own matches with possessive repeats: giving characters back can never make it match (a shorter [\w.-]
# stretch is followed by one of its own characters, never "/"; a shorter [\w-] stretch by a non-"."; fewer letters
# by a letter, never a \b), so the matches are the same and a failed position costs one pass instead of many
PATHLIKE_FAST = re.compile(r"[\w.-]++(?:/[\w.-]++)++|[\w-]++\.[A-Za-z]{1,5}+\b")
MEMO_WORDS = 50_000                    # distinct words whose expansion is kept (a chat's vocabulary is far smaller)


def _expand(word: str) -> tuple[str, ...]:
    lowered = word.lower()
    if lowered in STOPWORDS or len(lowered) < 2:
        return ()
    if "_" not in word and word.islower():
        return (lowered,)
    parts = [p.lower() for piece in word.split("_") for p in CAMEL.findall(piece)]
    if len(parts) > 1:
        return (lowered, *[p for p in parts if len(p) > 1 and p not in STOPWORDS])
    return (lowered,)


class _Expansions(dict):
    """Each distinct word's tokens, computed on the first lookup (the hits stay in C: map(memo.__getitem__, words))."""

    def __missing__(self, word: str) -> tuple[str, ...]:
        found = _expand(word)
        if len(self) < MEMO_WORDS:
            self[word] = found
        return found


_expansions = _Expansions()


def tokenize_fast(text: str) -> list[str]:
    """
    tokenize_reference's exact tokens, faster (a candidate of the port "tokenize"; tests/unit/core/
    test_ports_contract.py, tests/unit/agents/virtual_context/test_tokenize_same_tokens.py). PATHLIKE runs only on
    the runs of path characters that hold "/" or a "." followed by something (its matches can contain no other
    character, and its final \\b sees a non-word neighbour there as in the text), joined by newlines into one call
    (2026-10-25: 457 -> 199-233 ms for 2000 real chunks). PERF-8 (2026-12-22): those runs found by one regex,
    PATHLIKE with possessive repeats, the words' expansions looked up and chained in C (a missing word computed
    once by _Expansions.__missing__, MEMO_WORDS kept).
    """
    runs = PATH_RUN.findall(text)
    tokens = list(map(str.lower, PATHLIKE_FAST.findall("\n".join(runs)))) if runs else []
    tokens.extend(chain.from_iterable(map(_expansions.__getitem__, WORD.findall(text))))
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
        tokens = tokenize(text)
        counts = Counter(tokens)
        position = len(self.ids)
        self.ids.append(chunk_id)
        self.freqs.append(counts)
        self.lengths.append(len(tokens))                  # the sum of the counts
        self.total_length += len(tokens)
        self.df.update(counts.keys())
        postings = self.postings
        for term in counts:
            found = postings.get(term)
            if found is None:
                postings[term] = [position]
            else:
                found.append(position)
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
