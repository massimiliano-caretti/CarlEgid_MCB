"""
The contract of every port (engine/core/ports.py; I217 M5): golden and property cases run against EVERY
implementation that imports (the reference today; a native one the day it is installed), so a faster version is used
only when it gives exactly the reference's results.
"""

from __future__ import annotations

import difflib
import random

import numpy as np
import pytest

from engine.core import ports


def _impls(name):
    return [pytest.param(function, id=label) for label, function in ports.implementations(name)]


def _lcs_dp(a: str, b: str) -> int:
    row = [0] * (len(b) + 1)
    for char in a:
        previous = 0
        for j, other in enumerate(b, 1):
            previous, row[j] = row[j], previous + 1 if char == other else max(row[j], row[j - 1])
    return row[-1]


@pytest.mark.parametrize("lcs", _impls("lcs_length"))
def test_lcs_length_contract(lcs):
    for a, b, expected in (("", "", 0), ("abc", "", 0), ("abcbdab", "bdcaba", 4), ("same", "same", 4),
                           ("è perché", "perche è", 5)):
        assert lcs(a, b) == expected == lcs(b, a)
    rng = random.Random(7)
    for _ in range(300):
        a = "".join(rng.choice("abcd ") for _ in range(rng.randint(0, 40)))
        b = "".join(rng.choice("abcd ") for _ in range(rng.randint(0, 40)))
        assert lcs(a, b) == _lcs_dp(a, b)


@pytest.mark.parametrize("tokenize", _impls("tokenize"))
def test_tokenize_contract(tokenize):
    assert tokenize("parseConfig in engine/core/ports.py and timeout_ms") == [
        "engine/core/ports.py", "parseconfig", "parse", "config", "engine", "core", "ports", "py", "timeout_ms",
        "timeout", "ms"]
    assert tokenize("") == [] and tokenize("il la di") == []
    reference = ports.implementations("tokenize")[0][1]
    rng = random.Random(3)
    alphabet = "aZ_b/9.c "
    for _ in range(200):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 60)))
        assert tokenize(text) == reference(text)


@pytest.mark.parametrize("dense_order", _impls("dense_order"))
def test_dense_order_contract(dense_order):
    rng = np.random.default_rng(5)
    for size, k in ((0, 3), (5, 0), (5, 10), (1000, 1), (1000, 50), (20, 20)):
        scores = rng.integers(0, 6, size).astype(np.float32)        # many ties: the order by position matters
        assert dense_order(scores, k).tolist() == np.argsort(-scores, kind="stable")[:max(k, 0)].tolist()


@pytest.mark.parametrize("matched", _impls("matched_chars"))
def test_matched_chars_contract(matched):
    for a, b, expected in (("", "", 0), ("abc", "", 0), ("abcd", "bcde", 3), ("same", "same", 4),
                           ("è perché", "perche è", 5), ("a\ud800b", "a\ud800c", 2), ("ab😄c", "ab😄d", 3)):
        assert matched(a, b) == expected
    rng = random.Random(11)
    for _ in range(300):
        a = "".join(rng.choice("abcd ") for _ in range(rng.randint(0, 40)))
        b = "".join(rng.choice("abcd ") for _ in range(rng.randint(0, 40)))
        blocks = difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks()
        assert matched(a, b) == sum(block.size for block in blocks)
        if a or b:          # the echo guard's ratio from the count: difflib's float exactly
            assert 2.0 * matched(a, b) / (len(a) + len(b)) == difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


@pytest.mark.parametrize("signatures", _impls("minhash_signatures"))
def test_minhash_signatures_contract(signatures):
    from engine.domains.science.mlresearch.dataset_import import near_index

    rng = random.Random(13)
    texts = ["", "a", "abcd", "abcde", "字😄 é", "the same row", "the same row"]
    texts += ["".join(rng.choice("ab cd字é😄") for _ in range(rng.randint(0, 300))) for _ in range(120)]
    values = signatures(texts)
    assert values.dtype == np.uint64 and values.shape == (len(texts), near_index.BINS)
    for row, text in zip(values, texts):
        assert (row == near_index.signature(near_index.shingles(text))).all()
    assert signatures([]).shape == (0, near_index.BINS)
    with pytest.raises(UnicodeEncodeError):          # the strict encoding of the reference
        signatures(["a\ud800b"])


@pytest.mark.parametrize("cosine_rows", _impls("cosine_rows"))
def test_cosine_rows_contract(cosine_rows):
    from engine.domains.framework.similarity import Vector, VectorRows, cosine

    rng = random.Random(17)
    for width in (0, 1, 3, 64, 1024):
        query = Vector(rng.uniform(-1.0, 1.0) for _ in range(width))
        vectors = [Vector(rng.gauss(0.0, 0.05) for _ in range(width)) for _ in range(25)]
        vectors += [Vector([0.0] * width), Vector(vectors[0])]           # a zero vector, a tie
        rows = VectorRows(vectors)
        assert cosine_rows(query, rows) == [cosine(query, vector) for vector in vectors]
    mixed = VectorRows([Vector([1, 2, 3]), Vector([1.0, 2.0]), [0.5, 0.25, 4.0]])   # ints, widths, a plain list
    query = Vector([0.5, -1.0, 2.0])
    assert cosine_rows(query, mixed) == [cosine(query, vector) for vector in mixed.vectors]
    assert cosine_rows(query, VectorRows()) == []


def test_the_reference_is_forced_and_reported(monkeypatch):
    monkeypatch.setenv(ports.REFERENCE_ENV, "1")
    ports.forget()
    try:
        assert set(ports.in_use().values()) == {"not used yet"}               # the read-out imports nothing
        assert ports.resolve("lcs_length") is ports.implementations("lcs_length")[0][1]
        assert ports.in_use()["lcs_length"] == "reference"
    finally:
        ports.forget()
