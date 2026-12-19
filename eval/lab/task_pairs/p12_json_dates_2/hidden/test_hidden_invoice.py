import json
from datetime import date

from report.invoices import export_invoice


def test_export():
    found = json.loads(export_invoice(3, date(2026, 1, 1), date(2026, 1, 31)))
    assert found == {"number": 3, "issued": "2026-01-01", "due": "2026-01-31"}
