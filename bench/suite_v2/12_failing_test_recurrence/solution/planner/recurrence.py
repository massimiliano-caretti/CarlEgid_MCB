from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Iterator

from planner.dates import add_months

FREQUENCIES = ("daily", "weekly", "monthly")


@dataclass(frozen=True)
class Rule:
    start: date
    frequency: str
    interval: int = 1
    count: int | None = None
    until: date | None = None

    def __post_init__(self) -> None:
        if self.frequency not in FREQUENCIES:
            raise ValueError(f"unknown frequency {self.frequency!r}")
        if self.interval < 1:
            raise ValueError("interval must be at least 1")


def occurrences(rule: Rule, limit: int = 1000) -> Iterator[date]:
    produced = 0
    while produced < limit:
        current = _nth(rule, produced)
        if rule.count is not None and produced >= rule.count:
            return
        if rule.until is not None and current > rule.until:
            return
        yield current
        produced += 1


def _nth(rule: Rule, index: int) -> date:
    """The index-th occurrence, always computed from the start (monthly rules keep the start day)."""
    if rule.frequency == "daily":
        return rule.start + timedelta(days=rule.interval * index)
    if rule.frequency == "weekly":
        return rule.start + timedelta(weeks=rule.interval * index)
    return add_months(rule.start, rule.interval * index)
