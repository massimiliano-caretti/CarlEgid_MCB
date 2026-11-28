"""Bank statements and payment orders as data (movements, statements, payments)."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from engine.formats.finance.common import (fmt_amount, same_amount)



@dataclass
class Movement:
    date: str = ""                         # booking date YYYY-MM-DD
    amount: Decimal = Decimal(0)           # signed: credit (money in) > 0, debit (money out) < 0
    currency: str = ""
    value_date: str = ""
    description: str = ""
    counterparty: str = ""
    counterparty_iban: str = ""
    reference: str = ""                    # end-to-end id / customer reference
    bank_reference: str = ""
    code: str = ""                         # bank transaction code / CBI causale / OFX type
    status: str = ""                       # BOOK / PDNG / INFO (camt)

    @property
    def direction(self) -> str:
        return "in" if self.amount > 0 else "out"

    def line(self) -> str:
        parts = [self.date or "?", fmt_amount(self.amount, self.currency)]
        if self.counterparty:
            parts.append(self.counterparty[:40])
        if self.description:
            parts.append(self.description[:90])
        if self.reference:
            parts.append(f"ref {self.reference[:35]}")
        if self.status and self.status != "BOOK":
            parts.append(f"[{self.status}]")
        return " | ".join(parts)


@dataclass
class Statement:
    format: str
    account: str = ""
    currency: str = ""
    owner: str = ""
    number: str = ""
    opening: Decimal | None = None
    opening_date: str = ""
    closing: Decimal | None = None
    closing_date: str = ""
    available: Decimal | None = None
    movements: list[Movement] = field(default_factory=list)
    declared: dict = field(default_factory=dict)          # counts / sums the file declares (checked)
    issues: list[str] = field(default_factory=list)

    def balance_check(self) -> str:
        """'OK: ...' / 'MISMATCH: ...' / '' (when a balance is missing)."""
        if self.opening is None or self.closing is None:
            return ""
        booked = sum((m.amount for m in self.movements if m.status in ("", "BOOK")), Decimal(0))
        expected = self.opening + booked
        status = "OK" if same_amount(expected, self.closing) else "MISMATCH"
        text = (f"{status}: opening {fmt_amount(self.opening, self.currency)} + movements "
                f"{fmt_amount(booked, self.currency)} = {fmt_amount(expected, self.currency)}, closing "
                f"{fmt_amount(self.closing, self.currency)}")
        if status != "OK":
            text += f" (difference {fmt_amount(self.closing - expected, self.currency)})"
        return text


@dataclass
class Payment:
    """One transaction of a payment order (pain.001 credit transfer / pain.008 direct debit)."""
    amount: Decimal
    currency: str = "EUR"
    name: str = ""                          # creditor (pain.001) / debtor (pain.008)
    iban: str = ""
    bic: str = ""
    end_to_end: str = ""
    remittance: str = ""
    mandate: str = ""
    mandate_date: str = ""


@dataclass
class PaymentBlock:
    id: str = ""
    method: str = ""
    date: str = ""                          # requested execution / collection date
    party: str = ""                         # debtor (pain.001) / creditor (pain.008)
    iban: str = ""
    bic: str = ""
    creditor_id: str = ""
    sequence: str = ""
    scheme: str = ""
    declared_count: str = ""
    declared_sum: str = ""
    payments: list[Payment] = field(default_factory=list)


@dataclass
class PaymentOrder:
    format: str                             # pain.001 / pain.008 (version)
    message_id: str = ""
    created: str = ""
    initiator: str = ""
    declared_count: str = ""
    declared_sum: str = ""
    blocks: list[PaymentBlock] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)

    @property
    def payments(self) -> list[Payment]:
        return [p for block in self.blocks for p in block.payments]

    @property
    def total(self) -> Decimal:
        return sum((p.amount for p in self.payments), Decimal(0))
