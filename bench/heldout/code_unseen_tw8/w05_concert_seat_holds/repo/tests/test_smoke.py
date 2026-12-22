from datetime import datetime

from boxoffice import Hall


def test_hold_two_seats():
    hall = Hall(rows=5, seats_per_row=10)
    hold = hall.hold("acct-204", ["A1", "A2"], datetime(2026, 6, 19, 20, 0))
    assert hold.seats == ("A1", "A2")
