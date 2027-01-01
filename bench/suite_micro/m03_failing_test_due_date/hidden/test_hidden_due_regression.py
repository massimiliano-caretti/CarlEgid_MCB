from datetime import date

from billing.due import due_date


def test_other_days():
    assert due_date(date(2024, 3, 1), 4) == date(2024, 3, 5)
    assert due_date(date(2024, 3, 1), 1) == date(2024, 3, 4)
    assert due_date(date(2024, 3, 1), 0) == date(2024, 3, 1)
    assert due_date(date(2024, 2, 26), 30) == date(2024, 3, 27)
