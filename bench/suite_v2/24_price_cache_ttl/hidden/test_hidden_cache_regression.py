from decimal import Decimal

import pytest

from pricing_svc.cache import TTLCache
from pricing_svc.service import PriceService


def test_cache_contract():
    now = [0.0]
    cache = TTLCache(2, clock=lambda: now[0])
    assert cache.get("x", "d") == "d"
    cache.set("x", 1)
    now[0] = 1.99
    assert cache.get("x") == 1
    now[0] = 2.0
    assert cache.get("x") is None
    with pytest.raises(ValueError):
        TTLCache(0)


def test_refresh():
    calls = []
    service = PriceService(lambda sku: calls.append(sku) or Decimal("1"))
    service.price("A")
    service.price("A")
    service.refresh()
    service.price("A")
    assert calls == ["A", "A"]
