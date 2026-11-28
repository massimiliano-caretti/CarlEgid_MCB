"""ISO 20022 CAMT.052 / .053 / .054 statements."""

from __future__ import annotations

from decimal import Decimal
from xml.etree import ElementTree

from engine.formats.finance.common import (FinanceError, child, children, descendants, first_text,
                                   fmt_amount, local, normalize_iban, same_amount, text_of, to_decimal)

from engine.formats.finance.bank.common import _amount_of, _iso_date, _party_iban, _signed
from engine.formats.finance.bank.model import Movement, Statement


def read_camt(root: ElementTree.Element, kind: str) -> list[Statement]:
    statements = []
    containers = [n for n in root.iter() if local(n.tag) in ("Stmt", "Rpt", "Ntfctn")]
    for node in containers:
        statement = Statement(kind)
        account = child(node, "Acct")
        statement.account = normalize_iban(_party_iban(account))
        statement.currency = text_of(account, "Ccy")
        statement.owner = first_text(account, ("Ownr", "Nm"))
        statement.number = first_text(node, ("ElctrncSeqNb",), ("Id",))
        for balance in children(node, "Bal"):
            code = first_text(balance, ("Tp", "CdOrPrtry", "Cd"), ("Tp", "CdOrPrtry", "Prtry"))
            amount, currency = _amount_of(balance)
            value = _signed(amount, text_of(balance, "CdtDbtInd"))
            statement.currency = statement.currency or currency
            when = _iso_date(child(balance, "Dt"))
            if code in ("OPBD", "PRCD") and statement.opening is None:
                statement.opening, statement.opening_date = value, when
            elif code in ("CLBD",):
                statement.closing, statement.closing_date = value, when
            elif code in ("CLAV", "ITAV") and statement.available is None:
                statement.available = value
        summary = child(node, "TxsSummry", "TtlNtries")
        if summary is not None:
            statement.declared = {"entries": text_of(summary, "NbOfNtries"), "sum": text_of(summary, "Sum"),
                                  "net": text_of(summary, "TtlNetNtry", "Amt") or text_of(summary, "TtlNetNtryAmt"),
                                  "net_sign": text_of(summary, "TtlNetNtry", "CdtDbtInd") or text_of(summary, "CdtDbtInd")}
        for entry in children(node, "Ntry"):
            statement.movements.append(_camt_entry(entry, statement.currency))
        _camt_declared_check(statement)
        statements.append(statement)
    if not statements:
        raise FinanceError(f"{kind}: no statement / notification found")
    return statements


def _camt_entry(entry: ElementTree.Element, currency: str) -> Movement:
    amount, ccy = _amount_of(entry)
    indicator = text_of(entry, "CdtDbtInd")
    status = text_of(entry, "Sts", "Cd") or text_of(entry, "Sts")
    movement = Movement(date=_iso_date(child(entry, "BookgDt")), amount=_signed(amount, indicator),
                        currency=ccy or currency, value_date=_iso_date(child(entry, "ValDt")),
                        bank_reference=text_of(entry, "AcctSvcrRef"), status=status.upper())
    code = child(entry, "BkTxCd")
    movement.code = "/".join(filter(None, (first_text(code, ("Domn", "Cd")), first_text(code, ("Domn", "Fmly", "Cd")),
                                           first_text(code, ("Domn", "Fmly", "SubFmlyCd")),
                                           first_text(code, ("Prtry", "Cd")))))
    details = list(descendants(child(entry, "NtryDtls"), "TxDtls"))
    texts, references = [], []
    for detail in details:
        parties = child(detail, "RltdPties")
        side = "Dbtr" if indicator.upper() == "CRDT" else "Cdtr"
        name = first_text(parties, (side, "Nm"), (side, "Pty", "Nm"), ("Ultmt" + side, "Nm"))
        if name and not movement.counterparty:
            movement.counterparty = name
            movement.counterparty_iban = normalize_iban(_party_iban(child(parties, side + "Acct")))
        reference = text_of(detail, "Refs", "EndToEndId")
        if reference and reference.upper() != "NOTPROVIDED":
            references.append(reference)
        remittance = child(detail, "RmtInf")
        texts += [(u.text or "").strip() for u in children(remittance, "Ustrd") if (u.text or "").strip()]
        for structured in children(remittance, "Strd"):
            creditor_ref = first_text(structured, ("CdtrRefInf", "Ref"))
            invoice_ref = first_text(structured, ("RfrdDocInf", "Nb"))
            texts += [t for t in (invoice_ref, creditor_ref) if t]
        info = text_of(detail, "AddtlTxInf")
        if info:
            texts.append(info)
    entry_info = text_of(entry, "AddtlNtryInf")
    if entry_info:
        texts.append(entry_info)
    movement.description = " / ".join(dict.fromkeys(texts))[:400]
    movement.reference = ", ".join(dict.fromkeys(references))[:120]
    if len(details) > 1:
        movement.description = f"batch of {len(details)} transactions" + (
            f": {movement.description}" if movement.description else "")
    return movement


def _camt_declared_check(statement: Statement) -> None:
    declared = statement.declared
    if not declared:
        return
    if declared.get("entries") and declared["entries"].isdigit() and int(declared["entries"]) != len(statement.movements):
        statement.issues.append(f"the summary declares {declared['entries']} entries, {len(statement.movements)} found")
    total = to_decimal(declared.get("sum"))
    if total is not None:
        found = sum((abs(m.amount) for m in statement.movements), Decimal(0))
        if not same_amount(total, found):
            statement.issues.append(f"the summary declares a sum of {fmt_amount(total)}, the entries add up to "
                                    f"{fmt_amount(found)}")
