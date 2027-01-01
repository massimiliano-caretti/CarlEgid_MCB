from orders import Order, summary


def test_no_discount():
    assert Order("a", 2, 10.0).total() == 20.0
    assert summary([Order("a", 2, 10.0), Order("b", 1, 2.5)]) == {"count": 2, "total": 22.5}
    assert summary([]) == {"count": 0, "total": 0}
