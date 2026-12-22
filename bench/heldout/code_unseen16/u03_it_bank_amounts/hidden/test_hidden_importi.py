from decimal import Decimal

import pytest

from spese.estratto import leggi
from spese.numeri import parse_amount


@pytest.mark.parametrize("text, expected", [
    ("1.234", "1234.00"),
    ("12.000", "12000.00"),
    ("1.234.567,80", "1234567.80"),
    ("-2.500", "-2500.00"),
    ("(12,50)", "-12.50"),
    ("(1.000,00 €)", "-1000.00"),
    ("1\u00a0234,00", "1234.00"),
])
def test_formato_italiano(text, expected):
    value = parse_amount(text)
    assert value == Decimal(expected)
    assert isinstance(value, Decimal) and value.as_tuple().exponent == -2


def test_import_con_migliaia_e_parentesi(tmp_path):
    path = tmp_path / "e.csv"
    path.write_text("data;descrizione;importo\n01/03/2026;Affitto marzo;-1.100\n02/03/2026;Stipendio;2.345,67\n"
                    "03/03/2026;Commissioni;(1,50)\n", encoding="utf-8")
    assert [m.importo for m in leggi(path)] == [Decimal("-1100.00"), Decimal("2345.67"), Decimal("-1.50")]
