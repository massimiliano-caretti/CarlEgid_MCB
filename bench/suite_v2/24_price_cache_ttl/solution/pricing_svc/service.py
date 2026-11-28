from __future__ import annotations

import time
from decimal import Decimal
from typing import Callable

from pricing_svc import settings
from pricing_svc.cache import TTLCache

Supplier = Callable[[str], Decimal]


class PriceService:
    def __init__(self, supplier: Supplier, clock: Callable[[], float] = time.monotonic) -> None:
        self._supplier = supplier
        # The setting is in minutes, the cache works in seconds
        self._cache = TTLCache(settings.PRICE_CACHE_TTL_MINUTES * 60, clock=clock)
        self.supplier_calls = 0

    def price(self, sku: str) -> Decimal:
        cached = self._cache.get(sku)
        if cached is not None:
            return cached
        self.supplier_calls += 1
        value = self._supplier(sku)
        self._cache.set(sku, value)
        return value

    def refresh(self) -> None:
        self._cache.clear()
