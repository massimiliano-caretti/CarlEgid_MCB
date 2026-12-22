from decimal import Decimal

from shipping import shipping_cost


def test_smoke_domestic():
    assert shipping_cost("IT", 1, (10, 10, 10), Decimal("10")) == Decimal("4.90")
