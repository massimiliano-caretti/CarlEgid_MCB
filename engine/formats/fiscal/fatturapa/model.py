"""The FatturaPA invoice model: parties, lines, summaries, withholdings, funds, payments, bodies."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from engine.formats.fiscal import codes


CENT = Decimal("0.01")
ONE_EURO = Decimal("1.00")
MAX_SDI_FILE_BYTES = 5 * 1024 * 1024        # the SdI accepts single invoice files up to 5 MB
SIMPLIFIED_LIMIT = Decimal("400.00")        # simplified invoices: total up to 400 EUR (DM 10 May 2019)
DECIMAL_TEXT = re.compile(r"[+-]?\d{1,18}(\.\d{1,8})?")
SDI_FILE_NAME = re.compile(r"^[A-Z]{2}[A-Za-z0-9]{2,28}_[A-Za-z0-9]{1,5}\.xml(\.p7m)?$", re.IGNORECASE)


class InvoiceError(ValueError):
    """The bytes are not a FatturaPA document."""


@dataclass
class Issue:
    level: str                    # error (the SdI would reject it / the arithmetic is wrong) | warning | info
    message: str
    code: str = ""                # SdI error code when the check mirrors one
    where: str = ""               # document number / line

    def text(self) -> str:
        prefix = f"[{self.level}{' ' + self.code if self.code else ''}]"
        return f"{prefix} {self.where + ': ' if self.where else ''}{self.message}"


@dataclass
class Party:
    name: str = ""
    vat_country: str = ""
    vat_code: str = ""
    tax_code: str = ""            # codice fiscale
    regime: str = ""
    address: dict = field(default_factory=dict)
    rea: str = ""

    @property
    def vat(self) -> str:
        return f"{self.vat_country}{self.vat_code}" if self.vat_code else ""

    def line(self) -> str:
        parts = [self.name or "(no name)"]
        if self.vat:
            parts.append(f"VAT {self.vat}")
        if self.tax_code:
            parts.append(f"CF {self.tax_code}")
        if self.regime:
            parts.append(f"regime {self.regime} ({codes.FISCAL_REGIMES.get(self.regime, 'unknown code')})")
        place = ", ".join(v for v in (" ".join(x for x in (self.address.get("street", ""), self.address.get("number", "")) if x),
                                      " ".join(x for x in (self.address.get("cap", ""), self.address.get("city", ""),
                                                           f"({self.address['province']})" if self.address.get("province") else "") if x),
                                      self.address.get("country", "")) if v)
        if place:
            parts.append(place)
        return " - ".join(parts)


@dataclass
class Line:
    number: str = ""
    description: str = ""
    quantity: Decimal | None = None
    unit: str = ""
    unit_price: Decimal | None = None
    total: Decimal | None = None
    rate: Decimal | None = None
    nature: str = ""
    withholding: bool = False
    discounts: list[tuple[str, Decimal | None, Decimal | None]] = field(default_factory=list)   # (SC|MG, %, amount)
    vat_amount: Decimal | None = None       # simplified invoice: DatiIVA/Imposta


@dataclass
class SummaryRow:
    rate: Decimal | None = None
    nature: str = ""
    taxable: Decimal | None = None
    tax: Decimal | None = None
    vat_due: str = ""
    rounding: Decimal | None = None
    accessory: Decimal | None = None
    reference: str = ""


@dataclass
class Withholding:
    kind: str = ""
    amount: Decimal | None = None
    rate: Decimal | None = None
    reason: str = ""


@dataclass
class Fund:
    kind: str = ""
    rate: Decimal | None = None
    amount: Decimal | None = None
    base: Decimal | None = None
    vat_rate: Decimal | None = None
    withholding: bool = False
    nature: str = ""


@dataclass
class Payment:
    method: str = ""
    due: str = ""
    amount: Decimal | None = None
    iban: str = ""
    beneficiary: str = ""


@dataclass
class Body:
    doc_type: str = ""
    currency: str = ""
    date: str = ""
    number: str = ""
    reasons: list[str] = field(default_factory=list)
    total: Decimal | None = None
    rounding: Decimal | None = None
    stamp_virtual: str = ""
    stamp_amount: Decimal | None = None
    has_stamp: bool = False
    withholdings: list[Withholding] = field(default_factory=list)
    funds: list[Fund] = field(default_factory=list)
    doc_discounts: list[tuple[str, Decimal | None, Decimal | None]] = field(default_factory=list)
    lines: list[Line] = field(default_factory=list)
    summary: list[SummaryRow] = field(default_factory=list)
    payment_conditions: str = ""
    payments: list[Payment] = field(default_factory=list)
    attachments: list[dict] = field(default_factory=list)
    linked: list[str] = field(default_factory=list)          # DatiFattureCollegate / DatiFatturaRettificata
    orders: list[str] = field(default_factory=list)
    ddt: list[str] = field(default_factory=list)
    bad_numbers: list[str] = field(default_factory=list)      # fields whose value is not a number

    _simplified: bool = False

    def _line_vat(self, line: Line) -> Decimal:
        """Simplified invoice: the VAT of a line, given as an amount or as a rate on the VAT-included Importo."""
        if line.vat_amount is not None:
            return line.vat_amount
        if line.rate and line.total is not None:
            return _round(line.total * line.rate / (100 + line.rate))
        return Decimal(0)

    @property
    def taxable_total(self) -> Decimal:
        if self._simplified:
            return sum(((line.total or Decimal(0)) - self._line_vat(line) for line in self.lines), Decimal(0))
        return sum((row.taxable or Decimal(0) for row in self.summary), Decimal(0))

    @property
    def tax_total(self) -> Decimal:
        if self._simplified:
            return sum((self._line_vat(line) for line in self.lines), Decimal(0))
        return sum((row.tax or Decimal(0) for row in self.summary), Decimal(0))

    @property
    def computed_total(self) -> Decimal:
        """ImportoTotaleDocumento as the summary gives it: taxable + VAT + document rounding."""
        if self._simplified:
            return sum((line.total or Decimal(0) for line in self.lines), Decimal(0))
        return self.taxable_total + self.tax_total + (self.rounding or Decimal(0))

    @property
    def withholding_total(self) -> Decimal:
        return sum((w.amount or Decimal(0) for w in self.withholdings), Decimal(0))

    @property
    def split_payment_tax(self) -> Decimal:
        return sum((row.tax or Decimal(0) for row in self.summary if row.vat_due == "S"), Decimal(0))

    @property
    def net_to_pay(self) -> Decimal:
        """What the customer pays the supplier: total - withholdings - VAT under split payment (computed)."""
        total = self.total if self.total is not None else self.computed_total
        return total - self.withholding_total - self.split_payment_tax


@dataclass
class Invoice:
    kind: str = "ordinary"                    # ordinary | simplified
    version: str = ""                         # versione attribute: FPA12 | FPR12 | FSM10
    transmission: dict = field(default_factory=dict)
    supplier: Party = field(default_factory=Party)
    customer: Party = field(default_factory=Party)
    issuer: str = ""                          # SoggettoEmittente: CC (customer) | TZ (third party)
    bodies: list[Body] = field(default_factory=list)
    source: str = ""                          # file name (inside a zip: zip name / member)
    size: int = 0
    signature: str = ""                       # how the .p7m envelope was opened ("" = plain XML)
    issues: list[Issue] = field(default_factory=list)


# ---------------------------------------------------------------- checks

def _money(value: Decimal | None) -> str:
    return "-" if value is None else f"{value.quantize(CENT, ROUND_HALF_UP):,.2f}"


def _rate(value: Decimal | None) -> str:
    return "?" if value is None else f"{value.normalize():f}%"


def _round(value: Decimal) -> Decimal:
    return value.quantize(CENT, ROUND_HALF_UP)
