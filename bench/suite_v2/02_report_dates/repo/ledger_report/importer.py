"""Reads the CSV export into Transaction objects."""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from ledger_report.parsing import parse_amount, parse_date


@dataclass(frozen=True)
class Transaction:
    day: date
    description: str
    amount: Decimal


def read_transactions(text: str) -> list[Transaction]:
    reader = csv.DictReader(io.StringIO(text), delimiter=";")
    rows = []
    for row in reader:
        if not row.get("date"):
            continue
        rows.append(Transaction(parse_date(row["date"]), row["description"].strip(), parse_amount(row["amount"])))
    return rows


def load_file(path: str | Path) -> list[Transaction]:
    return read_transactions(Path(path).read_text(encoding="utf-8"))
