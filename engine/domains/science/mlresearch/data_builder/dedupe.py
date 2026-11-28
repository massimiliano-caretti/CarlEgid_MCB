"""
The dedupe block: a row whose text repeats an EARLIER row's is dropped before the blocks after it run (no model call
is spent on a duplicate). The rows pass the block in their index order (pipeline.py), so the result does not depend
on how many rows ran at once.

  exact  the importer's normalisation (lower case, whitespace collapsed) and digest (dataset_import/dedupe.py)
  near   the importer's near-duplicate primitives (dataset_import/near_index.py), one row at a time: the row's
         one-permutation MinHash signature in 16 LSH bands of 4; the kept rows sharing a band are SCREENED by the
         share of their 64 signature values that agree (vectorised, the importer's SCREEN_MARGIN), and only the
         ones that pass are VERIFIED with the exact Jaccard similarity of the two shingle sets
Memory per kept row: its 64 16-bit fingerprints, its band entries and its normalised text; the shingle sets of the
SHINGLES_KEPT kept rows verified last are kept, the others made again when a pair passes the screen. The final import
(output.py) checks the whole examples again.
"""

from __future__ import annotations

from collections import OrderedDict

import numpy as np

from engine.domains.science.mlresearch import datasets
from engine.domains.science.mlresearch.dataset_import import dedupe as exact_dedupe
from engine.domains.science.mlresearch.dataset_import.near_index import (BINS, FNV_PRIME, MAX_BUCKET, SCREEN_MARGIN,
                                                                         jaccard, shingles, signature)

ROWS_PER_BAND = datasets.MINHASH_PERMUTATIONS // datasets.BANDS
MAX_VERIFIED = 8                       # screened candidates verified per row, the most similar first
SHINGLES_KEPT = 4096                   # the shingle sets of the most recently verified kept rows, kept for the next
LOW16 = np.uint64(0xFFFF)


class StreamingDedupe:
    def __init__(self, mode: str, threshold: float) -> None:
        self.mode, self.threshold = mode, float(threshold)
        self.digests: set[bytes] = set()
        self.bands: dict[tuple[int, int], list[int]] = {}
        self.texts: list[str] = []                         # the kept rows' normalised texts (near mode)
        self.prints = np.empty((256, BINS), dtype=np.uint16)
        self._shingles: OrderedDict[int, np.ndarray] = OrderedDict()

    def _shingles_of(self, index: int) -> np.ndarray:
        found = self._shingles.get(index)
        if found is None:
            found = self._shingles[index] = shingles(self.texts[index])
            if len(self._shingles) > SHINGLES_KEPT:
                self._shingles.popitem(last=False)
        else:
            self._shingles.move_to_end(index)
        return found

    def _keep(self, norm: str, prints: np.ndarray, keys: list[tuple[int, int]]) -> None:
        position = len(self.texts)
        if position == len(self.prints):
            self.prints = np.concatenate([self.prints, np.empty_like(self.prints)])
        self.prints[position] = prints
        self.texts.append(norm)
        for band in keys:
            bucket = self.bands.setdefault(band, [])
            if len(bucket) < MAX_BUCKET:                   # a fuller bucket is a degenerate text, not a group
                bucket.append(position)

    def _near(self, norm: str) -> tuple[str, np.ndarray, list[tuple[int, int]]]:
        hashes = shingles(norm)
        values = signature(hashes)                        # = signatures([norm])[0], from the set made once
        bands = values.reshape(datasets.BANDS, ROWS_PER_BAND)
        key = bands[:, 0].copy()
        for column in range(1, ROWS_PER_BAND):
            key = (key * FNV_PRIME) ^ bands[:, column]
        keys = list(enumerate(key.tolist()))
        prints = (values & LOW16).astype(np.uint16)
        found = {index for band in keys for index in self.bands.get(band, ())}
        if not found:
            return "", prints, keys
        candidates = np.fromiter(found, dtype=np.int64, count=len(found))
        agree = (self.prints[candidates] == prints).mean(axis=1)
        passed = agree >= self.threshold - SCREEN_MARGIN
        if not passed.any():
            return "", prints, keys
        order = np.argsort(-agree[passed], kind="stable")[:MAX_VERIFIED]
        for index in candidates[passed][order].tolist():
            similarity = jaccard(hashes, self._shingles_of(index))
            if similarity >= self.threshold:
                return f"near duplicate of an earlier row (Jaccard {similarity:.2f})", prints, keys
        return "", prints, keys

    def offer(self, text: str) -> str:
        """"" when the row is kept (and remembered), else why it is dropped."""
        norm = exact_dedupe.normalised(str(text))
        digest = exact_dedupe.digest(norm)
        if digest in self.digests:
            return "exact duplicate of an earlier row"
        if self.mode == "near" and norm:
            reason, prints, keys = self._near(norm)
            if reason:
                return reason
            self._keep(norm, prints, keys)
        self.digests.add(digest)
        return ""
