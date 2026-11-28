from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta


@dataclass(frozen=True)
class Event:
    id: int
    title: str
    start: datetime
    duration_min: int = 60

    @property
    def end(self) -> datetime:
        return self.start + timedelta(minutes=self.duration_min)
