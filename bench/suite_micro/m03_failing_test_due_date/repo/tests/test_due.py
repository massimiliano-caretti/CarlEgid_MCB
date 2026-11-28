from datetime import date

from billing.due import due_date


def test_weekday():
    assert due_date(date(2024, 3, 1), 4) == date(2024, 3, 5)


def test_due_on_saturday():
    assert due_date(date(2024, 3, 1), 1) == date(2024, 3, 4)


def test_due_on_sunday():
    assert due_date(date(2024, 3, 1), 2) == date(2024, 3, 4)
