from pricing.catalog import CatalogClient
from pricing.report import price_lines, report_total

PRICES = {"A-1": 250, "B-2": 1999, "C-3": 5}


def test_price_lines_keeps_the_order():
    client = CatalogClient(PRICES)
    assert price_lines(client, ["B-2", "A-1", "X-9", "A-1"]) == [1999, 250, None, 250]


def test_report_total():
    assert report_total(CatalogClient(PRICES), ["A-1", "C-3", "Z-0"]) == 255
