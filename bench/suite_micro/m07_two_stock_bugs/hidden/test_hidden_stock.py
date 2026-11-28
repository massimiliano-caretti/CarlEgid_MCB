import pytest

from warehouse import Stock


def test_no_negative_stock():
    stock = Stock()
    stock.add("a", 2)
    with pytest.raises(ValueError):
        stock.remove("a", 3)
    assert stock.items == {"a": 2}
    with pytest.raises(ValueError):
        stock.remove("missing", 1)
    stock.remove("a", 2)
    assert stock.items["a"] == 0


def test_threshold_included():
    stock = Stock()
    stock.add("a", 3)
    stock.add("b", 4)
    stock.add("c", 1)
    assert stock.low_stock(3) == ["a", "c"]
