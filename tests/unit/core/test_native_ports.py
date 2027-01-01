"""
carlegid_native (engine/core/native_library.py, native/carlegid_native; PERF-9, PERF-12, PERF-13 of 2026-12-21,
PERF-8 of 2026-12-22)
against the Python references on many random inputs: the same integers, the same uint64 signatures, the same floats
bit for bit. Skipped cleanly when the library is not built here (python scripts/install/build_native.py); the
loader's own rules (not built, another API, CARLEGID_REFERENCE_PORTS=1) are checked either way.
"""

from __future__ import annotations

import math
import os
import random
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from engine.core import native_library, ports

ROOT = Path(__file__).resolve().parents[3]


def _native():
    try:
        from engine.core import native_ports
    except ImportError:
        pytest.skip("carlegid_native is not built here (python scripts/install/build_native.py)")
    return native_ports


ALPHABETS = ("ab", "abc ", "aZé²Ω😄\x00\u0301", " abcdefghij", "日本語中文한국어 ")


def _pairs(rng: random.Random, count: int, longest: int):
    for index in range(count):
        alphabet = ALPHABETS[index % len(ALPHABETS)]
        a = "".join(rng.choices(alphabet, k=rng.randrange(longest)))
        b = "".join(rng.choices(alphabet, k=rng.randrange(longest)))
        if index % 3 == 1:
            b = a[: len(a) // 2] + "!" + a[len(a) // 2:]          # near-identical: the exact matcher's case
        elif index % 3 == 2 and a:
            cut = rng.randrange(len(a))
            b = a[:cut] + a[cut + 1:] + rng.choice(alphabet)
        yield a, b


def test_echo_guard_counts_are_the_references():
    from engine.agents.loop import echo_guard

    native = _native()
    rng = random.Random(9)
    for a, b in _pairs(rng, 3000, 160):
        assert native.lcs_length(a, b) == echo_guard.lcs_length(a, b)
        assert native.matched_chars(a, b) == echo_guard.matched_chars_reference(a, b)
    for a, b in (("a\ud800b\udfff", "\ud800ab\udfff"), ("", ""), ("x", ""), ("", "y")):     # lone surrogates, empty
        assert native.lcs_length(a, b) == echo_guard.lcs_length(a, b)
        assert native.matched_chars(a, b) == echo_guard.matched_chars_reference(a, b)


def test_long_and_adversarial_texts_stay_exact():
    """Long near-copies (the echo), many distinct code points (sparse LCS masks: memory bounded), long repeats."""
    from engine.agents.loop import echo_guard

    native = _native()
    rng = random.Random(10)
    for size in (1000, 4000):
        base = "".join(rng.choices("the and of to garden river light ", k=size))
        copy = list(base)
        for _ in range(20):
            at = rng.randrange(len(copy))
            copy[at:at + rng.randrange(4)] = rng.choices("xyz", k=rng.randrange(4))
        copy = "".join(copy)
        distinct = "".join(chr(0x4E00 + rng.randrange(20000)) for _ in range(size))
        changed = "".join(chr(0x4E00 + rng.randrange(20000)) if rng.random() < 0.3 else c for c in distinct)
        for a, b in ((base, copy), (distinct, changed), ("ab" * (size // 2), "ba" * (size // 2)), ("a" * size, "a" * 7)):
            assert native.lcs_length(a, b) == echo_guard.lcs_length(a, b)
            assert native.matched_chars(a, b) == echo_guard.matched_chars_reference(a, b)


def test_similarity_is_the_same_float_with_either_port(monkeypatch):
    from engine.agents.loop import echo_guard

    _native()
    rng = random.Random(12)
    pairs = list(_pairs(rng, 600, 200))
    found = {}
    for forced in ("1", "0"):
        monkeypatch.setenv(ports.REFERENCE_ENV, forced)
        ports.forget()
        found[forced] = [echo_guard.similarity(a, b) for a, b in pairs]
    ports.forget()
    assert found["1"] == found["0"]
    assert sum(value >= echo_guard.ECHO_SIMILARITY for value in found["0"]) > 50     # the exact matcher ran


def test_signatures_are_the_reference_ones():
    from engine.domains.science.mlresearch.dataset_import import near_index

    native = _native()
    rng = random.Random(13)
    rows = 0
    for batch in range(80):
        alphabet = ALPHABETS[batch % len(ALPHABETS)]
        texts = ["".join(rng.choices(alphabet, k=rng.randrange(rng.choice((7, 40, 400)))))
                 for _ in range(rng.choice((1, 3, 64, 300)))]
        if batch % 4 == 0:
            texts = [rng.choice(texts[:2]) for _ in texts]                  # duplicate-heavy
        got, expected = native.signatures(texts), near_index.signatures_reference(texts)
        assert got.dtype == expected.dtype and got.shape == expected.shape and np.array_equal(got, expected)
        rows += len(texts)
    assert rows > 5000
    assert native.signatures([]).shape == near_index.signatures_reference([]).shape
    with pytest.raises(UnicodeEncodeError):
        native.signatures(["a\ud800"])


def _same_float(x: float, y: float) -> bool:
    return (x == y and math.copysign(1.0, x) == math.copysign(1.0, y)) or (math.isnan(x) and math.isnan(y))


def test_cosines_are_the_reference_floats_bit_for_bit():
    """CPython 3.12's sum() of floats is compensated (Neumaier); the native sum must round exactly the same way,
    including overflow to infinity (the compensation is then left out) and zero vectors."""
    from engine.domains.framework.similarity import Vector, VectorRows

    native = _native()
    rng = random.Random(14)

    def vector(width: int, kind: int) -> list[float]:
        if kind == 0:
            return [rng.uniform(-1.0, 1.0) for _ in range(width)]
        if kind == 1:
            return [rng.gauss(0.0, 1.0) * 10.0 ** rng.randrange(-300, 300) for _ in range(width)]
        if kind == 2:
            return [0.0] * width
        if kind == 3:
            return [rng.choice((0.5, -0.5, 1.0, 0.25, -0.0)) for _ in range(width)]   # many exact ties
        return [rng.uniform(-1e154, 1e154) for _ in range(width)]                       # sums overflow

    compared = 0
    for trial in range(600):
        width = rng.choice((0, 1, 2, 17, 384, 1024))
        query = Vector(vector(width, trial % 5))
        rows = VectorRows([Vector(vector(width, rng.randrange(5))) for _ in range(rng.randrange(0, 20))])
        expected, got = rows.cosines(query), native.cosine_rows(query, rows)
        assert len(got) == len(expected) and all(map(_same_float, got, expected))
        compared += len(got)
    assert compared > 4000


def test_rows_that_are_not_one_width_of_floats_use_the_reference():
    from engine.domains.framework.similarity import Vector, VectorRows

    native = _native()
    query = Vector([0.5, 0.25, 1.0])
    for rows in (VectorRows([Vector([1, 2, 3]), Vector([1.0, 2.0, 3.0])]),        # ints multiply as ints
                 VectorRows([Vector([1.0, 2.0]), Vector([1.0, 2.0, 3.0])])):       # map(mul) stops at the shorter
        assert rows.packed(query) is None and native.cosine_rows(query, rows) == rows.cosines(query)
    rows = VectorRows([Vector([1.0, 2.0, 3.0])])
    assert rows.packed(Vector([1.0, 2.0])) is None and rows.packed(Vector([1, 2.0, 3.0])) is None


# Glued to the words: separators beyond Latin-1 (curly quote, euro, dash, emoji, joiner, combining accent, lone
# surrogate: native, as "?"); one text in six also gets a letter beyond it (Greek, CJK: tokenize_fast)
ENDINGS = ("", ".", "/", "_", "-", "(", "ÿ", "ß", "\u2019", "\u20ac", "\u2014", "\U0001f600", "\u200d", "\u0301",
           "\ud800")


def test_archive_tokens_are_the_references():
    """The archive tokenizer: natively when every letter and digit is Latin-1 (all 256 characters, code, Italian;
    other characters only separate), by tokenize_fast for the others (CJK, Greek final sigma, the Kelvin sign);
    always the reference's tokens."""
    from engine.agents.virtual_context.index import tokenize_reference

    _native()
    try:
        from engine.agents.virtual_context import native_tokens as native
    except ImportError:
        pytest.skip("carlegid_native was built before PERF-8 (python scripts/install/build_native.py)")
    rng = random.Random(15)
    latin = "".join(chr(code) for code in range(256))
    pieces = ("parseConfig", "timeout_ms", "HTTPServerError", "engine/core/ports.py", "a.b.py", "ab.cdefgh.py",
              "v1.2.3", "perché", "città", "Straße.py", "ªº", "µs", "x²", "½", "×", "\xad", "1..2", "word.", "a//b", "il", "la")
    texts = [latin, "", " ", "il la di", "ΣΑΣ.py", "東京/data.py", "😀 parseConfig", "\u212a.py", "a\ud800b.py"]
    for _ in range(3000):
        if rng.random() < 0.3:
            texts.append("".join(rng.choice(latin) for _ in range(rng.randrange(60))))
        else:
            text = " ".join(rng.choice(pieces) + rng.choice(ENDINGS) for _ in range(20))
            texts.append(text + rng.choice(("\u03a9", "\u6570/x.py", "\u212a")) if rng.random() < 0.16 else text)
    for text in texts:
        assert native.tokenize(text) == tokenize_reference(text), text
    assert sum(native.WIDE_WORD.search(text) is None for text in texts) > 2000          # most went native


def test_not_built_or_another_api_is_an_import_error(monkeypatch, tmp_path):
    monkeypatch.setattr(native_library, "_loaded", None)
    monkeypatch.setenv(native_library.ENV_LIBRARY, str(tmp_path / "absent.so"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    with pytest.raises(ImportError):
        native_library.load()
    assert native_library.status() == {"built": False, "path": str(native_library.default_path())}
    broken = tmp_path / "broken.abi3.so"
    broken.write_bytes(b"not a library")
    monkeypatch.setenv(native_library.ENV_LIBRARY, str(broken))
    with pytest.raises(ImportError):
        native_library.load()


def test_the_references_are_forced_in_a_fresh_process():
    script = ("from engine.core import ports\n"
              "from engine.agents.loop.echo_guard import similarity\n"
              "similarity('a near copy of the answer', 'a near copy of the answer!')\n"
              "print(ports.in_use()['matched_chars'], ports.in_use()['lcs_length'])\n")
    done = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, timeout=120,
                          env={**os.environ, ports.REFERENCE_ENV: "1"})
    assert done.returncode == 0, done.stderr[-2000:]
    assert done.stdout.split() == ["reference", "reference"]
