"""
The contract of every port (engine/core/ports.py; I217 M5): golden and property cases run against EVERY
implementation that imports (the reference today; a native one the day it is installed), so a faster version is used
only when it gives exactly the reference's results.
"""

from __future__ import annotations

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


def test_the_reference_is_forced_and_reported(monkeypatch):
    monkeypatch.setenv(ports.REFERENCE_ENV, "1")
    ports.forget()
    try:
        assert set(ports.in_use().values()) == {"not used yet"}               # the read-out imports nothing
        assert ports.resolve("lcs_length") is ports.implementations("lcs_length")[0][1]
        assert ports.in_use()["lcs_length"] == "reference"
    finally:
        ports.forget()
