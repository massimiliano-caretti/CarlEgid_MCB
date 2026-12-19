from datetime import date

from ranges.core import booked_days


def test_days():
    days = booked_days(date(2026, 3, 30), date(2026, 4, 1))
    assert days == [date(2026, 3, 30), date(2026, 3, 31), date(2026, 4, 1)]
    assert booked_days(date(2026, 1, 1), date(2026, 1, 1)) == [date(2026, 1, 1)]
