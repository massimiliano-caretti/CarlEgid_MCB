"""
The search of find_tools: which tools answer a capability the model asked for ("email", "zip archive",
"hardware_sensors", "meteo").

What others do, and what this keeps (2026-10-24):
  - ToolRet (ACL 2025, 7.6k retrieval tasks over 43k tools) found BM25 a strong baseline that many dense retrievers do
    not beat on tool retrieval; RAG-MCP and MCP-Zero retrieve tool descriptions by embedding similarity; Anthropic's
    tool search tool offers a regex and a BM25 variant. Hybrid retrieval (sparse + dense, fused by rank) is the usual
    answer to "neither alone is reliable", and it is what the document index here already does
    (engine/knowledge/retrieval.rrf_fuse).
  - Here three rankings are fused with Reciprocal Rank Fusion:
      lexical    BM25 over the tool's name (split at "_", counted NAME_WEIGHT times: "hardware_sensors" and "git"
                 are names) and its description; light English plural folding ("emails" = "email")
      keywords   the selector's multilingual request patterns (tool_selector.KEYWORD_TOOLS: "meteo", "promemoria",
                 "posta elettronica"), the vocabulary the descriptions, written in English, do not have
      dense      the similarity of the query to the descriptions' embeddings the selector already holds (one query
                 embedding; skipped when the embeddings are not available)
    A tool is returned only when one ranking really found it (a BM25 match, a keyword match, or a similarity of at
    least DENSE_FLOOR), so a query with no answer still returns nothing.
Measured (scripts/eval/tool_search_eval.py, 189 tools; bench/tools/find_tools_queries.json, 64 find_tools queries /
bench/embeddings/tool_queries.json, 42 user requests):
                         hit@1         hit@5         reciprocal rank   tools returned
  previous (word counts) 0.44 / 0.07   0.64 / 0.24   0.52 / 0.15       5.2 / 9.1      (up to 10)
  bm25 + keywords        0.75 / 0.57   0.94 / 0.90   0.83 / 0.70       4.2 / 4.8      no embeddings: 0.4 ms
  + dense (fused)        0.83 / 0.79   0.95 / 0.95   0.89 / 0.85       4.4 / 4.8      + one query embedding
MAX_RESULTS 5 finds as many as 10 did (0.95 either way on both sets) with half the tools enabled.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Iterable

NAME_WEIGHT = 3              # the name's words count as this many occurrences
K1, B = 1.2, 0.75            # BM25's usual parameters
RRF_K = 60
DENSE_FLOOR = 0.5            # a tool only the embeddings found is returned from this similarity (tool_selector.MIN_SIMILARITY)
MAX_RESULTS = 5            # measured: as many hits as 10 (scripts/eval/tool_search_eval.py), half the tools carried
WORD = re.compile(r"[^\W_]+", re.UNICODE)
# English function words (the descriptions are English): they would match almost every tool
STOPWORDS = frozenset(
    "a an and are as at be by can do for from has in into is it its no not of on one or the then this to use used "
    "with without you your it's only also e.g".split())


def words(text: str) -> list[str]:
    """Lower-cased words, "_" splits ("hardware_sensors" -> hardware, sensors), English plurals folded."""
    found = []
    for word in WORD.findall(text.lower()):
        if len(word) < 2 or word in STOPWORDS:
            continue
        if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
            word = word[:-1]
        found.append(word)
    return found


class LexicalIndex:
    """BM25 over (name, description) pairs; built once per tool list (a few ms for 200 tools)."""

    def __init__(self, tools: Iterable[tuple[str, str]]):
        self.names: list[str] = []
        self._docs: list[Counter] = []
        for name, description in tools:
            self.names.append(name)
            counts = Counter(words(description))
            for word in words(name):
                counts[word] += NAME_WEIGHT
            self._docs.append(counts)
        self._lengths = [sum(doc.values()) for doc in self._docs]
        self._average = (sum(self._lengths) / len(self._lengths)) if self._lengths else 1.0
        frequency = Counter(word for doc in self._docs for word in doc)
        total = len(self._docs)
        self._idf = {word: math.log(1 + (total - n + 0.5) / (n + 0.5)) for word, n in frequency.items()}

    def scores(self, query: str) -> dict[str, float]:
        """{name: BM25 score} of the tools matching at least one query word."""
        terms = [word for word in dict.fromkeys(words(query)) if word in self._idf]
        found: dict[str, float] = {}
        for index, doc in enumerate(self._docs):
            score = 0.0
            norm = K1 * (1 - B + B * self._lengths[index] / self._average)
            for word in terms:
                tf = doc.get(word, 0)
                if tf:
                    score += self._idf[word] * tf * (K1 + 1) / (tf + norm)
            if score:
                found[self.names[index]] = score
        return found


def fuse(rankings: list[list[str]], limit: int = MAX_RESULTS) -> list[str]:
    """Reciprocal Rank Fusion of the rankings (each best first), the best `limit` names."""
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, name in enumerate(dict.fromkeys(ranking), 1):
            scores[name] = scores.get(name, 0.0) + 1.0 / (RRF_K + rank)
    return [name for name, _ in sorted(scores.items(), key=lambda pair: -pair[1])[:limit]]


def ranked(scores: dict[str, float]) -> list[str]:
    return sorted(scores, key=lambda name: -scores[name])


def search(index: LexicalIndex, query: str, allowed: Iterable[str], keywords: Iterable[str],
           similarity: dict[str, float], limit: int = MAX_RESULTS) -> list[str]:
    """The fused ranking of the allowed tools (keywords: the request patterns' matches; similarity: {} = no dense)."""
    allowed = set(allowed)
    lexical = [name for name in ranked(index.scores(query)) if name in allowed]
    keyword = [name for name in keywords if name in allowed]
    dense = [name for name in ranked(similarity) if name in allowed and similarity[name] >= DENSE_FLOOR]
    return fuse([lexical, keyword, dense], limit)


__all__ = ["DENSE_FLOOR", "LexicalIndex", "MAX_RESULTS", "fuse", "ranked", "search", "words"]
