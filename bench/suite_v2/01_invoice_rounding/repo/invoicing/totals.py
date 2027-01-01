"""Totals of an invoice: every line is rounded to the cent, the invoice sums the rounded lines."""

from __future__ import annotations

from decimal import Decimal
from typing import Iterable

from invoicing.models import LineItem


def line_net(item: LineItem) -> Decimal:
    """Net amount of a line (unit price x quantity), rounded to the cent."""
    return Decimal(str(round(float(item.unit_price) * item.quantity, 2)))


def line_vat(item: LineItem) -> Decimal:
    """VAT of a line, computed on the rounded net amount and rounded to the cent."""
    return Decimal(str(round(float(line_net(item)) * float(item.vat_rate), 2)))


def invoice_totals(items: Iterable[LineItem]) -> dict[str, Decimal]:
    items = list(items)
    net = sum((line_net(i) for i in items), Decimal("0"))
    vat = sum((line_vat(i) for i in items), Decimal("0"))
    return {"net": net, "vat": vat, "gross": net + vat}
