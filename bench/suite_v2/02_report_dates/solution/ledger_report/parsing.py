"""Parsing of the fields of the bank export."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation

# Formats accepted for the date column, tried in order: the bank exports DD/MM/YYYY, older files use ISO
DATE_FORMATS = ("%d/%m/%Y", "%Y-%m-%d")


def parse_date(text: str) -> date:
    text = text.strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"unrecognised date: {text!r}")


def parse_amount(text: str) -> Decimal:
    """Italian format: '1.234,56' -> Decimal('1234.56'); '-9,99' -> Decimal('-9.99')."""
    cleaned = text.strip().replace(".", "").replace(",", ".")
    try:
        return Decimal(cleaned)
    except InvalidOperation as exc:
        raise ValueError(f"unrecognised amount: {text!r}") from exc
