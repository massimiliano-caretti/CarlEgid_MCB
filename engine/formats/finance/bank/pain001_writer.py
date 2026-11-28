"""Writing a PAIN.001 payment order."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from xml.etree import ElementTree

from engine.formats.finance.common import (bic_problem, iban_problem, normalize_iban, same_amount, sepa_text,
                                   to_decimal)

from engine.formats.finance.bank.model import PaymentOrder
from engine.formats.finance.bank.reading import read_bank_bytes


# --------------------------------------------------------------------------- #
# pain.001.001.09 creation
# --------------------------------------------------------------------------- #

PAIN001_09 = "urn:iso:std:iso:20022:tech:xsd:pain.001.001.09"
# One decimal mark with at most 2 decimals; thousands grouping only before a decimal part of the other mark.
# "250.500" (250.5 or 250 500?) is refused, never guessed (review 2026-10-29)
STRICT_AMOUNT = re.compile(r"(\d+)(?:[.,](\d{1,2}))?|(\d{1,3}(?:\.\d{3})+),(\d{1,2})|(\d{1,3}(?:,\d{3})+)\.(\d{1,2})")


def strict_amount(text: str) -> Decimal | None:
    """The amount of a payment order written as text, or None when it is not unambiguous."""
    text = text.strip()
    sign = "-" if text.startswith("-") else ""
    match = STRICT_AMOUNT.fullmatch(text[1:] if text[:1] in "+-" else text)
    if not match:
        return None
    groups = match.groups()
    whole, fraction = next((groups[i], groups[i + 1]) for i in (0, 2, 4) if groups[i] is not None)
    return to_decimal(f"{sign}{whole.replace('.', '').replace(',', '')}.{fraction or '0'}")


def build_pain001(order: dict, now: datetime | None = None) -> tuple[bytes, list[str], list[str]]:
    """
    (XML bytes, errors, notes) of a SEPA credit transfer pain.001.001.09 from
    {"debtor": {"name", "iban", "bic"?}, "execution_date": "YYYY-MM-DD", "message_id"?, "batch_booking"?,
     "payments": [{"name", "iban", "bic"?, "amount", "currency"? (EUR), "end_to_end_id"?, "remittance"?}]}.
    Errors make the file unusable (nothing is written by the caller); notes say what was adapted (SEPA characters).
    """
    now = now or datetime.now().replace(microsecond=0)
    errors, notes = [], []
    debtor = order.get("debtor") or {}
    if not isinstance(debtor, dict):
        debtor = {}
    payments = order.get("payments") or []
    if not isinstance(payments, list) or not payments:
        errors.append("payments: at least one payment is needed")
        payments = []

    def clean(text, limit, where):
        value, changed = sepa_text(text, limit)
        if changed and value:
            notes.append(f"{where}: written as {value!r} (SEPA character set / length {limit})")
        return value

    debtor_name = clean(debtor.get("name", ""), 70, "debtor name")
    if not debtor_name:
        errors.append("debtor.name missing")
    debtor_iban = normalize_iban(debtor.get("iban", ""))
    if problem := iban_problem(debtor_iban):
        errors.append(f"debtor: {problem}")
    debtor_bic = str(debtor.get("bic") or "").strip().upper()
    if debtor_bic and (problem := bic_problem(debtor_bic)):
        errors.append(f"debtor: {problem}")
    execution = str(order.get("execution_date") or now.date().isoformat())[:10]
    try:
        when = date.fromisoformat(execution)
        if when < now.date():
            errors.append(f"execution_date {execution} is in the past")
    except ValueError:
        errors.append(f"execution_date {execution!r} is not YYYY-MM-DD")
    message_id = clean(order.get("message_id") or f"MSG-{now:%Y%m%d%H%M%S}", 35, "message_id")
    rows = []
    total = Decimal(0)
    seen_ids = set()
    for number, payment in enumerate(payments, 1):
        where = f"payment {number}"
        if not isinstance(payment, dict):
            errors.append(f"{where}: not an object")
            continue
        amount = strict_amount(payment.get("amount")) if isinstance(payment.get("amount"), str) \
            else to_decimal(payment.get("amount"))
        if amount is None and isinstance(payment.get("amount"), str):
            errors.append(f"{where}: amount {payment.get('amount')!r} is not unambiguous: write it with one decimal "
                          "mark and at most 2 decimals (e.g. 250.50)")
            continue
        if amount is None or amount <= 0:
            errors.append(f"{where}: amount {payment.get('amount')!r} must be a positive number")
            continue
        if amount.as_tuple().exponent < -2:
            errors.append(f"{where}: amount {amount} has more than 2 decimals")
            continue
        if amount > Decimal("999999999.99"):
            errors.append(f"{where}: amount above 999,999,999.99")
            continue
        currency = str(payment.get("currency") or "EUR").upper()
        if currency != "EUR":
            errors.append(f"{where}: currency {currency}: SEPA credit transfers are in EUR")
        name = clean(payment.get("name") or payment.get("creditor_name") or "", 70, f"{where} name")
        if not name:
            errors.append(f"{where}: creditor name missing")
        iban = normalize_iban(payment.get("iban", ""))
        if problem := iban_problem(iban):
            errors.append(f"{where}: {problem}")
        bic = str(payment.get("bic") or "").strip().upper()
        if bic and (problem := bic_problem(bic)):
            errors.append(f"{where}: {problem}")
        end_to_end = clean(payment.get("end_to_end_id") or f"{message_id[:28]}-{number}", 35, f"{where} end_to_end_id")
        if end_to_end in seen_ids:
            errors.append(f"{where}: end_to_end_id {end_to_end} repeated")
        seen_ids.add(end_to_end)
        remittance = clean(payment.get("remittance") or payment.get("description") or "", 140, f"{where} remittance")
        total += amount
        rows.append({"amount": amount.quantize(Decimal("0.01")), "name": name, "iban": iban, "bic": bic,
                     "e2e": end_to_end, "remittance": remittance})
    if errors:
        return b"", errors, notes
    count = str(len(rows))
    control = f"{total.quantize(Decimal('0.01'))}"
    ns = PAIN001_09
    ElementTree.register_namespace("", ns)

    def sub(parent, tag, text=None, **attrs):
        node = ElementTree.SubElement(parent, f"{{{ns}}}{tag}", attrs)
        if text is not None:
            node.text = text
        return node

    root = ElementTree.Element(f"{{{ns}}}Document")
    initiation = sub(root, "CstmrCdtTrfInitn")
    header = sub(initiation, "GrpHdr")
    sub(header, "MsgId", message_id)
    sub(header, "CreDtTm", now.isoformat())
    sub(header, "NbOfTxs", count)
    sub(header, "CtrlSum", control)
    sub(sub(header, "InitgPty"), "Nm", debtor_name)
    info = sub(initiation, "PmtInf")
    sub(info, "PmtInfId", f"{message_id[:30]}-P1")
    sub(info, "PmtMtd", "TRF")
    sub(info, "BtchBookg", "true" if order.get("batch_booking", True) else "false")
    sub(info, "NbOfTxs", count)
    sub(info, "CtrlSum", control)
    sub(sub(sub(info, "PmtTpInf"), "SvcLvl"), "Cd", "SEPA")
    sub(sub(info, "ReqdExctnDt"), "Dt", execution)
    sub(sub(info, "Dbtr"), "Nm", debtor_name)
    sub(sub(sub(info, "DbtrAcct"), "Id"), "IBAN", debtor_iban)
    agent = sub(sub(info, "DbtrAgt"), "FinInstnId")
    if debtor_bic:
        sub(agent, "BICFI", debtor_bic)
    else:
        sub(sub(agent, "Othr"), "Id", "NOTPROVIDED")
    sub(info, "ChrgBr", "SLEV")
    for row in rows:
        tx = sub(info, "CdtTrfTxInf")
        sub(sub(tx, "PmtId"), "EndToEndId", row["e2e"])
        sub(sub(tx, "Amt"), "InstdAmt", f"{row['amount']}", Ccy="EUR")
        if row["bic"]:
            sub(sub(sub(tx, "CdtrAgt"), "FinInstnId"), "BICFI", row["bic"])
        sub(sub(tx, "Cdtr"), "Nm", row["name"])
        sub(sub(sub(tx, "CdtrAcct"), "Id"), "IBAN", row["iban"])
        if row["remittance"]:
            sub(sub(tx, "RmtInf"), "Ustrd", row["remittance"])
    ElementTree.indent(root, space="  ")
    data = b'<?xml version="1.0" encoding="UTF-8"?>\n' + ElementTree.tostring(root, encoding="utf-8")
    # round trip: the written file is read back and every check run on it
    _kind, reread = read_bank_bytes(data, ".xml")
    if not isinstance(reread, PaymentOrder) or reread.issues or len(reread.payments) != len(rows) \
            or not same_amount(reread.total, total):
        problems = reread.issues if isinstance(reread, PaymentOrder) else ["not read back as a payment order"]
        return b"", [f"the written file failed its own checks: {'; '.join(problems)}"], notes
    return data, [], notes
