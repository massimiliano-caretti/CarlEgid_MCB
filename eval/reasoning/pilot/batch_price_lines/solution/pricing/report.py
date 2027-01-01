"""The nightly order report."""

from pricing.catalog import MAX_BULK, CatalogClient


def price_lines(client: CatalogClient, skus: list[str]) -> list[int | None]:
    """The price of every line of the report, in the order of the lines (None for an unknown SKU). Each distinct SKU
    is asked once, in bulk requests of at most MAX_BULK SKUs."""
    distinct = list(dict.fromkeys(skus))
    found: dict[str, int] = {}
    for start in range(0, len(distinct), MAX_BULK):
        found.update(client.prices(distinct[start:start + MAX_BULK]))
    return [found.get(sku) for sku in skus]


def report_total(client: CatalogClient, skus: list[str]) -> int:
    """The report's total in cents (unknown SKUs count 0)."""
    return sum(price for price in price_lines(client, skus) if price is not None)
