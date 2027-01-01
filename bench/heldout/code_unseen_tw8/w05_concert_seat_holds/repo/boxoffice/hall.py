"""Seats of the concert hall: rows "A".."<last>", seats 1..seats_per_row, named like "C7" (any case, spaces ignored).

A hold reserves seats for HOLD_MINUTES; it expires at that moment (a hold is valid strictly before `expires`).
Confirming a valid hold sells its seats; releasing it frees them. Seats are free when neither sold nor in a valid
hold. Prices: the PREMIUM_ROWS cost PREMIUM_PRICE, the others STANDARD_PRICE, plus BOOKING_FEE per order, waived
from FEE_FREE_FROM seats.
"""

from __future__ import annotations

import itertools
import string
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

HOLD_MINUTES = 10
MAX_PER_HOLD = 8
PREMIUM_ROWS = "ABC"
PREMIUM_PRICE = Decimal("45.00")
STANDARD_PRICE = Decimal("30.00")
BOOKING_FEE = Decimal("1.50")
FEE_FREE_FROM = 4


class UnknownSeat(KeyError):
    pass


class UnknownHold(KeyError):
    pass


class SeatTaken(RuntimeError):
    pass


class HoldExpired(RuntimeError):
    pass


class TooManySeats(ValueError):
    pass


@dataclass
class Hold:
    id: int
    account: str
    seats: tuple[str, ...]
    expires: datetime

    def valid_at(self, now: datetime) -> bool:
        return now < self.expires


class Hall:
    def __init__(self, rows: int, seats_per_row: int):
        self.rows = string.ascii_uppercase[:rows]
        self.seats_per_row = seats_per_row
        self.sold: dict[str, str] = {}
        self.holds: dict[int, Hold] = {}
        self._ids = itertools.count(1)

    def seat(self, name: str) -> str:
        name = name.replace(" ", "").upper()
        row, number = name[:1], name[1:]
        if row not in self.rows or not number.isdigit() or not 1 <= int(number) <= self.seats_per_row:
            raise UnknownSeat(name)
        return f"{row}{int(number)}"

    def _held(self, now: datetime) -> set[str]:
        return {seat for hold in self.holds.values() if hold.valid_at(now) for seat in hold.seats}

    def free_seats(self, now: datetime) -> list[str]:
        taken = set(self.sold) | self._held(now)
        return [f"{row}{n}" for row in self.rows for n in range(1, self.seats_per_row + 1)
                if f"{row}{n}" not in taken]

    def hold(self, account: str, names: list[str], now: datetime) -> Hold:
        seats = tuple(dict.fromkeys(self.seat(name) for name in names))
        if not seats:
            raise ValueError("a hold needs at least one seat")
        if len(seats) > MAX_PER_HOLD:
            raise TooManySeats(f"at most {MAX_PER_HOLD} seats per hold")
        taken = set(self.sold) | self._held(now)
        clash = [seat for seat in seats if seat in taken]
        if clash:
            raise SeatTaken(", ".join(clash))
        hold = Hold(next(self._ids), account, seats, now + timedelta(minutes=HOLD_MINUTES))
        self.holds[hold.id] = hold
        return hold

    def _hold(self, hold_id: int) -> Hold:
        if hold_id not in self.holds:
            raise UnknownHold(hold_id)
        return self.holds[hold_id]

    def confirm(self, hold_id: int, now: datetime) -> Decimal:
        hold = self._hold(hold_id)
        if not hold.valid_at(now):
            del self.holds[hold_id]
            raise HoldExpired(f"hold {hold_id} expired at {hold.expires:%H:%M}")
        for seat in hold.seats:
            self.sold[seat] = hold.account
        del self.holds[hold_id]
        return self.price(hold.seats)

    def release(self, hold_id: int) -> None:
        self._hold(hold_id)
        del self.holds[hold_id]

    def price(self, seats) -> Decimal:
        total = sum((PREMIUM_PRICE if seat[0] in PREMIUM_ROWS else STANDARD_PRICE for seat in seats), Decimal("0"))
        if len(seats) < FEE_FREE_FROM:
            total += BOOKING_FEE
        return total

    def best_block(self, count: int, now: datetime) -> list[str] | None:
        """The first `count` free seats side by side, front rows first, lowest numbers first (None: no such block)."""
        free = set(self.free_seats(now))
        for row in self.rows:
            for start in range(1, self.seats_per_row - count + 2):
                block = [f"{row}{n}" for n in range(start, start + count)]
                if all(seat in free for seat in block):
                    return block
        return None
