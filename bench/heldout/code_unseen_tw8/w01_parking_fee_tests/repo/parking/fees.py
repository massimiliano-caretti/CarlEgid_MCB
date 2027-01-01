"""Garage fees: 20 free minutes, then every started hour at the day or night rate of the hour it starts in;
each full 24 hours costs the daily cap, the rest at most the cap again. A lost ticket is a flat fee."""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from decimal import Decimal

GRACE = timedelta(minutes=20)
DAY_RATE = Decimal("2.50")
NIGHT_RATE = Decimal("1.20")
DAILY_CAP = Decimal("18.00")
LOST_TICKET = Decimal("40.00")
DAY_START, DAY_END = 8, 20
ONE_DAY = timedelta(hours=24)


class InvalidStay(ValueError):
    pass


def hourly_rate(start: datetime) -> Decimal:
    return DAY_RATE if DAY_START <= start.hour < DAY_END else NIGHT_RATE


def parking_fee(entry: datetime, exit: datetime, lost_ticket: bool = False) -> Decimal:
    if lost_ticket:
        return LOST_TICKET
    if exit < entry:
        raise InvalidStay(f"exit {exit} is before entry {entry}")
    stay = exit - entry
    if stay <= GRACE:
        return Decimal("0.00")
    days, rest = divmod(stay, ONE_DAY)
    fee = DAILY_CAP * days
    start = entry + ONE_DAY * days
    hours = math.ceil(rest / timedelta(hours=1))
    part = sum((hourly_rate(start + timedelta(hours=h)) for h in range(hours)), Decimal("0"))
    fee += min(part, DAILY_CAP)
    return fee.quantize(Decimal("0.01"))
