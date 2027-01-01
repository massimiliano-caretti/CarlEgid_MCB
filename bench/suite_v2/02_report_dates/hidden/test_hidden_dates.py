from datetime import date
from decimal import Decimal
from pathlib import Path

from ledger_report.importer import load_file, read_transactions
from ledger_report.parsing import parse_date
from ledger_report.report import monthly_totals


def test_european_dates():
    assert parse_date("04/03/2024") == date(2024, 3, 4)
    assert parse_date("01/12/2023") == date(2023, 12, 1)
    assert parse_date("12/01/2024") == date(2024, 1, 12)
    assert parse_date(" 31/01/2024 ") == date(2024, 1, 31)


def test_iso_dates_still_work():
    assert parse_date("2024-04-02") == date(2024, 4, 2)


def test_report_months():
    csv = "date;description;amount\n04/03/2024;Luce;-64,10\n05/04/2024;Gas;-30,00\n"
    totals = monthly_totals(read_transactions(csv))
    assert totals["2024-03"]["expenses"] == Decimal("-64.10")
    assert totals["2024-04"]["expenses"] == Decimal("-30.00")


def test_sample_file():
    totals = monthly_totals(load_file(Path(__file__).resolve().parents[1] / "sample.csv"))
    assert list(totals) == ["2024-01", "2024-03", "2024-04"]
    assert totals["2024-03"] == {"income": Decimal("25.00"), "expenses": Decimal("-814.10"), "balance": Decimal("-789.10")}
