from decimal import Decimal

import pytest

from ledger_report.parsing import parse_amount, parse_date
from ledger_report.report import format_report


def test_amounts_unchanged():
    assert parse_amount("1.234,56") == Decimal("1234.56")
    assert parse_amount("-9,99") == Decimal("-9.99")
    assert parse_amount(" 25,00 ") == Decimal("25.00")
    with pytest.raises(ValueError):
        parse_amount("abc")


def test_bad_dates_rejected():
    for text in ("2024/03/04x", "", "32/01/2024"):
        with pytest.raises(ValueError):
            parse_date(text)


def test_format_report():
    text = format_report({"2024-01": {"income": Decimal("10"), "expenses": Decimal("-4"), "balance": Decimal("6")}})
    assert text.splitlines()[1].split() == ["2024-01", "10.00", "-4.00", "6.00"]
