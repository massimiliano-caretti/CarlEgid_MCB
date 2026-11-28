from shop.invoice import render
from shop.models import Item


def test_amounts_and_total():
    text = render([Item("pen", 1.5, 4), Item("pad", 3.2)])
    lines = text.splitlines()
    assert len(lines) == 3
    assert "6.00 EUR" in lines[0] and "3.20 EUR" in lines[1]
    assert lines[2].startswith("TOTAL") and "9.20 EUR" in lines[2]
