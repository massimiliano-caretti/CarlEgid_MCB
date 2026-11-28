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
    current = rule.start
    produced = 0
    while produced < limit:
        if rule.count is not None and produced >= rule.count:
            return
        if rule.until is not None and current > rule.until:
            return
        yield current
        produced += 1
        current = _next(rule, current)


def _next(rule: Rule, current: date) -> date:
    if rule.frequency == "daily":
        return current + timedelta(days=rule.interval)
    if rule.frequency == "weekly":
        return current + timedelta(weeks=rule.interval)
    return add_months(current, rule.interval)
