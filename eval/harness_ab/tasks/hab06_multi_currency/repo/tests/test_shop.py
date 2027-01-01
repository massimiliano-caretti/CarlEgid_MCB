from shop.invoice import render
from shop.models import Item
from shop.storage import load, save


def test_round_trip(tmp_path):
    items = [Item("pen", 1.5, 4), Item("pad", 3.2)]
    save(items, tmp_path / "items.json")
    assert load(tmp_path / "items.json") == items


def test_render_has_total():
    assert render([Item("pen", 1.5, 4)]).splitlines()[-1].startswith("TOTAL")
