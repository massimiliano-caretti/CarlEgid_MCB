from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from parking import InvalidStay, hourly_rate, parking_fee

MONDAY = datetime(2026, 3, 2)


def at(hour, minute=0, days=0):
    return MONDAY + timedelta(days=days, hours=hour, minutes=minute)


def test_grace_period():
    assert parking_fee(at(10), at(10, 20)) == Decimal("0.00")
    assert parking_fee(at(10), at(10, 18)) == Decimal("0.00")
    assert parking_fee(at(10), at(10, 21)) == Decimal("2.50")
    assert parking_fee(at(10), at(10)) == Decimal("0.00")


def test_day_and_night_rates():
    assert hourly_rate(at(8)) == Decimal("2.50")
    assert hourly_rate(at(19, 59)) == Decimal("2.50")
    assert hourly_rate(at(20)) == Decimal("1.20")
    assert hourly_rate(at(7, 59)) == Decimal("1.20")
    assert parking_fee(at(20), at(20, 30)) == Decimal("1.20")
    assert parking_fee(at(8), at(8, 30)) == Decimal("2.50")
    assert parking_fee(at(22), at(23, 30)) == Decimal("2.40")


def test_every_started_hour_counts():
    assert parking_fee(at(9), at(10)) == Decimal("2.50")
    assert parking_fee(at(9), at(10, 30)) == Decimal("5.00")
    assert parking_fee(at(18), at(21)) == Decimal("6.20")           # 18, 19 day; 20 night


def test_daily_cap_and_several_days():
    assert parking_fee(at(8), at(18)) == Decimal("18.00")           # 10 day hours = 25.00, capped
    assert parking_fee(at(9), at(9, days=1)) == Decimal("18.00")
    assert parking_fee(at(9), at(10, days=2)) == Decimal("38.50")


def test_lost_ticket_and_invalid_stay():
    assert parking_fee(at(9), at(10), lost_ticket=True) == Decimal("40.00")
    with pytest.raises(InvalidStay):
        parking_fee(at(10), at(9))
