"""Delivery prices.

Price = the zone's base price (first kilo included) + the zone's price per extra kilo of billable weight.
Billable weight = the larger of the real weight and the volumetric weight (L x W x H in cm / 5000), rounded up
to the next half kilo. Domestic orders from 59 EUR ship free (not express). Express costs 60% more.
"""

from __future__ import annotations

from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

ZONES = {
    "IT": "domestic", "SM": "domestic", "VA": "domestic",
    "FR": "eu", "DE": "eu", "ES": "eu", "AT": "eu", "NL": "eu",
    "CH": "world", "GB": "world", "US": "world", "JP": "world",
}
BASE = {"domestic": Decimal("4.90"), "eu": Decimal("9.50"), "world": Decimal("19.00")}
PER_EXTRA_KG = {"domestic": Decimal("0.80"), "eu": Decimal("1.50"), "world": Decimal("4.00")}
FREE_THRESHOLD = Decimal("59.00")
VOLUMETRIC_DIVISOR = 5000
MAX_WEIGHT_KG = Decimal("30")
EXPRESS_FACTOR = Decimal("1.6")
HALF_KG = Decimal("0.5")
CENT = Decimal("0.01")


class UnknownCountry(ValueError):
    pass


class TooHeavy(ValueError):
    pass


def zone_of(country: str) -> str:
    code = country.strip().upper()
    if code not in ZONES:
        raise UnknownCountry(country)
    return ZONES[code]


def billable_weight_kg(weight_kg, dims_cm: tuple[int, int, int]) -> Decimal:
    length, width, height = dims_cm
    actual = Decimal(str(weight_kg))
    volumetric = Decimal(length * width * height) / VOLUMETRIC_DIVISOR
    weight = max(actual, volumetric)
    halves = (weight / HALF_KG).to_integral_value(rounding=ROUND_CEILING)
    return halves * HALF_KG


def shipping_cost(country: str, weight_kg, dims_cm: tuple[int, int, int], order_total: Decimal,
                  express: bool = False) -> Decimal:
    zone = zone_of(country)
    weight = billable_weight_kg(weight_kg, dims_cm)
    if weight > MAX_WEIGHT_KG:
        raise TooHeavy(f"{weight} kg")
    if zone == "domestic" and order_total >= FREE_THRESHOLD and not express:
        return Decimal("0.00")
    extra = max(Decimal("0"), weight - 1)
    cost = BASE[zone] + PER_EXTRA_KG[zone] * extra
    if express:
        cost = cost * EXPRESS_FACTOR
    return cost.quantize(CENT, rounding=ROUND_HALF_UP)
