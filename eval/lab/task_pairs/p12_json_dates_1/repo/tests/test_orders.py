from datetime import date

from report.orders import order


def test_order():
    assert order(1, date(2026, 1, 2))["number"] == 1
