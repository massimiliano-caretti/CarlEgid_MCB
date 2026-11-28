"""Plain-text rendering of an invoice (Italian number format)."""

from __future__ import annotations

from decimal import Decimal
from typing import Iterable

from invoicing.models import LineItem
from invoicing.totals import invoice_totals, line_net


def format_eur(amount: Decimal) -> str:
    """1234.5 -> '1.234,50 €'"""
    sign = "-" if amount < 0 else ""
    cents = f"{abs(amount):.2f}"
    whole, decimals = cents.split(".")
    groups = []
    while whole:
        groups.insert(0, whole[-3:])
        whole = whole[:-3]
    return f"{sign}{'.'.join(groups)},{decimals} €"


def render_invoice(items: Iterable[LineItem]) -> str:
    items = list(items)
    lines = [f"{i.description:<20} {i.quantity:>3} x {format_eur(i.unit_price):>12} = {format_eur(line_net(i)):>12}"
             for i in items]
    totals = invoice_totals(items)
    lines.append(f"{'Imponibile':<20} {format_eur(totals['net']):>33}")
    lines.append(f"{'IVA':<20} {format_eur(totals['vat']):>33}")
    lines.append(f"{'Totale':<20} {format_eur(totals['gross']):>33}")
    return "\n".join(lines)
