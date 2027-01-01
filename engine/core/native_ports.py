"""
The native candidates of the ports (engine/core/ports.py) backed by carlegid_native (engine/core/native_library.py):
each takes and returns exactly what its Python reference does and only packs the data for the library (text as
UTF-32 code points, the way Python compares characters; floats as float64 bytes).

Importing this module raises ImportError when the library is not built here: every port then keeps its reference.
"""

from __future__ import annotations

from array import array

from engine.core.native_library import load

_native = load()                          # ImportError: not built, not loadable or another API
BINS = 64                                 # near_index.BINS (datasets.MINHASH_PERMUTATIONS)


def _points(text: str) -> bytes:
    return text.encode("utf-32-le", "surrogatepass")      # lone surrogates are characters for Python too


def lcs_length(a: str, b: str) -> int:
    """echo_guard.lcs_length."""
    return _native.lcs_length(_points(a), _points(b))


def matched_chars(a: str, b: str) -> int:
    """echo_guard.matched_chars_reference."""
    return _native.matched_chars(_points(a), _points(b))


def signatures(norms: list[str]):
    """near_index.signatures_reference (strict UTF-32 like the reference: the same error for a lone surrogate)."""
    import numpy as np

    encoded = [norm.encode("utf-32-le") for norm in norms]
    sizes = array("Q", [len(text) >> 2 for text in encoded])
    packed = _native.signatures(b"".join(encoded), sizes.tobytes())
    return np.frombuffer(packed, dtype=np.uint64).reshape(len(encoded), BINS)


def cosine_rows(query, rows) -> list[float]:
    """similarity.cosine_rows_reference; `rows` a similarity.VectorRows, which packs itself once (and answers with
    the reference itself when its vectors are not one width of floats)."""
    packed = rows.packed(query)
    if packed is None:
        return rows.cosines(query)
    return _native.cosine_rows(*packed)
