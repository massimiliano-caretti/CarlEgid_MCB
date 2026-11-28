from decimal import Decimal

from ledger_report.importer import read_transactions
from ledger_report.report import monthly_totals

CSV = """date;description;amount
15/01/2024;Spesa;-82,40
31/01/2024;Stipendio;2.150,00
20/03/2024;Affitto;-750,00
"""


def test_monthly_totals():
    totals = monthly_totals(read_transactions(CSV))
    assert list(totals) == ["2024-01", "2024-03"]
    assert totals["2024-01"]["balance"] == Decimal("2067.60")
    assert totals["2024-03"]["expenses"] == Decimal("-750.00")
