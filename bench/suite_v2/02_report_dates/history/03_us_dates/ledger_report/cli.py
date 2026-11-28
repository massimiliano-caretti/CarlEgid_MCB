from __future__ import annotations

from ledger_report.importer import load_file
from ledger_report.report import format_report, monthly_totals


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: python -m ledger_report FILE.csv")
        return 2
    print(format_report(monthly_totals(load_file(argv[0]))))
    return 0
