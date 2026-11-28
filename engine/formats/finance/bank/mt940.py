"""SWIFT MT940 statements."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal

from engine.formats.finance.common import (FinanceError, normalize_iban, to_decimal)

from engine.formats.finance.bank.model import Movement, Statement


# --------------------------------------------------------------------------- #
# MT940
# --------------------------------------------------------------------------- #

MT_TAG = re.compile(r"^:(\d{2}[A-Z]?):", re.MULTILINE)
MT_BALANCE = re.compile(r"^([CD])(\d{6})([A-Z]{3})([\d,]+)")
MT_LINE = re.compile(r"^(\d{6})(\d{4})?(R?[CD])([A-Z])?([\d,]+)([NFS][A-Z0-9]{3})?([^/\n]*)(?://([^\n]*))?(?:\n(.*))?",
                     re.DOTALL)


def _mt_date(text: str) -> str:
    try:
        return datetime.strptime(text, "%y%m%d").date().isoformat()
    except ValueError:
        return ""


def _mt_amount(text: str) -> Decimal | None:
    return to_decimal(text.replace(",", ".").rstrip(".") or None)


def _mt_balance(value: str) -> tuple[Decimal | None, str, str]:
    match = MT_BALANCE.match(value.strip())
    if not match:
        return None, "", ""
    amount = _mt_amount(match.group(4))
    if amount is not None and match.group(1) == "D":
        amount = -amount
    return amount, _mt_date(match.group(2)), match.group(3)


def _mt_details(text: str) -> tuple[str, str]:
    """(description, counterparty) of a :86: field, joining the structured ?20-?29 / ?32-?33 subfields when present."""
    flat = text.replace("\r", "").replace("\n", "")
    if re.search(r"\?\d{2}", flat):
        fields = dict()
        for code, value in re.findall(r"\?(\d{2})([^?]*)", flat):
            fields.setdefault(code, []).append(value)
        description = "".join("".join(fields.get(f"{n}", [])) for n in range(20, 30)).strip()
        name = "".join(fields.get("32", []) + fields.get("33", [])).strip()
        return description or flat, name
    for marker in ("/NAME/", "/ORDP/", "/BENM/"):
        if marker in flat:
            name = flat.split(marker, 1)[1].split("/", 1)[0].strip()
            return flat, name
    return re.sub(r"\s+", " ", text).strip(), ""


def read_mt940(text: str) -> list[Statement]:
    text = text.replace("\r\n", "\n")
    blocks = re.split(r"\n-\}?\s*\n|\n-\s*$|(?=\{1:)", text)
    statements = []
    for block in blocks:
        if ":20:" not in block:
            continue
        positions = [(m.group(1), m.start(), m.end()) for m in MT_TAG.finditer(block)]
        statement = Statement("MT940")
        last: Movement | None = None
        for index, (tag, _start, end) in enumerate(positions):
            stop = positions[index + 1][1] if index + 1 < len(positions) else len(block)
            value = block[end:stop].strip("\n")
            value = value.split("\n-}")[0].rstrip("-}\n ")
            if tag == "25":
                account = value.strip().split("/")[-1].strip()
                statement.account = normalize_iban(account) if re.match(r"^[A-Z]{2}\d{2}", account) else account
            elif tag == "28C":
                statement.number = value.strip()
            elif tag in ("60F", "60M"):
                if statement.opening is None:
                    statement.opening, statement.opening_date, statement.currency = _mt_balance(value)
            elif tag in ("62F", "62M"):
                statement.closing, statement.closing_date, currency = _mt_balance(value)
                statement.currency = statement.currency or currency
            elif tag == "64":
                statement.available = _mt_balance(value)[0]
            elif tag == "61":
                last = _mt_statement_line(value, statement)
                if last is not None:
                    statement.movements.append(last)
            elif tag == "86" and last is not None:
                description, name = _mt_details(value)
                last.description = (f"{last.description} / {description}" if last.description else description)[:400]
                last.counterparty = last.counterparty or name
                last = None
        statements.append(statement)
    if not statements:
        raise FinanceError("MT940: no statement (:20: ... :62F:) found")
    return statements


def _mt_statement_line(value: str, statement: Statement) -> Movement | None:
    match = MT_LINE.match(value.strip())
    if not match:
        statement.issues.append(f":61: line not understood: {value[:60]!r}")
        return None
    value_date = _mt_date(match.group(1))
    booking = value_date
    if match.group(2):
        booking_year = value_date[:4] if value_date else ""
        candidate = f"{booking_year}-{match.group(2)[:2]}-{match.group(2)[2:]}"
        try:
            booked = date.fromisoformat(candidate)
            valued = date.fromisoformat(value_date)
            if (booked - valued).days > 180:                 # booked in December for a January value date
                booked = booked.replace(year=booked.year - 1)
            elif (valued - booked).days > 180:
                booked = booked.replace(year=booked.year + 1)
            booking = booked.isoformat()
        except ValueError:
            pass
    amount = _mt_amount(match.group(5)) or Decimal(0)
    mark = match.group(3)
    if mark in ("D", "RC"):                                  # debit, or reversal of a credit
        amount = -amount
    reference = (match.group(7) or "").strip()
    return Movement(date=booking, amount=amount, currency=statement.currency, value_date=value_date,
                    reference="" if reference.upper() == "NONREF" else reference,
                    bank_reference=(match.group(8) or "").strip(), code=(match.group(6) or "").strip(),
                    description=(match.group(9) or "").strip())
