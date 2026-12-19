from shop.orders import make_order


def test_order():
    assert make_order("pen", 2) == {"item": "pen", "quantity": 2}
