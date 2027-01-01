from decimal import Decimal

import pytest

from spese.numeri import format_amount, parse_amount


@pytest.mark.parametrize("text, expected", [
    ("12,5", "12.50"), ("0,99", "0.99"), ("-1.234,56 €", "-1234.56"), ("  7 ", "7.00"), ("15,00 €", "15.00"),
    ("-0,10", "-0.10"),
])
def test_importi_che_funzionavano(text, expected):
    assert parse_amount(text) == Decimal(expected)


@pytest.mark.parametrize("text", ["abc", "", "€", "1,2x"])
def test_non_importi(text):
    with pytest.raises(ValueError):
        parse_amount(text)


def test_formato_invariato():
    assert format_amount(Decimal("1234567.8")) == "1.234.567,80 €"
    assert format_amount(Decimal("0")) == "0,00 €"
