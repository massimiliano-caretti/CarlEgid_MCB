"""Italian CBI statements."""

from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal

from engine.formats.finance.common import (FinanceError, iban_problem, to_decimal)

from engine.formats.finance.bank.model import Movement, Statement


# --------------------------------------------------------------------------- #
# CBI "RH" (Rendicontazione movimenti di conto corrente)
# --------------------------------------------------------------------------- #

CBI_AMOUNT = re.compile(r"(\d{6})([DC])(\d{1,12},\d{2})")


def _cbi_date(text: str) -> str:
    try:
        return datetime.strptime(text, "%d%m%y").date().isoformat()
    except ValueError:
        return ""


def _cbi_amount(text: str) -> Decimal | None:
    return to_decimal(text.strip().replace(",", ".")) if re.fullmatch(r"\s*\d+,\d{2}\s*", text or "") else None


def read_cbi(text: str) -> list[Statement]:
    """
    CBI RH flow, 120-character records. Positions (1-based) from the CBI "Rendicontazione movimenti di conto
    corrente" layout: 61 = progressive 4-10, ABI 24-28 (bank), CIN 52, ABI 53-57, CAB 58-62, account 63-74,
    currency 75-77, accounting date 78-83 (DDMMYY), sign 84, opening balance 85-99 ("000000001234,56"), country
    100-101, IBAN check digits 102-103; 62 = progressive 4-10, movement number 11-13, value date 14-19, booking
    date 20-25, sign 26, amount 27-41, CBI reason 42-43, internal reason 44-45, cheque number 46-61, bank reference
    62-77, customer reference / description 78-120; 63 = details 14-120 of the movement above; 64 = currency
    11-13, date 14-19, sign 20, closing book balance 21-35, sign 36, available balance 37-51. When a slice does
    not hold a number the record is scanned for date + sign + amount (and the balance check tells if it went wrong).
    """
    statements: list[Statement] = []
    statement: Statement | None = None
    last: Movement | None = None
    trailer = {}
    for raw in re.split(r"\r?\n", text):
        if not raw.strip():
            continue
        record = raw if raw.startswith(" ") else " " + raw          # the filler blank is sometimes trimmed
        record = record.ljust(120)
        kind = record[1:3]
        if kind == "RH":
            trailer = {"sender": record[3:8].strip(), "receiver": record[8:13].strip(),
                       "created": _cbi_date(record[13:19]), "name": record[19:39].strip()}
        elif kind == "61":
            statement = Statement("CBI RH")
            statement.number = record[3:10].strip()
            statement.currency = record[74:77].strip() or "EUR"
            country, check = record[99:101], record[101:103]
            cin, abi, cab, account = record[51:52], record[52:57], record[57:62], record[62:74]
            candidate = f"{country}{check}{cin}{abi}{cab}{account}".replace(" ", "")
            if country.strip() and not iban_problem(candidate):
                statement.account = candidate
            else:
                statement.account = f"ABI {abi} CAB {cab} account {account.strip()}".strip()
            amount, when = _cbi_amount(record[84:99]), _cbi_date(record[77:83])
            sign = record[83]
            if amount is None or sign not in "DC":
                match = CBI_AMOUNT.search(record[60:])
                if match:
                    when, sign, amount = _cbi_date(match.group(1)), match.group(2), _cbi_amount(match.group(3))
            if amount is not None:
                statement.opening = -amount if sign == "D" else amount
                statement.opening_date = when
            else:
                statement.issues.append("61 record: opening balance not read")
            statements.append(statement)
            last = None
        elif kind == "62" and statement is not None:
            amount, sign = _cbi_amount(record[26:41]), record[25]
            value_date, booking = _cbi_date(record[13:19]), _cbi_date(record[19:25])
            if amount is None or sign not in "DC":
                match = CBI_AMOUNT.search(record[13:])
                if not match:
                    statement.issues.append(f"62 record not understood: {record[:50].strip()!r}")
                    continue
                booking, sign, amount = _cbi_date(match.group(1)), match.group(2), _cbi_amount(match.group(3))
            last = Movement(date=booking or value_date, amount=-amount if sign == "D" else amount,
                            currency=statement.currency, value_date=value_date, code=record[41:43].strip(),
                            reference=record[45:61].strip().lstrip("0"), bank_reference=record[61:77].strip(),
                            description=re.sub(r"\s+", " ", record[77:120]).strip())
            statement.movements.append(last)
        elif kind == "63" and last is not None:
            raw_extra = record[13:120].rstrip()
            extra = re.sub(r"\s+", " ", raw_extra).strip()
            if extra:
                last.description = f"{last.description} {extra}".strip()[:400]
                name = re.search(r"(?:ORD(?:INANTE)?|BEN(?:EFICIARIO)?|DA|A FAVORE DI)[:.]?\s+([A-Z][\w .&'-]{2,60}?)"
                                 r"(?:\s{2,}|\s+(?:IBAN|CRO|TRN|BIC|CAUS|RIF|INFO)\b|$)", raw_extra)
                if name and not last.counterparty:
                    last.counterparty = name.group(1).strip()
        elif kind == "64" and statement is not None:
            amount, sign = _cbi_amount(record[20:35]), record[19]
            when = _cbi_date(record[13:19])
            if amount is None or sign not in "DC":
                match = CBI_AMOUNT.search(record[10:])
                if match:
                    when, sign, amount = _cbi_date(match.group(1)), match.group(2), _cbi_amount(match.group(3))
            if amount is not None:
                statement.closing, statement.closing_date = (-amount if sign == "D" else amount), when
            available, available_sign = _cbi_amount(record[36:51]), record[35]
            if available is not None and available_sign in "DC":
                statement.available = -available if available_sign == "D" else available
        elif kind == "EF":
            trailer["statements"] = record[45:52].strip().lstrip("0") or "0"
            trailer["records"] = record[82:89].strip().lstrip("0") or "0"
    if not statements:
        raise FinanceError("CBI: no 61 (opening balance) record")
    if trailer.get("statements", "").isdigit() and int(trailer["statements"]) != len(statements):
        statements[-1].issues.append(f"EF trailer declares {trailer['statements']} statements, {len(statements)} read")
    for item in statements:
        item.declared = {k: v for k, v in trailer.items() if k in ("sender", "receiver", "created", "name")}
    return statements
