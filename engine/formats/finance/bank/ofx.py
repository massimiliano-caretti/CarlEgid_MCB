"""OFX statements."""

from __future__ import annotations

import re
from decimal import Decimal

from engine.formats.finance.common import (FinanceError, parse_amount,
                                   to_decimal)

from engine.formats.finance.bank.model import Movement, Statement


# --------------------------------------------------------------------------- #
# OFX / QIF
# --------------------------------------------------------------------------- #

def _ofx_value(block: str, tag: str) -> str:
    match = re.search(rf"<{tag}>([^<\r\n]*)", block, re.IGNORECASE)
    return match.group(1).strip() if match else ""


def _ofx_amount(text: str) -> Decimal | None:
    """An OFX amount: a plain number with "." (or, in some locales, ",") as the decimal mark and NEVER a thousands
    separator, so "50.000" is fifty, not fifty thousand (parse_amount would read it as an Italian thousands group)."""
    value = (text or "").strip().replace(" ", "")
    if re.fullmatch(r"[+-]?\d*[.,]?\d+", value):
        return to_decimal(value.replace(",", "."))
    return parse_amount(value)


def _ofx_date(text: str) -> str:
    digits = re.match(r"(\d{4})(\d{2})(\d{2})", text or "")
    return f"{digits.group(1)}-{digits.group(2)}-{digits.group(3)}" if digits else ""


def read_ofx(text: str) -> list[Statement]:
    statements = []
    for match in re.finditer(r"<(STMTRS|CCSTMTRS)>(.*?)</\1>", text, re.IGNORECASE | re.DOTALL):
        body = match.group(2)
        statement = Statement("OFX credit card" if match.group(1).upper() == "CCSTMTRS" else "OFX")
        statement.currency = _ofx_value(body, "CURDEF")
        statement.account = _ofx_value(body, "ACCTID")
        bank = _ofx_value(body, "BANKID")
        if bank and statement.account and not re.match(r"^[A-Z]{2}\d{2}", statement.account):
            statement.account = f"{bank} {statement.account}"
        ledger = re.search(r"<LEDGERBAL>(.*?)(</LEDGERBAL>|<AVAILBAL>|$)", body, re.IGNORECASE | re.DOTALL)
        if ledger:
            statement.closing = _ofx_amount(_ofx_value(ledger.group(1), "BALAMT"))
            statement.closing_date = _ofx_date(_ofx_value(ledger.group(1), "DTASOF"))
        available = re.search(r"<AVAILBAL>(.*?)(</AVAILBAL>|$)", body, re.IGNORECASE | re.DOTALL)
        if available:
            statement.available = _ofx_amount(_ofx_value(available.group(1), "BALAMT"))
        seen: set[str] = set()
        for transaction in re.finditer(r"<STMTTRN>(.*?)(?:</STMTTRN>|(?=<STMTTRN>)|(?=</BANKTRANLIST>))", body,
                                       re.IGNORECASE | re.DOTALL):
            item = transaction.group(1)
            fitid = _ofx_value(item, "FITID")
            if fitid:
                if fitid in seen:
                    statement.issues.append(f"transaction id {fitid} repeated")
                seen.add(fitid)
            name, memo = _ofx_value(item, "NAME"), _ofx_value(item, "MEMO")
            amount = _ofx_amount(_ofx_value(item, "TRNAMT"))
            if amount is None:
                statement.issues.append(f"transaction {fitid or '?'}: amount not a number")
            statement.movements.append(Movement(
                date=_ofx_date(_ofx_value(item, "DTPOSTED")), amount=amount or Decimal(0), currency=statement.currency,
                value_date=_ofx_date(_ofx_value(item, "DTAVAIL")), description=memo or name, counterparty=name,
                reference=_ofx_value(item, "CHECKNUM") or _ofx_value(item, "REFNUM"), bank_reference=fitid,
                code=_ofx_value(item, "TRNTYPE")))
        if statement.closing is not None:
            # OFX gives no opening balance: the one implied by the closing balance is shown, not checked
            statement.declared = {"implied_opening": statement.closing - sum((m.amount for m in statement.movements),
                                                                             Decimal(0))}
        statements.append(statement)
    if not statements:
        raise FinanceError("OFX: no bank or credit card statement (STMTRS / CCSTMTRS)")
    return statements
