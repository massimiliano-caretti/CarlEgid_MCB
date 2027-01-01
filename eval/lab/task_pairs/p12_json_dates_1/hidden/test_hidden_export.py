import json
from datetime import date

from report.orders import export_order


def test_export():
    text = export_order(7, date(2026, 5, 4))
    assert json.loads(text) == {"number": 7, "day": "2026-05-04"}
