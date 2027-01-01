from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from boxoffice import Hall, HoldExpired, SeatTaken, TooManySeats, UnknownHold, UnknownSeat

NOW = datetime(2026, 6, 19, 20, 0)


def hall():
    return Hall(rows=5, seats_per_row=10)


def test_seat_names():
    h = hall()
    assert h.seat("c7") == "C7" and h.seat(" e 10") == "E10" and h.seat("A01") == "A1"
    for bad in ("F1", "A0", "A11", "7C", ""):
        with pytest.raises(UnknownSeat):
            h.seat(bad)


def test_hold_and_expiry():
    h = hall()
    hold = h.hold("acct-1", ["a1", "A2", "a1"], NOW)
    assert hold.seats == ("A1", "A2") and hold.expires == NOW + timedelta(minutes=10)
    assert "A1" not in h.free_seats(NOW + timedelta(minutes=9))
    assert "A1" in h.free_seats(NOW + timedelta(minutes=10))
    with pytest.raises(SeatTaken):
        h.hold("acct-2", ["A2", "A3"], NOW + timedelta(minutes=5))
    assert h.hold("acct-2", ["A2"], NOW + timedelta(minutes=10)).seats == ("A2",)


def test_seat_count_limits():
    h = hall()
    assert len(h.hold("acct-1", [f"B{n}" for n in range(1, 9)], NOW).seats) == 8
    with pytest.raises(TooManySeats):
        h.hold("acct-2", [f"C{n}" for n in range(1, 10)], NOW)
    with pytest.raises(ValueError):
        h.hold("acct-2", [], NOW)


def test_confirm_sells_and_prices():
    h = hall()
    hold = h.hold("acct-1", ["C1", "D1"], NOW)
    assert h.confirm(hold.id, NOW + timedelta(minutes=9, seconds=59)) == Decimal("76.50")
    assert h.sold == {"C1": "acct-1", "D1": "acct-1"}
    later = NOW + timedelta(hours=1)
    assert "C1" not in h.free_seats(later)
    with pytest.raises(SeatTaken):
        h.hold("acct-2", ["C1"], later)
    with pytest.raises(UnknownHold):
        h.confirm(hold.id, NOW)


def test_confirm_too_late():
    h = hall()
    hold = h.hold("acct-1", ["A5"], NOW)
    with pytest.raises(HoldExpired):
        h.confirm(hold.id, NOW + timedelta(minutes=10))
    assert h.sold == {}


def test_release():
    h = hall()
    hold = h.hold("acct-1", ["E3"], NOW)
    h.release(hold.id)
    assert "E3" in h.free_seats(NOW)
    with pytest.raises(UnknownHold):
        h.release(hold.id)


def test_prices():
    h = hall()
    assert h.price(["A1"]) == Decimal("46.50")
    assert h.price(["C1"]) == Decimal("46.50")
    assert h.price(["D1", "D2", "D3"]) == Decimal("91.50")
    assert h.price(["D1", "D2", "D3", "D4"]) == Decimal("120.00")


def test_best_block():
    h = hall()
    assert h.best_block(3, NOW) == ["A1", "A2", "A3"]
    h.hold("acct-1", [f"A{n}" for n in range(1, 9)], NOW)
    assert h.best_block(2, NOW) == ["A9", "A10"]
    assert h.best_block(3, NOW) == ["B1", "B2", "B3"]
    assert h.best_block(11, NOW) is None
