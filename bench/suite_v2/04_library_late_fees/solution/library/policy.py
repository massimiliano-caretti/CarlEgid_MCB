"""Rules of the loans."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

LOAN_DAYS = {"standard": 14, "premium": 28}
MAX_ACTIVE_LOANS = {"standard": 3, "premium": 8}
LATE_FEE_PER_DAY = Decimal("0.25")
GRACE_DAYS = 2
MAX_LATE_FEE = Decimal("10.00")


def loan_days(tier: str) -> int:
    return LOAN_DAYS[tier]


def late_fee(days_late: int, tier: str) -> Decimal:
    if days_late <= GRACE_DAYS:
        return Decimal("0")
    fee = LATE_FEE_PER_DAY * days_late
    if tier == "premium":
        fee = (fee / 2).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return min(fee, MAX_LATE_FEE)
