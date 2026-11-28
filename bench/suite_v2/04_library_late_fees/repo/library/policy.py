"""Rules of the loans."""

from __future__ import annotations

LOAN_DAYS = {"standard": 14, "premium": 28}
MAX_ACTIVE_LOANS = {"standard": 3, "premium": 8}


def loan_days(tier: str) -> int:
    return LOAN_DAYS[tier]
