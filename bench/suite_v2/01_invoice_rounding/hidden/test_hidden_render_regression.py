from decimal import Decimal

from invoicing import LineItem, format_eur, invoice_totals, render_invoice


def test_format_eur_unchanged():
    assert format_eur(Decimal("1234.5")) == "1.234,50 €"
    assert format_eur(Decimal("0")) == "0,00 €"
    assert format_eur(Decimal("-12")) == "-12,00 €"
    assert format_eur(Decimal("1000000")) == "1.000.000,00 €"


def test_render_simple_invoice():
    text = render_invoice([LineItem("Pane", Decimal("2.00"), 5)])
    assert "Imponibile" in text and "12,20 €" in text and "2,20 €" in text


def test_simple_totals_unchanged():
    assert invoice_totals([LineItem("Pane", Decimal("2.00"), 5)])["gross"] == Decimal("12.20")
