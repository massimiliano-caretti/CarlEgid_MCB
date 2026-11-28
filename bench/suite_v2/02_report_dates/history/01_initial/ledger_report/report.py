"""Monthly totals."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Iterable

from ledger_report.importer import Transaction


def monthly_totals(transactions: Iterable[Transaction]) -> dict[str, dict[str, Decimal]]:
    """'YYYY-MM' -> {'income': ..., 'expenses': ..., 'balance': ...}, months in chronological order."""
    months: dict[str, dict[str, Decimal]] = defaultdict(lambda: {"income": Decimal("0"), "expenses": Decimal("0")})
    for item in transactions:
        key = f"{item.day.year:04d}-{item.day.month:02d}"
        bucket = "income" if item.amount >= 0 else "expenses"
        months[key][bucket] += item.amount
    result = {}
    for key in sorted(months):
        totals = months[key]
        result[key] = {**totals, "balance": totals["income"] + totals["expenses"]}
    return result


def format_report(totals: dict[str, dict[str, Decimal]]) -> str:
    lines = [f"{'month':<8} {'income':>10} {'expenses':>10} {'balance':>10}"]
    for month, values in totals.items():
        lines.append(f"{month:<8} {values['income']:>10.2f} {values['expenses']:>10.2f} {values['balance']:>10.2f}")
    return "\n".join(lines)
