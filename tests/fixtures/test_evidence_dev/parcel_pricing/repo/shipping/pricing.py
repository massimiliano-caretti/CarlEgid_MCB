"""Courier price list for parcels.

The chargeable weight is the larger of the real weight and the volumetric
weight (L x W x H in cm / 5000). Each bracket covers weights up to and
including its upper limit. The bracket price is multiplied by the zone and
service factors, insurance is added, the minimum charge applies, and the
result is rounded half up to the cent.
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

ZONES = {
    "local": Decimal("1.00"),
    "national": Decimal("1.35"),
    "eu": Decimal("2.10"),
    "world": Decimal("3.40"),
}
SERVICES = {"standard": Decimal("1.00"), "express": Decimal("1.60")}

# (upper limit in kg, inclusive; base price in EUR)
WEIGHT_BRACKETS = [
    (Decimal("1"), Decimal("4.90")),
    (Decimal("3"), Decimal("6.50")),
    (Decimal("10"), Decimal("9.90")),
    (Decimal("20"), Decimal("14.90")),
    (Decimal("30"), Decimal("21.00")),
]
MAX_WEIGHT_KG = WEIGHT_BRACKETS[-1][0]
VOLUMETRIC_DIVISOR = Decimal("5000")
MIN_CHARGE = Decimal("5.50")
INSURANCE_FREE_UP_TO = Decimal("100")
INSURANCE_RATE = Decimal("0.02")
BULK_MIN_PARCELS = 5
BULK_DISCOUNT = Decimal("0.05")
CENT = Decimal("0.01")


def _dec(value, name: str) -> Decimal:
    number = Decimal(str(value))
    if number <= 0:
        raise ValueError(f"{name} must be positive")
    return number


class Parcel:
    """One parcel; all fields are keyword-only."""

    def __init__(
        self,
        *,
        weight_kg,
        length_cm,
        width_cm,
        height_cm,
        zone: str = "national",
        service: str = "standard",
        declared_value=Decimal("0"),
    ) -> None:
        if zone not in ZONES:
            raise ValueError(f"unknown zone {zone!r}; choose from {sorted(ZONES)}")
        if service not in SERVICES:
            raise ValueError(f"unknown service {service!r}")
        self.weight_kg = _dec(weight_kg, "weight")
        self.length_cm = _dec(length_cm, "length")
        self.width_cm = _dec(width_cm, "width")
        self.height_cm = _dec(height_cm, "height")
        self.zone = zone
        self.service = service
        self.declared_value = Decimal(str(declared_value))
        if self.declared_value < 0:
            raise ValueError("declared value cannot be negative")

    @property
    def volumetric_kg(self) -> Decimal:
        return self.length_cm * self.width_cm * self.height_cm / VOLUMETRIC_DIVISOR

    @property
    def chargeable_kg(self) -> Decimal:
        return max(self.weight_kg, self.volumetric_kg)


def bracket_price(kg: Decimal) -> Decimal:
    """Base price of the first bracket whose upper limit is not below `kg`."""
    if kg > MAX_WEIGHT_KG:
        raise ValueError(f"parcels over {MAX_WEIGHT_KG} kg are not accepted")
    for limit, price in WEIGHT_BRACKETS:
        if kg <= limit:
            return price
    raise AssertionError("brackets do not cover the maximum weight")


def insurance(declared_value: Decimal) -> Decimal:
    """2% of the part of the declared value above the free amount."""
    if declared_value <= INSURANCE_FREE_UP_TO:
        return Decimal("0")
    return (declared_value - INSURANCE_FREE_UP_TO) * INSURANCE_RATE


def quote(parcel: Parcel) -> Decimal:
    base = bracket_price(parcel.chargeable_kg)
    price = base * ZONES[parcel.zone] * SERVICES[parcel.service]
    price += insurance(parcel.declared_value)
    price = max(price, MIN_CHARGE)
    return price.quantize(CENT, rounding=ROUND_HALF_UP)


def quote_many(parcels: list[Parcel]) -> Decimal:
    """Total for one shipment; 5% off from BULK_MIN_PARCELS parcels up."""
    total = sum((quote(p) for p in parcels), Decimal("0"))
    if len(parcels) >= BULK_MIN_PARCELS:
        total -= total * BULK_DISCOUNT
    return total.quantize(CENT, rounding=ROUND_HALF_UP)
