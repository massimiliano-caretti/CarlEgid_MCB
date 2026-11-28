from __future__ import annotations

from collections import defaultdict

from warehouse.models import OutOfStock


class StockLedger:
    """Quantity on hand per SKU and reservations per (SKU, order id)."""

    def __init__(self) -> None:
        self._on_hand: dict[str, int] = defaultdict(int)
        self._reserved: dict[str, dict[str, int]] = defaultdict(dict)

    def receive(self, sku: str, quantity: int) -> None:
        if quantity <= 0:
            raise ValueError("quantity must be positive")
        self._on_hand[sku] += quantity

    def on_hand(self, sku: str) -> int:
        return self._on_hand[sku]

    def reserved(self, sku: str) -> int:
        return sum(self._reserved[sku].values())

    def available(self, sku: str) -> int:
        return self._on_hand[sku] - self.reserved(sku)

    def reserve(self, sku: str, order_id: str, quantity: int) -> None:
        if quantity > self.available(sku):
            raise OutOfStock(sku, quantity, self.available(sku))
        self._reserved[sku][order_id] = quantity

    def release(self, sku: str, order_id: str) -> int:
        return self._reserved[sku].pop(order_id, 0)

    def consume(self, sku: str, order_id: str) -> None:
        self._on_hand[sku] -= self.release(sku, order_id)
