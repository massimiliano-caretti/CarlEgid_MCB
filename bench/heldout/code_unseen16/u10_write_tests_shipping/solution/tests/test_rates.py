from decimal import Decimal

import pytest

from shipping import TooHeavy, UnknownCountry, billable_weight_kg, shipping_cost, zone_of

SMALL = (10, 10, 10)


@pytest.mark.parametrize("country, zone", [("IT", "domestic"), ("SM", "domestic"), ("FR", "eu"), ("ES", "eu"),
                                           ("US", "world"), ("ch", "world"), (" de ", "eu")])
def test_zones(country, zone):
    assert zone_of(country) == zone


def test_unknown_country():
    with pytest.raises(UnknownCountry):
        zone_of("XX")
    with pytest.raises(UnknownCountry):
        shipping_cost("BR", 1, SMALL, Decimal("10"))


def test_billable_weight():
    assert billable_weight_kg(1.2, SMALL) == Decimal("1.5")
    assert billable_weight_kg(1.5, SMALL) == Decimal("1.5")
    assert billable_weight_kg(1.01, SMALL) == Decimal("1.5")
    assert billable_weight_kg(2.6, SMALL) == Decimal("3.0")
    assert billable_weight_kg(1, (50, 40, 30)) == Decimal("12.0")        # volumetric 12 kg
    assert billable_weight_kg(1, (50, 40, 31)) == Decimal("12.5")        # 12.4 -> 12.5


def test_prices_per_zone():
    assert shipping_cost("IT", 1, SMALL, Decimal("10")) == Decimal("4.90")
    assert shipping_cost("IT", 3, SMALL, Decimal("10")) == Decimal("6.50")
    assert shipping_cost("FR", 2, SMALL, Decimal("10")) == Decimal("11.00")
    assert shipping_cost("US", 3, SMALL, Decimal("10")) == Decimal("27.00")
    assert shipping_cost("ES", 1, SMALL, Decimal("100")) == Decimal("9.50")


def test_free_domestic_threshold():
    assert shipping_cost("IT", 5, SMALL, Decimal("59.00")) == Decimal("0.00")
    assert shipping_cost("IT", 5, SMALL, Decimal("58.99")) == Decimal("8.10")
    assert shipping_cost("FR", 1, SMALL, Decimal("500")) == Decimal("9.50")


def test_express():
    assert shipping_cost("IT", 1, SMALL, Decimal("10"), express=True) == Decimal("7.84")
    assert shipping_cost("IT", 1, SMALL, Decimal("80"), express=True) == Decimal("7.84")
    assert shipping_cost("US", 1, SMALL, Decimal("10"), express=True) == Decimal("30.40")


def test_weight_limit():
    assert shipping_cost("IT", 30, SMALL, Decimal("10")) == Decimal("28.10")
    with pytest.raises(TooHeavy):
        shipping_cost("IT", 30.2, SMALL, Decimal("10"))
    with pytest.raises(TooHeavy):
        shipping_cost("IT", 1, (100, 60, 30), Decimal("10"))           # 36 kg volumetric
