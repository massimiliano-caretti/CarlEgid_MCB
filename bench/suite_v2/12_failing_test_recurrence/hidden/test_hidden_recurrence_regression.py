from datetime import date

import pytest

from planner.dates import add_months
from planner.recurrence import Rule, occurrences


def test_daily_weekly_unchanged():
    assert list(occurrences(Rule(date(2024, 2, 27), "daily", count=4))) == [
        date(2024, 2, 27), date(2024, 2, 28), date(2024, 2, 29), date(2024, 3, 1)]
    assert list(occurrences(Rule(date(2024, 1, 1), "weekly", interval=2, until=date(2024, 1, 29)))) == [
        date(2024, 1, 1), date(2024, 1, 15), date(2024, 1, 29)]


def test_add_months_unchanged():
    assert add_months(date(2024, 1, 31), 1) == date(2024, 2, 29)
    assert add_months(date(2024, 11, 30), 3) == date(2025, 2, 28)
    assert add_months(date(2024, 3, 31), -1) == date(2024, 2, 29)


def test_limits():
    assert len(list(occurrences(Rule(date(2024, 1, 1), "daily"), limit=7))) == 7
    with pytest.raises(ValueError):
        Rule(date(2024, 1, 1), "daily", interval=0)
