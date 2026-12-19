"""Amounts are int cents. round_cents rounds half up (never banker's rounding)."""
from decimal import ROUND_HALF_UP, Decimal


def round_cents(value) -> int:
    return int(Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
