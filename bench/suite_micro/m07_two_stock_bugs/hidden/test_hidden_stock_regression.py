import pytest

from warehouse import Stock


def test_basics():
    stock = Stock()
    stock.add("a", 5)
    stock.add("a", 1)
    stock.remove("a", 2)
    assert stock.items == {"a": 4}
    assert stock.low_stock(1) == []
    for call in (stock.add, stock.remove):
        with pytest.raises(ValueError):
            call("a", 0)
