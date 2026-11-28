"""
engine/memory/vector_cache.py decode (I217 M1 b): pydantic-core's from_json gives the SAME doubles as json.loads, so
the matrix and every score are bit-identical to before; extreme values and integers included.
"""

from __future__ import annotations

import json
import random

import numpy as np

from engine.memory.vector_cache import EmbeddingMatrixCache


class Rows:
    generation = 0

    def __init__(self, rows):
        self.rows = rows

    def query(self, sql, params=()):
        return [(len(self.rows), float(len(self.rows)))] if "COUNT" in sql else self.rows


def _reference_scores(rows, query):
    matrix = np.asarray([json.loads(row["embedding"]) for row in rows], dtype=np.float64)
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    matrix = np.divide(matrix, norms, out=np.zeros_like(matrix), where=norms > 0)
    vector = np.asarray(query, dtype=np.float64)
    return matrix @ (vector / np.linalg.norm(vector))


def test_scores_are_bit_identical_to_the_json_loads_path():
    rng = random.Random(11)
    values = [5e-324, 1e308, -0.0, 0.1, 1 / 3, 7, -2]
    rows = [{"rowid": i + 1, "id": f"m{i}", "embedding": json.dumps(
        [rng.uniform(-1, 1) * 10 ** rng.randint(-12, 12) for _ in range(61)] + [values[i % len(values)]])}
        for i in range(300)]
    query = [rng.uniform(-1, 1) for _ in range(62)]
    found = EmbeddingMatrixCache(Rows(rows), "memories").scores(None, query)
    assert [row_id for row_id, _ in found] == [row["id"] for row in rows]
    reference = _reference_scores(rows, query)
    assert np.array_equal(np.asarray([score for _, score in found]), reference)


def test_from_json_reads_the_same_doubles_as_json_loads():
    from pydantic_core import from_json

    rng = random.Random(5)
    numbers = [rng.uniform(-1, 1) * 10 ** rng.randint(-300, 300) for _ in range(20000)] + [5e-324, 1e308, 0.1, 3]
    text = json.dumps(numbers)
    assert from_json(text) == json.loads(text)
