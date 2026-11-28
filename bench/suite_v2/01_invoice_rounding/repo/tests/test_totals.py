from decimal import Decimal

from invoicing import LineItem, invoice_totals


def test_simple_invoice():
    totals = invoice_totals([LineItem("Pane", Decimal("2.00"), 5)])
    assert totals == {"net": Decimal("10.00"), "vat": Decimal("2.20"), "gross": Decimal("12.20")}


def test_empty_invoice():
    assert invoice_totals([])["gross"] == 0
