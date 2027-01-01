from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from worklog.store import Entry


@dataclass
class ProjectTotal:
    project: str
    minutes: int
    entries: int

    @property
    def hours(self) -> float:
        return self.minutes / 60


def totals(entries: list[Entry], since: date | None = None, until: date | None = None) -> list[ProjectTotal]:
    """Per project, most hours first (ties by name)."""
    found: dict[str, ProjectTotal] = {}
    for entry in entries:
        if (since and entry.day < since) or (until and entry.day > until):
            continue
        total = found.setdefault(entry.project, ProjectTotal(entry.project, 0, 0))
        total.minutes += entry.minutes
        total.entries += 1
    return sorted(found.values(), key=lambda t: (-t.minutes, t.project))
