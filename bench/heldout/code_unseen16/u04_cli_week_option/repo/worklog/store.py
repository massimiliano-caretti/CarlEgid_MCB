from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path


@dataclass(frozen=True)
class Entry:
    day: date
    project: str
    minutes: int
    note: str = ""


def parse_line(line: str) -> Entry | None:
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    day, project, minutes, *rest = (part.strip() for part in line.split(",", 3))
    return Entry(date.fromisoformat(day), project, int(minutes), rest[0] if rest else "")


def read(path: str | Path) -> list[Entry]:
    entries = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        entry = parse_line(line)
        if entry is not None:
            entries.append(entry)
    return entries


def append(path: str | Path, entry: Entry) -> None:
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(f"{entry.day.isoformat()},{entry.project},{entry.minutes},{entry.note}\n")
