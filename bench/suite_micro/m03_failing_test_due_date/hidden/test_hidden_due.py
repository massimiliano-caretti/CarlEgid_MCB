from datetime import date

from billing.due import due_date


def test_sunday():
    assert due_date(date(2024, 3, 1), 2) == date(2024, 3, 4)
    assert due_date(date(2024, 12, 20), 9) == date(2024, 12, 30)
