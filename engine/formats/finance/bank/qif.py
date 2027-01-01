"""QIF statements."""

from __future__ import annotations

import re
from datetime import date

from engine.formats.finance.common import (FinanceError, parse_amount)

from engine.formats.finance.bank.model import Movement, Statement


def _qif_dates(raw_dates: list[str]) -> str:
    """'dmy' or 'mdy': the order the dates of the file allow (US Quicken default: month first)."""
    for value in raw_dates:
        parts = re.split(r"[/.\-']", value.replace(" ", ""))
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            if int(parts[0]) > 12:
                return "dmy"
            if int(parts[1]) > 12:
                return "mdy"
    return "mdy"


def _qif_date(value: str, order: str) -> str:
    text = value.strip().replace(" ", "")
    match = re.match(r"(\d{1,4})[/.\-](\d{1,2})(?:[/.\-]'?|')(\d{2,4})", text)
    if not match:
        return ""
    first, second, year = match.groups()
    if len(first) == 4:                                            # ISO-like 2024-01-31
        year, month, day = first, second, year
    else:
        month, day = (second, first) if order == "dmy" else (first, second)
        if len(year) == 2:
            year = ("20" if "'" in text or int(year) < 70 else "19") + year
    try:
        return date(int(year), int(month), int(day)).isoformat()
    except ValueError:
        return ""


# Sections that list accounts, categories, classes... not transactions (review 2026-10-29: an !Account block was read
# as a transaction without amount)
LIST_TYPES = {"cat", "class", "memorized", "security", "prices", "budget", "invitem", "template"}


def read_qif(text: str) -> list[Statement]:
    statement = Statement("QIF")
    records, current = [], {}
    kind, listing, accounts = "", False, []
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line:
            continue
        if line.startswith("!"):
            lowered = line.lower()
            if lowered.startswith("!type:"):
                kind = line[6:].strip()
                listing = kind.lower() in LIST_TYPES
            elif lowered.startswith("!account"):
                listing = True
            continue
        code, value = line[0], line[1:].strip()
        if code == "^":
            if current and listing:
                accounts += [current["N"]] if "N" in current else []
            elif current:
                records.append(current)
            current = {}
        else:
            if code == "M":
                current["M"] = f"{current.get('M', '')} {value}".strip()
            else:
                current.setdefault(code, value)
    if current and not listing:
        records.append(current)
    order = _qif_dates([r.get("D", "") for r in records])
    for record in records:
        amount = parse_amount(record.get("T") or record.get("U") or "")
        if amount is None:
            statement.issues.append(f"record {record.get('D', '?')}: amount missing")
            continue
        statement.movements.append(Movement(date=_qif_date(record.get("D", ""), order), amount=amount,
                                            description=record.get("M", ""), counterparty=record.get("P", ""),
                                            reference=record.get("N", ""), code=record.get("L", "")))
    statement.declared = {"type": kind, "date_order": "day/month" if order == "dmy" else "month/day"}
    if accounts:
        statement.declared["account"] = ", ".join(accounts[:5])
    if not statement.movements:
        raise FinanceError("QIF: no transactions")
    return [statement]
