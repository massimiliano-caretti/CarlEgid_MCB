"""
Near duplicates with datasets.py's shingles, bands and verification, computed lean enough for 100k+ rows.

  shingles     character 5-shingles of the normalised text (datasets.SHINGLE), hashed to 64 bits (FNV-1a over the code
               points, then murmur3's finaliser so that the top bits are uniform)
  signature    one-permutation MinHash (Shrivastava and Li 2014): each shingle hashed ONCE into one of 64 bins
               (datasets.MINHASH_PERMUTATIONS), the bin keeps its smallest hash, an empty bin takes the next filled
               bin's value offset by the distance (densification by rotation); two signatures agree in a bin with
               probability = the Jaccard similarity, as with 64 separate permutations, for a 64th of the work.
               Rows are signed in batches (one vectorised pass and one np.minimum.at per batch, the empty bins of
               every row filled at once: PERF-12, 2026-12-21); a built carlegid_native signs each row in one pass
  bands        16 LSH bands of 4 values (datasets.BANDS); a pair sharing a band is a candidate
  screen       a candidate whose 64 signature values agree less than threshold - SCREEN_MARGIN is dropped (the share
               estimates the Jaccard similarity with a standard deviation of at most 0.0625: 4 deviations); texts that
               merely share common words fill the buckets with such pairs
  verify       every remaining candidate: the EXACT Jaccard similarity of its two shingle sets >= the threshold
Memory per row: 16 band keys and 64 16-bit fingerprints (192 bytes); the normalised texts wait in a temporary
spill file for the verification. (datasets.leakage() keeps every row's shingle set: measured 14 s and 700 MB for
10k rows of 700 characters; this index: see the import's report timings.)
"""

from __future__ import annotations

import tempfile
from array import array
from pathlib import Path

import numpy as np

from engine.core.ports import resolve
from engine.domains.science.mlresearch import datasets

FNV_OFFSET, FNV_PRIME = np.uint64(0xCBF29CE484222325), np.uint64(0x100000001B3)
FMIX = (np.uint64(0xFF51AFD7ED558CCD), np.uint64(0xC4CEB9FE1A85EC53))     # murmur3's 64-bit finaliser
SHIFT33 = np.uint64(33)
BINS = datasets.MINHASH_PERMUTATIONS
BIN_SHIFT = np.uint64(64 - (BINS.bit_length() - 1))                         # the top 6 bits choose the bin
LOW_BITS = np.uint64((1 << int(BIN_SHIFT)) - 1)
EMPTY = np.uint64(1 << 63)                                                  # above every bin value
ROTATION = np.uint64(0x9E3779B97F4A7C15)                                    # densification offset per bin moved
SCREEN_MARGIN = 0.25
MAX_BUCKET = 500                       # a bigger LSH bucket is a degenerate text, not a duplicate group
ADD_BATCH = 512
SCREEN_CHUNK = 1 << 16                 # candidate pairs screened at a time (bounded memory)
_BIN_STARTS = np.arange(BINS, dtype=np.uint64) << BIN_SHIFT
_BIN_NUMBERS = np.arange(BINS)
_TWICE = np.arange(2 * BINS, dtype=np.int16)                               # small: the running minimum is faster
_BIN_NUMBERS16 = _TWICE[:BINS]


# --------------------------------------------------------------------------- #
# Shingles and signatures
# --------------------------------------------------------------------------- #

def _fnv(codes: np.ndarray, width: int) -> np.ndarray:
    """The 64-bit hash of every window of `width` code points (uint64 arithmetic wraps: FNV-1a, vectorised)."""
    count = codes.size - width + 1
    hashes = codes[:count] ^ FNV_OFFSET                      # in place from here: no temporary per step (PERF-12)
    hashes *= FNV_PRIME
    for offset in range(1, width):
        hashes ^= codes[offset:offset + count]
        hashes *= FNV_PRIME
    shifted = np.empty_like(hashes)
    for multiplier in FMIX:
        hashes ^= np.right_shift(hashes, SHIFT33, out=shifted)
        hashes *= multiplier
    hashes ^= np.right_shift(hashes, SHIFT33, out=shifted)
    return hashes


def _codes(norm: str) -> np.ndarray:
    return np.frombuffer(norm.encode("utf-32-le"), dtype=np.uint32).astype(np.uint64)


def shingles(norm: str) -> np.ndarray:
    """The sorted distinct hashes of the text's character shingles (a text shorter than one: itself)."""
    codes = _codes(norm)
    if not codes.size:
        return np.empty(0, dtype=np.uint64)
    return np.unique(_fnv(codes, min(datasets.SHINGLE, codes.size)))


def jaccard(x: np.ndarray, y: np.ndarray) -> float:
    if not x.size and not y.size:
        return 1.0
    common = np.intersect1d(x, y, assume_unique=True).size
    return common / (x.size + y.size - common)


def _densify(values: np.ndarray) -> np.ndarray:
    """Empty bins (EMPTY) take the next filled bin's value, circularly, offset by the distance."""
    filled = values != EMPTY
    if filled.all():
        return values
    if not filled.any():
        return np.full(BINS, LOW_BITS, dtype=np.uint64)
    full = np.flatnonzero(filled)
    following = np.searchsorted(full, _BIN_NUMBERS)
    following[following == full.size] = 0
    source = full[following]
    return values[source] + ((source - _BIN_NUMBERS) % BINS).astype(np.uint64) * ROTATION


def _densify_rows(values: np.ndarray) -> np.ndarray:
    """_densify() of every row of a (rows, BINS) block at once (PERF-12: the per-row loop was two thirds of the
    signing time of short rows); the next filled bin of each bin is a reversed running minimum over the row twice."""
    filled = values != EMPTY
    partial = ~filled.all(axis=1)
    if not partial.any():
        return values
    block, present = values[partial], filled[partial]
    positions = np.where(np.concatenate([present, present], axis=1), _TWICE, np.int16(2 * BINS))
    following = np.minimum.accumulate(positions[:, ::-1], axis=1)[:, ::-1][:, :BINS]
    dense = np.take_along_axis(block, (following % BINS).astype(np.intp), axis=1)
    dense += (following - _BIN_NUMBERS16).astype(np.uint64) * ROTATION
    dense[~present.any(axis=1)] = LOW_BITS
    values[partial] = dense
    return values


def signature(hashes: np.ndarray) -> np.ndarray:
    """One row's signature from its sorted shingle hashes (the reference of signatures())."""
    values = np.full(BINS, EMPTY, dtype=np.uint64)
    if hashes.size:
        positions = np.searchsorted(hashes, _BIN_STARTS)
        first = hashes[np.minimum(positions, hashes.size - 1)]
        filled = (positions < hashes.size) & ((first >> BIN_SHIFT).astype(np.int64) == _BIN_NUMBERS)
        values[filled] = first[filled] & LOW_BITS
    return _densify(values)


def signatures(norms: list[str]) -> np.ndarray:
    """(rows, 64) signatures of many texts: the minhash_signatures port (engine/core/ports.py), the reference below or
    a built carlegid_native's single pass per row (the same values)."""
    return resolve("minhash_signatures")(norms)


def signatures_reference(norms: list[str]) -> np.ndarray:
    """(rows, 64) signatures of many texts in one vectorised pass; equal to signature(shingles(text)) per row."""
    encoded = [norm.encode("utf-32-le") for norm in norms]
    lengths = np.fromiter((len(e) >> 2 for e in encoded), dtype=np.int64, count=len(encoded))
    out = np.full((len(encoded), BINS), EMPTY, dtype=np.uint64)
    long = lengths >= datasets.SHINGLE
    if long.any():
        codes = np.frombuffer(b"".join(e for e, ok in zip(encoded, long) if ok), dtype=np.uint32).astype(np.uint64)
        sizes = lengths[long]
        hashes = _fnv(codes, datasets.SHINGLE)
        tail = np.arange(datasets.SHINGLE - 1, 0, -1)
        inside = np.ones(hashes.size, dtype=bool)
        inside[(np.cumsum(sizes)[:-1, None] - tail).ravel()] = False     # windows across two rows: the last
        hashes = hashes[inside]                                           # SHINGLE - 1 starts of every row
        row = np.repeat(np.arange(sizes.size), sizes - (datasets.SHINGLE - 1))
        cells = np.full(sizes.size * BINS, EMPTY, dtype=np.uint64)
        np.minimum.at(cells, row * BINS + (hashes >> BIN_SHIFT).astype(np.int64), hashes & LOW_BITS)
        out[long] = _densify_rows(cells.reshape(-1, BINS))
    for index in np.flatnonzero(~long):                        # shorter than one shingle (rare)
        out[index] = signature(shingles(norms[index]))
    return out


# --------------------------------------------------------------------------- #
# The index
# --------------------------------------------------------------------------- #

class NearIndex:
    """Rows added one at a time; pairs() gives every near (not exact) duplicate pair, verified."""

    def __init__(self, threshold: float, folder: Path | None = None) -> None:
        self.rows = BINS // datasets.BANDS
        self.threshold = threshold
        self.keys = array("Q")                     # BANDS band keys per row
        self.prints = array("H")                   # BINS 16-bit signature fingerprints per row
        self.offsets = array("Q", [0])
        self.pending: list[str] = []
        self.spill = tempfile.TemporaryFile(dir=folder)

    def __len__(self) -> int:
        return len(self.offsets) - 1

    def add(self, norm: str) -> None:
        data = norm.encode()
        self.spill.write(data)
        self.offsets.append(self.offsets[-1] + len(data))
        self.pending.append(norm)
        if len(self.pending) >= ADD_BATCH:
            self._sign()

    def _sign(self) -> None:
        if not self.pending:
            return
        values = signatures(self.pending)
        self.pending = []
        bands = values.reshape(len(values), datasets.BANDS, self.rows)
        key = bands[:, :, 0].copy()
        for column in range(1, self.rows):
            key = (key * FNV_PRIME) ^ bands[:, :, column]
        self.keys.frombytes(key.tobytes())
        self.prints.frombytes((values & np.uint64(0xFFFF)).astype(np.uint16).tobytes())

    def _text(self, index: int) -> str:
        self.spill.seek(self.offsets[index])
        return self.spill.read(self.offsets[index + 1] - self.offsets[index]).decode()

    def candidates(self) -> set[tuple[int, int]]:
        """The pairs that share a band and pass the signature screen."""
        self._sign()
        count = len(self)
        keys = np.frombuffer(self.keys, dtype=np.uint64).reshape(count, datasets.BANDS)
        prints = np.frombuffer(self.prints, dtype=np.uint16).reshape(count, BINS)
        found: set[tuple[int, int]] = set()
        for band in range(datasets.BANDS):
            order = np.argsort(keys[:, band], kind="stable")
            edges = np.flatnonzero(np.diff(keys[order, band])) + 1
            starts, ends = np.r_[0, edges], np.r_[edges, count]
            sizes = ends - starts
            pairs = [(order[starts[sizes == 2]], order[starts[sizes == 2] + 1])]   # the common bucket of two
            bigger = (sizes > 2) & (sizes <= MAX_BUCKET)
            for start, end in zip(starts[bigger], ends[bigger]):
                first, second = np.triu_indices(end - start, 1)
                pairs.append((order[start + first], order[start + second]))
            x, y = np.concatenate([p[0] for p in pairs]), np.concatenate([p[1] for p in pairs])
            for chunk in range(0, x.size, SCREEN_CHUNK):
                a, b = x[chunk:chunk + SCREEN_CHUNK], y[chunk:chunk + SCREEN_CHUNK]
                agree = (prints[a] == prints[b]).mean(axis=1) >= self.threshold - SCREEN_MARGIN
                found.update(zip(np.minimum(a[agree], b[agree]).tolist(), np.maximum(a[agree], b[agree]).tolist()))
        return found

    def pairs(self) -> list[tuple[int, int, float]]:
        """(i, j, Jaccard) with i < j above the threshold; identical shingle sets are left to the exact check."""
        if len(self) < 2:
            return []
        found, cached = [], {}
        for x, y in sorted(self.candidates()):
            for index in (x, y):
                if index not in cached:
                    cached[index] = shingles(self._text(index))
            first, second = cached[x], cached[y]
            if first.size == second.size and np.array_equal(first, second):
                continue
            similarity = jaccard(first, second)
            if similarity >= self.threshold:
                found.append((x, y, round(similarity, 3)))
        return found

    def close(self) -> None:
        self.spill.close()
