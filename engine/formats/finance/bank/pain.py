"""ISO 20022 PAIN.001 payment orders and their checks."""

from __future__ import annotations

from decimal import Decimal
from xml.etree import ElementTree

from engine.formats.finance.common import (FinanceError, bic_problem, child, children, descendants, first_text,
                                   iban_problem, normalize_iban, same_amount, text_of, to_decimal)

from engine.formats.finance.bank.common import _iso_date, _party_iban
from engine.formats.finance.bank.model import Payment, PaymentBlock, PaymentOrder


def read_pain(root: ElementTree.Element, kind: str) -> PaymentOrder:
    """pain.001 credit transfers / pain.008 direct debits (ISO and CBI variants): every block and transaction."""
    debit = kind.startswith("pain.008")
    order = PaymentOrder(kind)
    header = next(descendants(root, "GrpHdr"), None)
    order.message_id = text_of(header, "MsgId")
    order.created = text_of(header, "CreDtTm")
    order.initiator = first_text(header, ("InitgPty", "Nm"))
    order.declared_count = text_of(header, "NbOfTxs")
    order.declared_sum = text_of(header, "CtrlSum")
    for info in descendants(root, "PmtInf"):
        block = PaymentBlock(id=text_of(info, "PmtInfId"), method=text_of(info, "PmtMtd"),
                             declared_count=text_of(info, "NbOfTxs"), declared_sum=text_of(info, "CtrlSum"))
        own = "Cdtr" if debit else "Dbtr"
        block.date = (text_of(info, "ReqdColltnDt") if debit else
                      (_iso_date(child(info, "ReqdExctnDt")) or text_of(info, "ReqdExctnDt")))[:10]
        block.party = first_text(info, (own, "Nm"))
        block.iban = normalize_iban(_party_iban(child(info, own + "Acct")))
        block.bic = first_text(info, (own + "Agt", "FinInstnId", "BICFI"), (own + "Agt", "FinInstnId", "BIC"))
        block.creditor_id = first_text(info, ("CdtrSchmeId", "Id", "PrvtId", "Othr", "Id"))
        block.sequence = first_text(info, ("PmtTpInf", "SeqTp"))
        block.scheme = first_text(info, ("PmtTpInf", "LclInstrm", "Cd"), ("PmtTpInf", "SvcLvl", "Cd"))
        other = "Dbtr" if debit else "Cdtr"
        for tx in children(info, "DrctDbtTxInf" if debit else "CdtTrfTxInf"):
            amount_node = child(tx, "InstdAmt") if debit else child(tx, "Amt", "InstdAmt")
            amount = to_decimal(amount_node.text) if amount_node is not None else None
            payment = Payment(amount=amount if amount is not None else Decimal(0),
                              currency=amount_node.get("Ccy", "EUR") if amount_node is not None else "",
                              name=first_text(tx, (other, "Nm")),
                              iban=normalize_iban(_party_iban(child(tx, other + "Acct"))),
                              bic=first_text(tx, (other + "Agt", "FinInstnId", "BICFI"),
                                             (other + "Agt", "FinInstnId", "BIC")),
                              end_to_end=text_of(tx, "PmtId", "EndToEndId"),
                              remittance=" ".join((u.text or "").strip() for u in descendants(child(tx, "RmtInf"), "Ustrd")),
                              mandate=first_text(tx, ("DrctDbtTx", "MndtRltdInf", "MndtId")),
                              mandate_date=first_text(tx, ("DrctDbtTx", "MndtRltdInf", "DtOfSgntr")))
            if amount is None:
                order.issues.append(f"transaction {payment.end_to_end or '?'}: amount missing or not a number")
            block.payments.append(payment)
        order.blocks.append(block)
    if not order.blocks:
        raise FinanceError(f"{kind}: no payment information block (PmtInf)")
    order.issues += payment_order_checks(order)
    return order


def payment_order_checks(order: PaymentOrder) -> list[str]:
    """NbOfTxs / CtrlSum at group and block level, IBAN / BIC, end-to-end ids, SEPA amount and currency rules."""
    issues = []

    def compare(where: str, count: str, total: str, payments: list[Payment]) -> None:
        if count:
            if not count.isdigit() or int(count) != len(payments):
                issues.append(f"{where}: NbOfTxs {count} but {len(payments)} transactions")
        if total:
            declared = to_decimal(total)
            found = sum((p.amount for p in payments), Decimal(0))
            if declared is None or not same_amount(declared, found):
                issues.append(f"{where}: CtrlSum {total} but the transactions add up to {found}")

    compare("group header", order.declared_count, order.declared_sum, order.payments)
    for block in order.blocks:
        compare(f"block {block.id or '?'}", block.declared_count, block.declared_sum, block.payments)
        if block.iban and (problem := iban_problem(block.iban)):
            issues.append(f"block {block.id or '?'}: {problem}")
        if block.bic and (problem := bic_problem(block.bic)):
            issues.append(f"block {block.id or '?'}: {problem}")
    seen = set()
    for number, payment in enumerate(order.payments, 1):
        where = f"transaction {number} ({payment.end_to_end or 'no end-to-end id'})"
        if payment.iban:
            problem = iban_problem(payment.iban)
            if problem:
                issues.append(f"{where}: {problem}")
        else:
            issues.append(f"{where}: IBAN missing")
        if payment.bic and (problem := bic_problem(payment.bic)):
            issues.append(f"{where}: {problem}")
        if payment.amount <= 0:
            issues.append(f"{where}: amount must be positive")
        elif payment.amount.as_tuple().exponent < -2:
            issues.append(f"{where}: more than 2 decimals")
        elif payment.amount > Decimal("999999999.99"):
            issues.append(f"{where}: amount above the SEPA maximum 999,999,999.99")
        if payment.currency and payment.currency != "EUR":
            issues.append(f"{where}: currency {payment.currency} (SEPA transfers are in EUR)")
        if payment.end_to_end and payment.end_to_end != "NOTPROVIDED":
            if payment.end_to_end in seen:
                issues.append(f"{where}: end-to-end id repeated")
            seen.add(payment.end_to_end)
        if payment.mandate == "" and order.format.startswith("pain.008"):
            issues.append(f"{where}: mandate id missing")
    return issues
