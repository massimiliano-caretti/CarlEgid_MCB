from dataclasses import dataclass


@dataclass
class Order:
    sku: str
    qty: int
    unit_price: float

    def total(self) -> float:
        return self.qty * self.unit_price
