"""Importi e date nel formato della banca."""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

CENT = Decimal("0.01")


def parse_amount(text: str) -> Decimal:
    """'1.234,56' -> Decimal('1234.56'); '-3,5 €' -> Decimal('-3.50'); '(12,50)' -> Decimal('-12.50').

    Italian format only: a dot always separates thousands, a comma always the decimals."""
    cleaned = text.strip().replace("€", "").replace(" ", "").replace("\u00a0", "")
    negative = cleaned.startswith("(") and cleaned.endswith(")")
    if negative:
        cleaned = cleaned[1:-1].strip()
    if cleaned.count(",") > 1:
        raise ValueError(f"importo non valido: {text!r}")
    cleaned = cleaned.replace(".", "").replace(",", ".")
    try:
        value = Decimal(cleaned).quantize(CENT)
    except InvalidOperation:
        raise ValueError(f"importo non valido: {text!r}") from None
    return -value if negative else value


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
