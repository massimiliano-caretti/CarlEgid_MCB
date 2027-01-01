from dataclasses import dataclass


@dataclass
class Order:
    sku: str
    qty: int
    unit_price: float
    discount_pct: float = 0

    def __post_init__(self) -> None:
        if not 0 <= self.discount_pct <= 100:
            raise ValueError(f"discount_pct must be between 0 and 100, not {self.discount_pct}")

    def total(self) -> float:
        return self.qty * self.unit_price * (100 - self.discount_pct) / 100
