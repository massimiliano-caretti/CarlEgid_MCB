"""Temporary seat holds for a small theatre box office.

A customer puts a seat on hold while paying. The hold expires after
`hold_minutes`; a hold is expired from the exact moment `expires` is reached.
A held seat can be confirmed (sold) only by the customer holding it and only
before it expires. Every method takes the current time as `now`.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Iterable

MAX_EXTENSION_MINUTES = 5


class HoldError(Exception):
    """An operation the box office refuses."""


@dataclass
class Hold:
    seat: str
    holder: str
    expires: datetime
    extended: bool = False

    def is_expired(self, now: datetime) -> bool:
        return now >= self.expires


class SeatMap:
    def __init__(self, seats: Iterable[str], hold_minutes: int = 10, max_holds_per_person: int = 4) -> None:
        self._seats = list(dict.fromkeys(seats))
        self.hold_minutes = hold_minutes
        self.max_holds_per_person = max_holds_per_person
        self._holds: dict[str, Hold] = {}
        self._sold: dict[str, str] = {}

    def _active_hold(self, seat: str, now: datetime) -> Hold | None:
        hold = self._holds.get(seat)
        if hold is None or hold.is_expired(now):
            return None
        return hold

    def holds_of(self, who: str, now: datetime) -> list[str]:
        return sorted(s for s, h in self._holds.items() if h.holder == who and not h.is_expired(now))

    def hold(self, seat: str, who: str, now: datetime) -> Hold:
        if seat not in self._seats:
            raise HoldError(f"no seat {seat}")
        if seat in self._sold:
            raise HoldError(f"seat {seat} is sold")
        current = self._active_hold(seat, now)
        if current is not None and current.holder != who:
            raise HoldError(f"seat {seat} is held by someone else")
        if current is None and len(self.holds_of(who, now)) >= self.max_holds_per_person:
            raise HoldError("too many seats on hold")
        hold = Hold(seat, who, now + timedelta(minutes=self.hold_minutes))
        self._holds[seat] = hold
        return hold

    def extend(self, seat: str, who: str, now: datetime, minutes: int) -> datetime:
        """Extend a live hold once, by at most MAX_EXTENSION_MINUTES."""
        hold = self._active_hold(seat, now)
        if hold is None or hold.holder != who:
            raise HoldError(f"no live hold on {seat} for {who}")
        if hold.extended:
            raise HoldError("a hold can be extended only once")
        if minutes < 1 or minutes > MAX_EXTENSION_MINUTES:
            raise HoldError(f"extension must be 1..{MAX_EXTENSION_MINUTES} minutes")
        hold.expires += timedelta(minutes=minutes)
        hold.extended = True
        return hold.expires

    def confirm(self, seat: str, who: str, now: datetime) -> None:
        hold = self._active_hold(seat, now)
        if hold is None:
            raise HoldError(f"no live hold on {seat}")
        if hold.holder != who:
            raise HoldError(f"seat {seat} is held by someone else")
        del self._holds[seat]
        self._sold[seat] = who

    def release(self, seat: str, who: str) -> None:
        hold = self._holds.get(seat)
        if hold is None or hold.holder != who:
            raise HoldError(f"{who} holds no seat {seat}")
        del self._holds[seat]

    def release_expired(self, now: datetime) -> list[str]:
        """Drop expired holds; return their seats in seat order."""
        gone = [seat for seat, hold in self._holds.items() if hold.is_expired(now)]
        for seat in gone:
            del self._holds[seat]
        return sorted(gone)

    def available(self, now: datetime) -> list[str]:
        """Seats neither sold nor under a live hold, in the order given."""
        return [
            seat
            for seat in self._seats
            if seat not in self._sold and self._active_hold(seat, now) is None
        ]

    def sold_to(self, who: str) -> list[str]:
        return sorted(seat for seat, buyer in self._sold.items() if buyer == who)
