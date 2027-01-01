from __future__ import annotations

from typing import Iterable

from warehouse.models import Order, OrderLine
from warehouse.stock import StockLedger


class OrderService:
    def __init__(self, stock: StockLedger) -> None:
        self.stock = stock

    def place(self, lines: Iterable[tuple[str, int]]) -> Order:
        order = Order([OrderLine(sku, qty) for sku, qty in lines])
        reserved = []
        try:
            for line in order.lines:
                self.stock.reserve(line.sku, order.id, line.quantity)
                reserved.append(line)
        except Exception:
            for line in reserved:
                self.stock.release(line.sku, order.id)
            raise
        return order

    def cancel(self, order: Order) -> None:
        if order.status != "open":
            raise ValueError(f"order {order.id} is {order.status}")
        for line in order.lines:
            self.stock.release(line.sku, order.id)
        order.status = "cancelled"

    def ship(self, order: Order) -> None:
        if order.status != "open":
            raise ValueError(f"order {order.id} is {order.status}")
        for line in order.lines:
            self.stock.consume(line.sku, order.id)
        order.status = "shipped"
