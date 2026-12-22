from __future__ import annotations

from collections import Counter
from typing import Iterable, Iterator

from logscan.levels import at_least, normalise
from logscan.parse import Record, parse


def records(lines: Iterable[str]) -> Iterator[Record]:
    for line in lines:
        record = parse(line)
        if record is not None:
            yield record


def filter_lines(lines: Iterable[str], min_level: str = "DEBUG", component: str | None = None) -> list[str]:
    """The original lines (without newline) at `min_level` or above, optionally of one component."""
    kept = []
    for line in lines:
        record = parse(line)
        if record is None:
            continue
        if component and record.component != component:
            continue
        if at_least(record.level, min_level):
            kept.append(line.rstrip("\n"))
    return kept


def count_by_level(lines: Iterable[str]) -> dict[str, int]:
    counts = Counter(normalise(record.level) for record in records(lines))
    return dict(sorted(counts.items()))
