from shop.models import Item


def render(items: list[Item]) -> str:
    """One line per item, then the total; every item must use the same currency."""
    currencies = {item.currency for item in items}
    if len(currencies) > 1:
        raise ValueError(f"mixed currencies: {', '.join(sorted(currencies))}")
    code = currencies.pop() if currencies else "EUR"
    lines = [f"{item.name:<20}{item.quantity:>4} x {item.unit_price:.2f} {code} = {item.amount:.2f} {code}"
             for item in items]
    total = round(sum(item.amount for item in items), 2)
    lines.append(f"{'TOTAL':<20}{total:.2f} {code}")
    return "\n".join(lines)
