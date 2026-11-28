from __future__ import annotations

from decimal import Decimal

from crm.customer import Customer

VIP_DISCOUNT = Decimal("0.10")


def invoice_amount(customer: Customer, amount: Decimal) -> Decimal:
    """Amount to invoice to a customer (VIP customers get a discount)."""
    if customer.vip:
        amount = amount * (1 - VIP_DISCOUNT)
    return amount.quantize(Decimal("0.01"))


def invoice_header(customer: Customer) -> str:
    return f"Invoice for {customer.display_name} [{customer.code}]"
