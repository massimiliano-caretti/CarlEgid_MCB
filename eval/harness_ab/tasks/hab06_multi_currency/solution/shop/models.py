from dataclasses import dataclass


@dataclass
class Item:
    name: str
    unit_price: float
    quantity: int = 1
    currency: str = "EUR"

    @property
    def amount(self) -> float:
        return round(self.unit_price * self.quantity, 2)
