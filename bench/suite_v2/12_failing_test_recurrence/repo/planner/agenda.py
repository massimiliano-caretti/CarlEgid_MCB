from __future__ import annotations

from datetime import date

from planner.recurrence import Rule, occurrences


def next_dates(rule: Rule, after: date, how_many: int = 3) -> list[date]:
    found = []
    for day in occurrences(rule):
        if day > after:
            found.append(day)
            if len(found) == how_many:
                break
    return found
