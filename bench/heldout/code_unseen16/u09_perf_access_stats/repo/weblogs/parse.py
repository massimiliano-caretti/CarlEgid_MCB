"""Lines like: 2026-05-04T10:00:01Z 203.0.113.9 GET /shop/cart 200 123ms"""

from __future__ import annotations

from typing import Iterable, Iterator, NamedTuple


class Record(NamedTuple):
    time: str
    ip: str
    method: str
    path: str
    status: int
    ms: int

    @property
    def day(self) -> str:
        return self.time[:10]


def parse_line(line: str) -> Record | None:
    parts = line.split()
    if len(parts) != 6 or not parts[5].endswith("ms"):
        return None
    try:
        return Record(parts[0], parts[1], parts[2], parts[3].split("?")[0], int(parts[4]), int(parts[5][:-2]))
    except ValueError:
        return None


def parse_lines(lines: Iterable[str]) -> Iterator[Record]:
    for line in lines:
        record = parse_line(line)
        if record is not None:
            yield record
