from billing.money import round_cents


def subtotal(lines: list[tuple[int, int]]) -> int:
    """lines: (unit price in cents, quantity)."""
    return sum(price * quantity for price, quantity in lines)


def vat(amount_cents: int, rate_percent: float) -> int:
    return round_cents(amount_cents * rate_percent / 100)


def discount(amount_cents: int, percent: float) -> int:
    return amount_cents - round_cents(amount_cents * percent / 100)
