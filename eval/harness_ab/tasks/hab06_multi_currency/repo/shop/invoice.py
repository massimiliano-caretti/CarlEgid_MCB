from shop.models import Item


def render(items: list[Item]) -> str:
    """One line per item, then the total."""
    lines = [f"{item.name:<20}{item.quantity:>4} x {item.unit_price:.2f} = {item.amount:.2f}" for item in items]
    total = round(sum(item.amount for item in items), 2)
    lines.append(f"{'TOTAL':<20}{total:.2f}")
    return "\n".join(lines)
