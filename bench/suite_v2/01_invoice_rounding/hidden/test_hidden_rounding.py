from decimal import Decimal

import pytest

from invoicing import LineItem, invoice_totals, line_net, line_vat


@pytest.mark.parametrize("net, rate, expected", [
    ("10.25", "0.22", "2.26"),
    ("1.15", "0.10", "0.12"),
    ("2.675", "0", "0.00"),
    ("0.05", "0.10", "0.01"),
    ("100.45", "0.04", "4.02"),
])
def test_vat_half_up(net, rate, expected):
    item = LineItem("x", Decimal(net), 1, Decimal(rate))
    assert line_vat(item) == Decimal(expected)
    assert isinstance(line_vat(item), Decimal)


def test_net_half_up():
    assert line_net(LineItem("x", Decimal("2.675"), 1)) == Decimal("2.68")
    assert line_net(LineItem("x", Decimal("0.335"), 3)) == Decimal("1.01")
    assert line_net(LineItem("x", Decimal("1.005"), 1)) == Decimal("1.01")


def test_invoice_sums_rounded_lines():
    items = [LineItem("a", Decimal("10.25"), 1), LineItem("b", Decimal("10.25"), 1)]
    totals = invoice_totals(items)
    assert totals == {"net": Decimal("20.50"), "vat": Decimal("4.52"), "gross": Decimal("25.02")}
    assert all(isinstance(v, Decimal) for v in totals.values())
