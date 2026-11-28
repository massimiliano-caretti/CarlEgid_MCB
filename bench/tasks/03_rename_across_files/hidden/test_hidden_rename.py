from pathlib import Path

from billing.core import compute_total
from billing.report import summary


def test_compute_total():
    assert compute_total([(10.0, 2)]) == 24.4
    assert compute_total([(10.0, 2)], with_vat=False) == 20.0


def test_report_uses_new_name():
    assert summary([(10.0, 1)]) == "Totale: 12.20 EUR (imponibile 10.00)"


def test_old_name_gone():
    sources = [p.read_text() for p in Path(".").rglob("*.py") if "hidden" not in p.name]
    assert not any("calc_total" in s for s in sources)
