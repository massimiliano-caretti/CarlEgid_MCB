def subtotal(lines: list[tuple[int, int]]) -> int:
    """lines: (unit price in cents, quantity)."""
    return sum(price * quantity for price, quantity in lines)
