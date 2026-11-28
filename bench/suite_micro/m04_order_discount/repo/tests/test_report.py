from orders import Order, summary


def test_summary():
    result = summary([Order("a", 2, 10.0), Order("b", 1, 2.5)])
    assert result == {"count": 2, "total": 22.5}
