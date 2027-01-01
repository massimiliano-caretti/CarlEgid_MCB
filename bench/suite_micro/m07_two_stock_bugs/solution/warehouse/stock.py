class Stock:
    """Quantities per item code."""

    def __init__(self) -> None:
        self.items: dict[str, int] = {}

    def add(self, code: str, qty: int) -> None:
        if qty <= 0:
            raise ValueError("qty must be positive")
        self.items[code] = self.items.get(code, 0) + qty

    def remove(self, code: str, qty: int) -> None:
        if qty <= 0:
            raise ValueError("qty must be positive")
        available = self.items.get(code, 0)
        if qty > available:
            raise ValueError(f"only {available} of {code} in stock")
        self.items[code] = available - qty

    def low_stock(self, threshold: int) -> list[str]:
        """Codes whose quantity is at or below the threshold, sorted."""
        return sorted(code for code, qty in self.items.items() if qty <= threshold)
