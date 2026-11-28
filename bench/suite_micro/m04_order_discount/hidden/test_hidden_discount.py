import pytest

from orders import Order, summary


def test_discount_applied():
    assert Order("a", 2, 10.0, discount_pct=10).total() == pytest.approx(18.0)
    assert summary([Order("a", 2, 10.0, discount_pct=10), Order("b", 3, 1.0, discount_pct=50)]) == \
        {"count": 2, "total": 19.5}


def test_discount_bounds():
    for bad in (-1, 100.5, 250):
        with pytest.raises(ValueError):
            Order("a", 1, 1.0, discount_pct=bad)
    assert Order("a", 1, 9.99, discount_pct=100).total() == 0
    assert Order("a", 1, 9.99, discount_pct=0).total() == pytest.approx(9.99)
