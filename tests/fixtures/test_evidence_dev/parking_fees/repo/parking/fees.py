"""Parking fee calculation for a multi-storey car park.

Rules:
- a stay up to and including the grace period is free;
- every started hour is charged at the hourly rate;
- each full 24-hour block costs the daily cap, and the hours of the last,
  incomplete block never cost more than the daily cap;
- a lost ticket is a flat fee, whatever the length of the stay;
- shoppers with a validated receipt get a percentage off, at most 50%.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

MINUTES_PER_DAY = 24 * 60
MAX_DISCOUNT_PERCENT = 50
CENT = Decimal("0.01")


@dataclass(frozen=True)
class Tariff:
    """Prices of one car park."""

    hourly_rate: Decimal
    daily_cap: Decimal
    grace_minutes: int = 15
    lost_ticket_fee: Decimal = Decimal("40.00")


@dataclass(frozen=True)
class FeeBreakdown:
    minutes: int
    full_days: int
    charged_hours: int
    gross: Decimal
    discount: Decimal
    total: Decimal


def validate_tariff(tariff: Tariff) -> None:
    """Raise ValueError when the tariff cannot be used."""
    if tariff.hourly_rate <= 0:
        raise ValueError("hourly rate must be positive")
    if tariff.daily_cap < tariff.hourly_rate:
        raise ValueError("daily cap cannot be lower than one hour")
    if tariff.grace_minutes < 0:
        raise ValueError("grace period cannot be negative")


def parked_minutes(start: datetime, end: datetime) -> int:
    """Length of the stay in minutes; a started minute counts as a whole one."""
    if end < start:
        raise ValueError("exit time is before entry time")
    seconds = (end - start).total_seconds()
    return math.ceil(seconds / 60)


def breakdown(
    tariff: Tariff,
    start: datetime,
    end: datetime,
    *,
    discount_percent: int = 0,
) -> FeeBreakdown:
    """Compute the fee of one stay, step by step."""
    validate_tariff(tariff)
    if not 0 <= discount_percent <= 100:
        raise ValueError("discount must be between 0 and 100")
    minutes = parked_minutes(start, end)
    if minutes <= tariff.grace_minutes:
        zero = Decimal("0.00")
        return FeeBreakdown(minutes, 0, 0, zero, zero, zero)

    full_days, rest = divmod(minutes, MINUTES_PER_DAY)
    hours = -(-rest // 60)
    gross = tariff.daily_cap * full_days
    gross += min(tariff.hourly_rate * hours, tariff.daily_cap)

    percent = min(discount_percent, MAX_DISCOUNT_PERCENT)
    discount = (gross * percent / 100).quantize(CENT, rounding=ROUND_HALF_UP)
    total = (gross - discount).quantize(CENT, rounding=ROUND_HALF_UP)
    return FeeBreakdown(minutes, full_days, hours, gross, discount, total)


def compute_fee(
    tariff: Tariff,
    start: datetime,
    end: datetime,
    *,
    lost_ticket: bool = False,
    discount_percent: int = 0,
) -> Decimal:
    """Amount to pay at the exit."""
    if lost_ticket:
        return tariff.lost_ticket_fee
    return breakdown(tariff, start, end, discount_percent=discount_percent).total
