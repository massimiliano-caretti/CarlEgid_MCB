from warehouse import Stock


def test_add_remove():
    stock = Stock()
    stock.add("a", 5)
    stock.remove("a", 2)
    assert stock.items == {"a": 3}
