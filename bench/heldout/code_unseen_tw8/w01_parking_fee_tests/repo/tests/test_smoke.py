from datetime import datetime
from decimal import Decimal

from parking import parking_fee


def test_one_hour_in_the_morning():
    assert parking_fee(datetime(2026, 3, 2, 9, 0), datetime(2026, 3, 2, 10, 0)) == Decimal("2.50")
