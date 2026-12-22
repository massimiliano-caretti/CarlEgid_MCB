"""The catalog client. Every request goes over the network in production; here it counts them."""

MAX_BULK = 100


class CatalogClient:
    def __init__(self, prices: dict[str, int]):
        self._prices = dict(prices)
        self.requests = 0

    def price(self, sku: str) -> int | None:
        """One SKU per request: its price in cents, None when the catalog does not know it."""
        self.requests += 1
        return self._prices.get(sku)

    def prices(self, skus: list[str]) -> dict[str, int]:
        """Up to MAX_BULK SKUs in one request: {sku: cents} for the SKUs the catalog knows."""
        if len(skus) > MAX_BULK:
            raise ValueError(f"at most {MAX_BULK} SKUs per request, got {len(skus)}")
        self.requests += 1
        return {sku: self._prices[sku] for sku in skus if sku in self._prices}
