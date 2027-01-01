"""
engine/knowledge/index_search.py dense_order (I217 M1 c): exactly np.argsort(-scores, kind="stable")[:k] for every k,
with ties (duplicated chunks, the masked -2.0 rows) and on large arrays, and faster than the full sort it replaces.
"""

from __future__ import annotations

import time

import numpy as np

from engine.knowledge.index_search import dense_order


def _reference(scores, k):
    return np.argsort(-scores, kind="stable")[:k]


def test_equal_to_the_stable_full_sort_with_ties():
    rng = np.random.default_rng(4)
    for size in (0, 1, 2, 7, 60, 1000):
        values = rng.integers(-3, 4, size).astype(np.float32) / 3          # many ties
        values[rng.random(size) < 0.2] = -2.0                              # masked rows
        for k in (0, 1, 3, 40, size, size + 5):
            assert np.array_equal(dense_order(values, k), _reference(values, k)), (size, k)


def test_equal_on_real_looking_cosines_and_faster_at_scale():
    rng = np.random.default_rng(9)
    scores = rng.standard_normal(500_000).astype(np.float32)
    scores[1000:1010] = scores[5]                                         # a duplicated chunk
    assert np.array_equal(dense_order(scores, 60), _reference(scores, 60))
    start = time.perf_counter()
    for _ in range(3):
        dense_order(scores, 60)
    fast = time.perf_counter() - start
    start = time.perf_counter()
    for _ in range(3):
        np.argsort(-scores)[:60]
    full = time.perf_counter() - start
    assert fast < full
