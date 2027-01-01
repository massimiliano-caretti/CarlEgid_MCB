"""The nightly order report."""

from pricing.catalog import CatalogClient


def price_lines(client: CatalogClient, skus: list[str]) -> list[int | None]:
    """The price of every line of the report, in the order of the lines (None for an unknown SKU)."""
    return [client.price(sku) for sku in skus]


def report_total(client: CatalogClient, skus: list[str]) -> int:
    """The report's total in cents (unknown SKUs count 0)."""
    return sum(price for price in price_lines(client, skus) if price is not None)
