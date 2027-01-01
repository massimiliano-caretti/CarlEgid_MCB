"""Importi e date nel formato della banca."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

CENT = Decimal("0.01")


def parse_amount(text: str) -> Decimal:
    """'1.234,56' -> Decimal('1234.56'); '-3,5 €' -> Decimal('-3.50')."""
    cleaned = text.strip().replace("€", "").replace(" ", "").replace("\u00a0", "")
    cleaned = cleaned.replace(",", ".")
    if cleaned.count(".") > 1:
        head, _, tail = cleaned.rpartition(".")
        cleaned = head.replace(".", "") + "." + tail
    try:
        return Decimal(cleaned).quantize(CENT)
    except InvalidOperation:
        raise ValueError(f"importo non valido: {text!r}") from None


def parse_date(text: str) -> date:
    day, month, year = (int(part) for part in text.strip().split("/"))
    return date(year, month, day)


def format_amount(value: Decimal) -> str:
    sign = "-" if value < 0 else ""
    whole, _, cents = f"{abs(value):.2f}".partition(".")
    groups = []
    while whole:
        groups.insert(0, whole[-3:])
        whole = whole[:-3]
    return f"{sign}{'.'.join(groups)},{cents} €"
