"""Text descriptions of bank files for the model and the user (IBANs masked)."""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

from engine.formats.finance.common import (NOTICE, fmt_amount, mask_iban)

from engine.formats.finance.bank.model import Movement, PaymentOrder
from engine.formats.finance.bank.reading import read_bank_file
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.formats.finance.bank.model import Statement


# an IBAN written as one block or in groups of four ("IT60 X054 2811 1010 0000 0123 456")
IBAN_IN_TEXT = re.compile(r"\b[A-Z]{2}\d{2}(?:[A-Z0-9]{10,30}|(?: [A-Z0-9]{4}){2,7}(?: [A-Z0-9]{1,4})?)\b")


def mask_ibans(text: str) -> str:
    return IBAN_IN_TEXT.sub(lambda m: mask_iban(m.group(0)), text)


def describe_statements(kind: str, statements: list[Statement], max_listed: int = 50, mask: bool = True) -> str:
    out = []
    for number, statement in enumerate(statements, 1):
        account = mask_iban(statement.account) if mask and statement.account else statement.account
        title = f"{statement.format} statement" + (f" {number}/{len(statements)}" if len(statements) > 1 else "")
        out.append(f"{title}: account {account or '?'}" + (f" ({statement.owner})" if statement.owner else "")
                   + (f", {statement.currency}" if statement.currency else "")
                   + (f", number {statement.number}" if statement.number else ""))
        if statement.opening is not None:
            out.append(f"  Opening balance {statement.opening_date}: {fmt_amount(statement.opening, statement.currency)}")
        if statement.closing is not None:
            out.append(f"  Closing balance {statement.closing_date}: {fmt_amount(statement.closing, statement.currency)}")
        if statement.available is not None:
            out.append(f"  Available balance: {fmt_amount(statement.available, statement.currency)}")
        if "implied_opening" in statement.declared:
            out.append(f"  Implied opening balance (closing - movements): "
                       f"{fmt_amount(statement.declared['implied_opening'], statement.currency)}")
        if statement.declared.get("date_order"):
            out.append(f"  Dates read as {statement.declared['date_order']}/year"
                       + (f"; account type {statement.declared['type']}" if statement.declared.get("type") else ""))
        moves = statement.movements
        credits = sum((m.amount for m in moves if m.amount > 0), Decimal(0))
        debits = sum((m.amount for m in moves if m.amount < 0), Decimal(0))
        dates = sorted(m.date for m in moves if m.date)
        out.append(f"  {len(moves)} movements" + (f" from {dates[0]} to {dates[-1]}" if dates else "")
                   + f": credits {fmt_amount(credits, statement.currency)}, debits "
                   f"{fmt_amount(debits, statement.currency)}, net {fmt_amount(credits + debits, statement.currency)}")
        check = statement.balance_check()
        if check:
            out.append(f"  Balance check: {check}")
        for movement in moves[:max_listed]:      # descriptions often carry the counterparty's IBAN
            out.append(f"  - {mask_ibans(movement.line()) if mask else movement.line()}")
        if len(moves) > max_listed:
            out.append(f"  ... {len(moves) - max_listed} more movements")
        for issue in statement.issues:
            out.append(f"  Issue: {mask_ibans(issue) if mask else issue}")
    out.append(NOTICE)
    return "\n".join(out)


def describe_payment_order(order: PaymentOrder, max_listed: int = 50, mask: bool = True) -> str:
    debit = order.format.startswith("pain.008")
    what = "direct debit collection" if debit else "credit transfer order"
    out = [f"{order.format} {what}: message {order.message_id or '?'}"
           + (f", created {order.created}" if order.created else "")
           + (f", initiated by {order.initiator}" if order.initiator else ""),
           f"  {len(order.payments)} transactions, total {fmt_amount(order.total)} "
           f"(declared: NbOfTxs {order.declared_count or '-'}, CtrlSum {order.declared_sum or '-'})"]
    for block in order.blocks:
        iban = mask_iban(block.iban) if mask else block.iban
        role = "creditor" if debit else "debtor"
        out.append(f"  Block {block.id or '?'}: {role} {block.party or '?'} {iban} {block.bic}".rstrip()
                   + (f", date {block.date}" if block.date else "")
                   + (f", creditor id {block.creditor_id}" if block.creditor_id else "")
                   + (f", sequence {block.sequence}" if block.sequence else "")
                   + (f", scheme {block.scheme}" if block.scheme else "")
                   + f": {len(block.payments)} transactions, {fmt_amount(sum((p.amount for p in block.payments), Decimal(0)))}")
        for payment in block.payments[:max_listed]:
            target = mask_iban(payment.iban) if mask else payment.iban
            out.append(f"    - {fmt_amount(payment.amount, payment.currency)} {'from' if debit else 'to'} "
                       f"{payment.name or '?'} {target} {payment.bic}".rstrip()
                       + (f" | e2e {payment.end_to_end}" if payment.end_to_end else "")
                       + (f" | mandate {payment.mandate} of {payment.mandate_date}" if payment.mandate else "")
                       + (f" | {payment.remittance[:100]}" if payment.remittance else ""))
        if len(block.payments) > max_listed:
            out.append(f"    ... {len(block.payments) - max_listed} more")
    out.append("Checks: " + ("all passed (counts, control sums, IBAN / BIC, amounts, end-to-end ids)"
                             if not order.issues else f"{len(order.issues)} problems"))
    out += [f"  - {mask_ibans(issue) if mask else issue}" for issue in order.issues]
    out.append(NOTICE)
    return "\n".join(out)


def describe_bank_file(path: Path, max_listed: int = 50, mask: bool = True) -> str:
    """The readable view; account numbers / IBANs masked unless mask is False (the user asked for them)."""
    kind, content = read_bank_file(path)
    if isinstance(content, PaymentOrder):
        return f"Bank file {Path(path).name} ({kind})\n" + describe_payment_order(content, max_listed, mask)
    return f"Bank file {Path(path).name} ({kind})\n" + describe_statements(kind, content, max_listed, mask)


def short_description(path: Path) -> str:
    kind, content = read_bank_file(path)
    if isinstance(content, PaymentOrder):
        return (f"{kind} payment order: {len(content.payments)} transactions, total {fmt_amount(content.total)}"
                + (f", {len(content.issues)} problems" if content.issues else ", checks passed") + ". " + NOTICE)
    moves = sum(len(s.movements) for s in content)
    checks = [s.balance_check() for s in content if s.balance_check()]
    balance = "balances " + ("OK" if all(c.startswith("OK") for c in checks) else "DO NOT match") if checks else ""
    return (f"{kind} bank statement: {len(content)} statements, {moves} movements"
            + (f", {balance}" if balance else "") + ". " + NOTICE)


def movements_of(content) -> list[Movement]:
    """The movements of statements, or the transactions of a payment order as outgoing / incoming movements."""
    if isinstance(content, PaymentOrder):
        debit = content.format.startswith("pain.008")
        date_of = {id(p): b.date for b in content.blocks for p in b.payments}
        return [Movement(date=date_of.get(id(p), ""), amount=p.amount if debit else -p.amount, currency=p.currency,
                         description=p.remittance, counterparty=p.name, counterparty_iban=p.iban,
                         reference=p.end_to_end) for p in content.payments]
    return [m for statement in content for m in statement.movements]
