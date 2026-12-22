from pricing.catalog import CatalogClient
from pricing.report import price_lines, report_total


def test_input_is_not_changed_and_total_is_the_same():
    prices = {"A": 3, "B": 4}
    lines = ["B", "A", "C", "B"]
    kept = list(lines)
    assert report_total(CatalogClient(prices), lines) == 11
    assert lines == kept
    assert price_lines(CatalogClient(prices), lines) == [4, 3, None, 4]
