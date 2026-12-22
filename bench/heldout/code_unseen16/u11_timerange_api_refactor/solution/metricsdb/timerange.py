from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TimeRange:
    """[start, end) in seconds."""
    start: int
    end: int

    def __post_init__(self):
        if self.end < self.start:
            raise ValueError("end is before start")
