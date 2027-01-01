from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta


@dataclass(frozen=True)
class Event:
    id: int
    title: str
    start: datetime
    duration_min: int = 60
    tags: frozenset[str] = field(default_factory=frozenset)

    @property
    def end(self) -> datetime:
        return self.start + timedelta(minutes=self.duration_min)


def normalize_tags(tags) -> frozenset[str]:
    return frozenset(t.strip().lower() for t in tags or () if t.strip())
