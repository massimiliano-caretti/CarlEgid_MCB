from decimal import Decimal

import pytest

from spese.numeri import format_amount, parse_amount, parse_date


def test_importi_semplici():
    assert parse_amount("12,5") == Decimal("12.50")
    assert parse_amount("-1.234,56 €") == Decimal("-1234.56")


def test_testo_non_valido():
    with pytest.raises(ValueError):
        parse_amount("abc")


def test_date_e_formato():
    assert parse_date("03/02/2026").isoformat() == "2026-02-03"
    assert format_amount(Decimal("-1234.5")) == "-1.234,50 €"
