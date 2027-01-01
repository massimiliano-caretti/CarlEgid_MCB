"""P2-2: the BM25 of the chat archive reads postings; its results equal the former full scan exactly."""

from __future__ import annotations

import math
import random
from collections import Counter

from engine.agents.virtual_context.index import B, K1, Bm25Index, tokenize

WORDS = "timeout_ms parseConfig weather oxford error engine/llm/backends/ollama_client.py meteo tempo oggi".split()


def full_scan(index: Bm25Index, query_tokens: list[str], top_k: int) -> list[tuple[int, float]]:
    """The search before the postings (every chunk, every term)."""
    count = len(index.ids)
    average = (sum(index.lengths) / count) or 1.0
    terms = Counter(query_tokens)
    scores = []
    for position, freqs in enumerate(index.freqs):
        score = 0.0
        for term, weight in terms.items():
            tf = freqs.get(term)
            if not tf:
                continue
            idf = math.log(1 + (count - index.df[term] + 0.5) / (index.df[term] + 0.5))
            score += weight * idf * tf * (K1 + 1) / (tf + K1 * (1 - B + B * index.lengths[position] / average))
        if score > 0:
            scores.append((index.ids[position], score))
    scores.sort(key=lambda item: item[1], reverse=True)
    return scores[:top_k]


def test_postings_give_the_full_scan_results():
    rng = random.Random(3)
    index = Bm25Index()
    for chunk_id in range(1, 400):
        index.add(chunk_id, " ".join(rng.choice(WORDS + ["filler"] * 6) for _ in range(rng.randint(3, 60))))
    for _ in range(60):
        query = tokenize(" ".join(rng.sample(WORDS, rng.randint(1, 4))))
        assert index.search(query, top_k=40) == full_scan(index, query, 40)
    assert index.search(["absentterm"], 10) == [] and index.total_length == sum(index.lengths)


def test_terms_of_a_chunk_are_tokenized_once():
    index = Bm25Index()
    meta = {"text": "parseConfig failed with timeout_ms"}
    first = index.terms_of(1, meta)
    assert first == frozenset(tokenize(meta["text"])) and index.terms_of(1, meta) is first
