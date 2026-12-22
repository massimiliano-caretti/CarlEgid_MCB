import math
import random

from pricing.catalog import MAX_BULK, CatalogClient
from pricing.report import price_lines


def _catalog(rng, known):
    return {f"SKU-{i:05d}": rng.randrange(1, 100_000) for i in range(known)}


def _lines(rng, n, pool):
    return [f"SKU-{rng.randrange(pool):05d}" for _ in range(n)]


def test_twenty_thousand_lines_use_the_fewest_requests():
    rng = random.Random(11)
    prices = _catalog(rng, 3000)
    lines = _lines(rng, 20_000, 3500)                     # some SKUs are unknown to the catalog
    client = CatalogClient(prices)
    got = price_lines(client, lines)
    assert got == [prices.get(sku) for sku in lines]
    assert client.requests <= math.ceil(len(set(lines)) / MAX_BULK)


def test_small_reports():
    prices = {"A": 1, "B": 2}
    for lines in ([], ["A"], ["Q"], ["B", "A", "B", "Q", "A"]):
        client = CatalogClient(prices)
        assert price_lines(client, list(lines)) == [prices.get(sku) for sku in lines]
        assert client.requests <= math.ceil(len(set(lines)) / MAX_BULK)


def test_exactly_one_bulk_boundary():
    prices = {f"S{i}": i for i in range(250)}
    lines = [f"S{i}" for i in range(250)] * 2
    client = CatalogClient(prices)
    assert price_lines(client, lines) == [prices[sku] for sku in lines]
    assert client.requests == 3
