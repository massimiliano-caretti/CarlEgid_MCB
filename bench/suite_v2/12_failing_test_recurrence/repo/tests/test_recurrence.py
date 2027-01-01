from datetime import date

import pytest

from planner.agenda import next_dates
from planner.recurrence import Rule, occurrences


def test_weekly():
    rule = Rule(date(2024, 1, 1), "weekly", count=3)
    assert list(occurrences(rule)) == [date(2024, 1, 1), date(2024, 1, 8), date(2024, 1, 15)]


def test_monthly_simple():
    rule = Rule(date(2024, 1, 15), "monthly", count=3)
    assert list(occurrences(rule)) == [date(2024, 1, 15), date(2024, 2, 15), date(2024, 3, 15)]


def test_monthly_end_of_month():
    rule = Rule(date(2024, 1, 31), "monthly", count=5)
    assert list(occurrences(rule)) == [date(2024, 1, 31), date(2024, 2, 29), date(2024, 3, 31),
                                       date(2024, 4, 30), date(2024, 5, 31)]


def test_invalid():
    with pytest.raises(ValueError):
        Rule(date(2024, 1, 1), "yearly")


def test_next_dates():
    rule = Rule(date(2024, 1, 1), "daily", interval=2)
    assert next_dates(rule, date(2024, 1, 4)) == [date(2024, 1, 5), date(2024, 1, 7), date(2024, 1, 9)]
