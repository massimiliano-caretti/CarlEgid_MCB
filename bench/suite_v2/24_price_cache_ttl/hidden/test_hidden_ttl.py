from decimal import Decimal

from pricing_svc import settings
from pricing_svc.service import PriceService


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def _service():
    clock = FakeClock()
    prices = {"A": Decimal("1.50")}
    return PriceService(lambda sku: prices[sku], clock=clock), clock, prices


def test_cached_for_five_minutes():
    service, clock, prices = _service()
    assert service.price("A") == Decimal("1.50")
    prices["A"] = Decimal("2.00")
    clock.now += 60
    assert service.price("A") == Decimal("1.50")
    clock.now += 239
    assert service.price("A") == Decimal("1.50")
    assert service.supplier_calls == 1
    clock.now += 2                                   # 301 s after the first lookup
    assert service.price("A") == Decimal("2.00")
    assert service.supplier_calls == 2


def test_setting_unchanged():
    assert settings.PRICE_CACHE_TTL_MINUTES == 5
