"""
Seed data: the rows of a local file or folder, read through the dataset importer's sources (dataset_import/sources.py:
JSONL / JSON / CSV / TSV / Parquet, and PDF / DOCX / text documents cut into {"text"} records), so a seed reads every
format an import does. A seed table is read once per run and kept in memory (at most MAX_ROWS rows); row i of the
recipe reads seed row i % n ("cycle") or the i-th of a seeded permutation ("shuffle").
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from itertools import islice
from pathlib import Path

from engine.domains.science.mlresearch.dataset_import import sources
from engine.domains.science.mlresearch.dataset_import.tally import Tally

MAX_ROWS = 200_000
HEAD_ROWS = 50                           # rows read to learn the columns (validation)
CHUNK_CHARS = 4000                       # a document seed: characters per text record


def resolve(path: str, base: Path | None) -> Path:
    """The seed's path: absolute, ~, or relative to the recipe's own folder."""
    candidate = Path(str(path)).expanduser()
    return candidate if candidate.is_absolute() or base is None else (base / candidate)


def _records(path: Path, limit: int | None):
    files = sources.resolve(path)
    yield from (row.record for row in sources.rows(files, Tally(), CHUNK_CHARS, limit))


def columns(path: Path) -> list[str]:
    """The columns of the seed's first rows (ImportSourceError when it cannot be read)."""
    seen: dict[str, None] = {}
    for record in islice(_records(path, HEAD_ROWS), HEAD_ROWS):
        seen.update(dict.fromkeys(record))
    return list(seen)


@dataclass
class SeedTable:
    rows: list[dict]
    order: str
    seed: int
    truncated: bool = False

    def __post_init__(self) -> None:
        self.permutation = None
        if self.order == "shuffle" and self.rows:
            self.permutation = list(range(len(self.rows)))
            random.Random(self.seed).shuffle(self.permutation)

    def __len__(self) -> int:
        return len(self.rows)

    def row(self, index: int) -> dict:
        if not self.rows:
            raise ValueError("the seed has no rows")
        position = index % len(self.rows)
        return self.rows[self.permutation[position] if self.permutation else position]


def load(path: Path, order: str, seed: int, limit: int = 0) -> SeedTable:
    """The seed's rows (ImportSourceError when it cannot be read)."""
    cap = min(limit, MAX_ROWS) if limit else MAX_ROWS
    rows = list(islice(_records(path, cap + 1), cap + 1))
    truncated = len(rows) > cap
    return SeedTable(rows[:cap], order, seed, truncated)
