import json

import pytest

from shop.invoice import render
from shop.models import Item
from shop.storage import load, save


def test_default_currency():
    assert Item("pen", 1.0).currency == "EUR"


def test_invoice_shows_the_code():
    text = render([Item("cable", 6.25, 2, "USD"), Item("plug", 1.0, 1, "USD")])
    assert "12.50 USD" in text
    assert text.splitlines()[-1].endswith("13.50 USD")
    assert "EUR" not in text


def test_mixed_currencies_refused():
    with pytest.raises(ValueError):
        render([Item("a", 1.0, 1, "USD"), Item("b", 1.0, 1, "EUR")])


def test_storage_keeps_currency(tmp_path):
    items = [Item("book", 9.9, 1, "GBP")]
    save(items, tmp_path / "x.json")
    assert json.loads((tmp_path / "x.json").read_text())[0]["currency"] == "GBP"
    assert load(tmp_path / "x.json") == items


def test_old_files_load_as_eur(tmp_path):
    (tmp_path / "old.json").write_text(json.dumps([{"name": "pen", "unit_price": 1.5, "quantity": 2}]))
    assert load(tmp_path / "old.json") == [Item("pen", 1.5, 2, "EUR")]
