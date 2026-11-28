"""Totals of an invoice: every line is rounded to the cent, the invoice sums the rounded lines."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Iterable

from invoicing.models import LineItem

CENT = Decimal("0.01")


def _to_cent(amount: Decimal) -> Decimal:
    return amount.quantize(CENT, rounding=ROUND_HALF_UP)


def line_net(item: LineItem) -> Decimal:
    """Net amount of a line (unit price x quantity), rounded to the cent."""
    return _to_cent(Decimal(item.unit_price) * item.quantity)


def line_vat(item: LineItem) -> Decimal:
    """VAT of a line, computed on the rounded net amount and rounded to the cent."""
    return _to_cent(line_net(item) * Decimal(item.vat_rate))


def invoice_totals(items: Iterable[LineItem]) -> dict[str, Decimal]:
    items = list(items)
    net = sum((line_net(i) for i in items), Decimal("0"))
    vat = sum((line_vat(i) for i in items), Decimal("0"))
    return {"net": net, "vat": vat, "gross": net + vat}
