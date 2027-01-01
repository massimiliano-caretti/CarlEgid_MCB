from __future__ import annotations

from decimal import Decimal

from crm.client import Client

VIP_DISCOUNT = Decimal("0.10")


def invoice_amount(client: Client, amount: Decimal) -> Decimal:
    """Amount to invoice to a client (VIP clients get a discount)."""
    if client.vip:
        amount = amount * (1 - VIP_DISCOUNT)
    return amount.quantize(Decimal("0.01"))


def invoice_header(client: Client) -> str:
    return f"Invoice for {client.display_name} [{client.code}]"
