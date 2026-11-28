from datetime import date

from planner.agenda import next_dates
from planner.recurrence import Rule, occurrences


def test_monthly_end_of_month():
    rule = Rule(date(2024, 1, 31), "monthly", count=5)
    assert list(occurrences(rule)) == [date(2024, 1, 31), date(2024, 2, 29), date(2024, 3, 31),
                                       date(2024, 4, 30), date(2024, 5, 31)]


def test_monthly_30th_every_two_months():
    rule = Rule(date(2023, 12, 30), "monthly", interval=2, count=4)
    assert list(occurrences(rule)) == [date(2023, 12, 30), date(2024, 2, 29), date(2024, 4, 30), date(2024, 6, 30)]


def test_monthly_until_and_next_dates():
    rule = Rule(date(2023, 1, 31), "monthly", until=date(2023, 6, 1))
    assert list(occurrences(rule))[-2:] == [date(2023, 4, 30), date(2023, 5, 31)]
    assert next_dates(Rule(date(2023, 1, 31), "monthly"), date(2023, 2, 1), 2) == [date(2023, 2, 28), date(2023, 3, 31)]
