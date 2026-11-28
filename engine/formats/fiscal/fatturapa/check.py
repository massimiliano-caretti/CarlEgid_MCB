"""The checks the SdI rejects most often, and the totals."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from engine.formats.fiscal import codes
from engine.formats.fiscal.ids import identifier_problem

from engine.formats.fiscal.fatturapa.model import (
    CENT,
    Issue,
    MAX_SDI_FILE_BYTES,
    ONE_EURO,
    SDI_FILE_NAME,
    SIMPLIFIED_LIMIT,
    _money,
    _rate,
    _round,
)
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.formats.fiscal.fatturapa.model import Body, Invoice, Line, Party


def _iban_ok(iban: str) -> bool:
    iban = re.sub(r"\s+", "", iban).upper()
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{10,30}", iban) or (iban.startswith("IT") and len(iban) != 27):
        return False
    digits = "".join(str(int(c, 36)) for c in iban[4:] + iban[:4])
    return int(digits) % 97 == 1


def _valid_date(text: str) -> bool:
    try:
        date.fromisoformat(text)
        return True
    except ValueError:
        return False


def _check_party(party: Party, role: str, issues: list[Issue], need_vat: bool) -> None:
    if not party.name:
        issues.append(Issue("error", f"{role}: Denominazione or Nome + Cognome missing"))
    if need_vat and not party.vat_code:
        issues.append(Issue("error", f"{role}: IdFiscaleIVA (VAT number) missing"))
    if not need_vat and not party.vat_code and not party.tax_code:
        issues.append(Issue("error", f"{role}: IdFiscaleIVA or CodiceFiscale required (at least one)", "00417"))
    if party.vat_code and not re.fullmatch(r"[A-Z]{2}", party.vat_country or ""):
        issues.append(Issue("error", f"{role}: IdPaese {party.vat_country!r} is not a 2-letter country code"))
    if party.vat_country == "IT" and party.vat_code:
        problem = identifier_problem(party.vat_code, "piva")
        if problem:
            issues.append(Issue("error", f"{role}: {problem}"))
    if party.tax_code:
        problem = identifier_problem(party.tax_code, "cf")
        if problem:
            issues.append(Issue("warning", f"{role}: {problem}"))
    if party.regime and party.regime not in codes.FISCAL_REGIMES:
        issues.append(Issue("warning", f"{role}: RegimeFiscale {party.regime} not in the code list"))
    address = party.address
    missing = [label for key, label in (("street", "Indirizzo"), ("cap", "CAP"), ("city", "Comune"), ("country", "Nazione"))
               if not address.get(key)]
    if missing:
        issues.append(Issue("error", f"{role}: Sede incomplete ({', '.join(missing)} missing)"))
    if address.get("country") == "IT" and address.get("cap") and not re.fullmatch(r"\d{5}", address["cap"]):
        issues.append(Issue("error", f"{role}: CAP {address['cap']!r} is not 5 digits"))


def _check_header(invoice: Invoice, issues: list[Issue]) -> None:
    t = invoice.transmission
    allowed = ("FSM10",) if invoice.kind == "simplified" else ("FPA12", "FPR12")
    if invoice.version not in allowed:
        issues.append(Issue("error", f"versione {invoice.version!r} is not one of {', '.join(allowed)}"))
    if t.get("format") and t["format"] != invoice.version:
        issues.append(Issue("error", f"FormatoTrasmissione {t['format']} differs from versione {invoice.version}", "00428"))
    code = t.get("recipient_code", "")
    expected = 6 if invoice.version == "FPA12" else 7
    if not code:
        issues.append(Issue("error", "CodiceDestinatario missing"))
    elif len(code) != expected:
        issues.append(Issue("error", f"CodiceDestinatario {code!r} has {len(code)} characters, {invoice.version} needs "
                                     f"{expected}", "00427"))
    elif code == "0000000" and not t.get("pec"):
        issues.append(Issue("info", "CodiceDestinatario 0000000 without PEC: the SdI delivers to the customer's "
                                    "registered address or reserved area"))
    if not t.get("id") or not t.get("country"):
        issues.append(Issue("error", "IdTrasmittente incomplete"))
    if not re.fullmatch(r"[A-Za-z0-9]{1,10}", t.get("progressive", "")):
        issues.append(Issue("error", "ProgressivoInvio missing or not 1-10 letters / digits"))
    _check_party(invoice.supplier, "supplier", issues, need_vat=True)
    _check_party(invoice.customer, "customer", issues, need_vat=False)
    if invoice.supplier.vat and invoice.supplier.vat == invoice.customer.vat:
        types = {body.doc_type for body in invoice.bodies}
        if not types <= {"TD16", "TD17", "TD18", "TD19", "TD20", "TD21", "TD26", "TD27", "TD28"}:
            issues.append(Issue("warning", "supplier and customer have the same VAT number: the SdI accepts it only "
                                           "for some document types (self-invoices)", "00471"))
    if invoice.size > MAX_SDI_FILE_BYTES:
        issues.append(Issue("warning", f"file of {invoice.size / 1048576:.1f} MB: the SdI accepts single files up to 5 MB"))
    if invoice.source:
        leaf = invoice.source.rsplit("/", 1)[-1]
        if leaf.lower().endswith((".xml", ".p7m")) and not SDI_FILE_NAME.match(leaf):
            issues.append(Issue("info", f"file name {leaf} does not follow the SdI pattern IT<id>_<progressive>.xml"))
    if not invoice.bodies:
        issues.append(Issue("error", "no FatturaElettronicaBody"))


def _line_expected(line: Line) -> Decimal | None:
    """PrezzoTotale as the spec computes it: unit price with discounts / surcharges applied in order, x quantity."""
    if line.unit_price is None:
        return None
    price = line.unit_price
    for kind, percent, amount in line.discounts:
        sign = Decimal(-1) if kind == "SC" else Decimal(1)
        if amount is not None:
            price += sign * amount
        elif percent is not None:
            price += sign * price * percent / 100
    return price * (line.quantity if line.quantity is not None else Decimal(1))


def _check_rate_nature(rate: Decimal | None, nature: str, where: str, issues: list[Issue], summary: bool = False) -> None:
    if rate is None:
        issues.append(Issue("error", "AliquotaIVA missing", where=where))
        return
    if Decimal(0) < rate < Decimal(1):
        issues.append(Issue("error", f"AliquotaIVA {rate} looks like a fraction: write it as a percentage (e.g. 22.00)",
                            "00424", where))
    if rate == 0 and not nature:
        issues.append(Issue("error", "AliquotaIVA 0 needs a Natura", "00429" if summary else "00400", where))
    if rate != 0 and nature:
        issues.append(Issue("error", f"Natura {nature} with a non-zero AliquotaIVA", "00430" if summary else "00401", where))
    if nature in codes.GENERIC_NATURES:
        issues.append(Issue("error", f"Natura {nature} is no longer accepted: use the detailed code (e.g. {nature}.1)",
                            "00445", where))
    elif nature and nature not in codes.NATURES:
        issues.append(Issue("warning", f"Natura {nature} not in the code list", where=where))


def _check_ordinary_body(body: Body, where: str, issues: list[Issue]) -> None:
    for index, line in enumerate(body.lines, 1):
        at = f"{where} line {line.number or index}"
        if line.number and line.number != str(index):
            issues.append(Issue("warning", f"NumeroLinea {line.number} out of sequence (expected {index})", where=at))
        if not line.description:
            issues.append(Issue("error", "Descrizione missing", where=at))
        if line.unit_price is None or line.total is None:
            issues.append(Issue("error", "PrezzoUnitario / PrezzoTotale missing", where=at))
        _check_rate_nature(line.rate, line.nature, at, issues)
        expected = _line_expected(line)
        if expected is not None and line.total is not None and abs(expected - line.total) > CENT:
            issues.append(Issue("error", f"PrezzoTotale {_money(line.total)} but PrezzoUnitario x Quantita (with "
                                         f"discounts) = {_money(expected)}", "00423", at))
        if line.withholding and not body.withholdings:
            issues.append(Issue("error", "Ritenuta SI on the line but no DatiRitenuta in the document", "00411", at))
    for fund in body.funds:
        at = f"{where} pension fund {fund.kind}"
        if fund.kind and fund.kind not in codes.PENSION_FUNDS:
            issues.append(Issue("warning", f"TipoCassa {fund.kind} not in the code list", where=at))
        if fund.vat_rate is not None:
            if fund.vat_rate == 0 and not fund.nature:
                issues.append(Issue("error", "AliquotaIVA 0 needs a Natura", "00413", at))
            if fund.vat_rate != 0 and fund.nature:
                issues.append(Issue("error", "Natura with a non-zero AliquotaIVA", "00414", at))
        if fund.withholding and not body.withholdings:
            issues.append(Issue("error", "Ritenuta SI on the pension fund but no DatiRitenuta", "00415", at))
        if None not in (fund.rate, fund.base, fund.amount) and abs(_round(fund.base * fund.rate / 100) - fund.amount) > CENT:
            issues.append(Issue("warning", f"ImportoContributoCassa {_money(fund.amount)} but {_rate(fund.rate)} of "
                                           f"{_money(fund.base)} = {_money(_round(fund.base * fund.rate / 100))}", where=at))
    # VAT summary: one DatiRiepilogo per rate / nature used; taxable and tax per rate (SdI tolerance 1 EUR)
    used = {(line.rate, line.nature) for line in body.lines if line.rate is not None}
    used |= {(fund.vat_rate, fund.nature) for fund in body.funds if fund.vat_rate is not None}
    summarised = {(row.rate, row.nature) for row in body.summary}
    for rate, nature in sorted(used - summarised, key=lambda item: (item[0], item[1])):
        issues.append(Issue("error", f"no DatiRiepilogo for AliquotaIVA {_rate(rate)}{' ' + nature if nature else ''}",
                            "00419", where))
    for row in body.summary:
        at = f"{where} summary {_rate(row.rate)}{' ' + row.nature if row.nature else ''}"
        _check_rate_nature(row.rate, row.nature, at, issues, summary=True)
        if row.taxable is None or row.tax is None:
            issues.append(Issue("error", "ImponibileImporto / Imposta missing", where=at))
            continue
        if row.rate is not None and abs(_round(row.taxable * row.rate / 100) - row.tax) > ONE_EURO:
            issues.append(Issue("error", f"Imposta {_money(row.tax)} but {_rate(row.rate)} of {_money(row.taxable)} = "
                                         f"{_money(_round(row.taxable * row.rate / 100))}", "00421", at))
        elif row.rate is not None and abs(_round(row.taxable * row.rate / 100) - row.tax) > CENT:
            issues.append(Issue("warning", f"Imposta {_money(row.tax)} differs by more than one cent from "
                                           f"{_money(_round(row.taxable * row.rate / 100))} (within the SdI tolerance)", where=at))
        if row.vat_due and row.vat_due not in codes.VAT_DUE:
            issues.append(Issue("error", f"EsigibilitaIVA {row.vat_due!r} is not I, D or S", where=at))
    for rate in sorted({row.rate for row in body.summary if row.rate is not None}):
        declared = sum((row.taxable or Decimal(0) for row in body.summary if row.rate == rate), Decimal(0))
        computed = (sum((line.total or Decimal(0) for line in body.lines if line.rate == rate), Decimal(0))
                    + sum((fund.amount or Decimal(0) for fund in body.funds if fund.vat_rate == rate), Decimal(0))
                    + sum((row.rounding or Decimal(0) for row in body.summary if row.rate == rate), Decimal(0)))
        if abs(declared - computed) > ONE_EURO:
            issues.append(Issue("error", f"ImponibileImporto at {_rate(rate)} is {_money(declared)} but lines + pension "
                                         f"fund + rounding give {_money(computed)}", "00422", where))
        elif abs(declared - computed) > CENT:
            issues.append(Issue("warning", f"ImponibileImporto at {_rate(rate)} differs from the lines by "
                                           f"{_money(declared - computed)} (within the SdI tolerance)", where=where))
    # Withholding: base = lines with Ritenuta SI + pension fund with Ritenuta SI (the base can legally be a share
    # of it, e.g. agents: a mismatch is a warning)
    flagged = any(line.withholding for line in body.lines) or any(fund.withholding for fund in body.funds)
    if body.withholdings and not flagged:
        issues.append(Issue("warning", "DatiRitenuta present but no line or pension fund has Ritenuta SI", where=where))
    for item in body.withholdings:
        if item.kind not in codes.WITHHOLDING_TYPES:
            issues.append(Issue("error", f"TipoRitenuta {item.kind!r} not in the code list", where=where))
        if item.amount is None or item.rate is None or not item.reason:
            issues.append(Issue("error", "DatiRitenuta incomplete (ImportoRitenuta, AliquotaRitenuta, CausalePagamento)",
                                where=where))
    tax_withholdings = [w for w in body.withholdings if w.kind in ("RT01", "RT02")]
    if len(tax_withholdings) == 1 and flagged and tax_withholdings[0].rate is not None and tax_withholdings[0].amount is not None:
        base = (sum((line.total or Decimal(0) for line in body.lines if line.withholding), Decimal(0))
                + sum((fund.amount or Decimal(0) for fund in body.funds if fund.withholding), Decimal(0)))
        expected = _round(base * tax_withholdings[0].rate / 100)
        if abs(expected - tax_withholdings[0].amount) > CENT:
            issues.append(Issue("warning", f"ImportoRitenuta {_money(tax_withholdings[0].amount)} but "
                                           f"{_rate(tax_withholdings[0].rate)} of the base {_money(base)} = {_money(expected)} "
                                           "(fine if the law applies the rate to a share of the base, e.g. agents)",
                                where=where))


def _check_body(invoice: Invoice, body: Body, issues: list[Issue]) -> None:
    where = f"document {body.number or '?'}"
    simplified = invoice.kind == "simplified"
    if body.doc_type not in codes.DOCUMENT_TYPES:
        issues.append(Issue("error", f"TipoDocumento {body.doc_type!r} not in the code list", where=where))
    elif simplified != (body.doc_type in codes.SIMPLIFIED_TYPES):
        issues.append(Issue("error", f"TipoDocumento {body.doc_type} does not belong to the "
                                     f"{'simplified' if simplified else 'ordinary'} format", where=where))
    if not re.fullmatch(r"[A-Z]{3}", body.currency):
        issues.append(Issue("error", f"Divisa {body.currency!r} is not an ISO 4217 code", where=where))
    if not _valid_date(body.date):
        issues.append(Issue("error", f"Data {body.date!r} is not a date YYYY-MM-DD", where=where))
    elif date.fromisoformat(body.date) > date.today():
        issues.append(Issue("warning", f"Data {body.date} is in the future", where=where))
    if not body.number:
        issues.append(Issue("error", "Numero missing", where=where))
    elif not re.search(r"\d", body.number):
        issues.append(Issue("error", "Numero must contain at least one digit", "00425", where))
    for bad in body.bad_numbers:
        issues.append(Issue("error", f"not a number: {bad}", where=where))
    if not body.lines:
        issues.append(Issue("error", "no lines (DettaglioLinee / DatiBeniServizi)", where=where))
    if simplified:
        for line in body.lines:
            at = f"{where} line {line.number}"
            if line.total is None or not line.description:
                issues.append(Issue("error", "Descrizione / Importo missing", where=at))
            if line.vat_amount is None and line.rate is None:
                issues.append(Issue("error", "DatiIVA needs Imposta or Aliquota", where=at))
            if (line.vat_amount == 0 or line.rate == 0) and not line.nature:
                issues.append(Issue("error", "VAT zero needs a Natura", where=at))
        total = sum((line.total or Decimal(0) for line in body.lines), Decimal(0))
        if body.doc_type == "TD07" and total > SIMPLIFIED_LIMIT:
            issues.append(Issue("error", f"total {_money(total)} exceeds the 400.00 EUR limit of the simplified invoice",
                                where=where))
    else:
        _check_ordinary_body(body, where, issues)
        if body.total is not None:
            difference = body.total - body.computed_total
            if abs(difference) > CENT:
                stamp = body.stamp_amount if body.stamp_amount is not None else Decimal(codes.STAMP_AMOUNT)
                if body.has_stamp and abs(difference - stamp) <= CENT:
                    issues.append(Issue("info", f"ImportoTotaleDocumento includes the stamp duty {_money(stamp)} "
                                                "without a line for it (common practice)", where=where))
                else:
                    issues.append(Issue("warning", f"ImportoTotaleDocumento {_money(body.total)} but taxable + VAT + "
                                                   f"rounding = {_money(body.computed_total)}", where=where))
        else:
            issues.append(Issue("info", f"ImportoTotaleDocumento not given (optional); computed {_money(body.computed_total)}",
                                where=where))
    # Stamp duty (bollo): virtual stamp flag, amount, and the 77.47 EUR hint
    if body.has_stamp and body.stamp_virtual.upper() != "SI":
        issues.append(Issue("error", f"BolloVirtuale must be SI (found {body.stamp_virtual!r})", where=where))
    if body.stamp_amount is not None and body.stamp_amount != Decimal(codes.STAMP_AMOUNT):
        issues.append(Issue("warning", f"ImportoBollo {_money(body.stamp_amount)}: the stamp duty on invoices is 2.00 EUR",
                            where=where))
    exempt = sum((row.taxable or Decimal(0) for row in body.summary if row.nature in codes.STAMP_NATURES), Decimal(0))
    if not body.has_stamp and exempt > Decimal(codes.STAMP_THRESHOLD):
        issues.append(Issue("warning", f"{_money(exempt)} of amounts without VAT (natures "
                                       f"{', '.join(sorted({r.nature for r in body.summary if r.nature in codes.STAMP_NATURES}))}) "
                                       "and no DatiBollo: the 2.00 EUR stamp duty is usually due above 77.47 EUR",
                            where=where))
    # Payment: methods, IBAN, total paid against what the customer owes
    if body.payment_conditions and body.payment_conditions not in codes.PAYMENT_CONDITIONS:
        issues.append(Issue("error", f"CondizioniPagamento {body.payment_conditions!r} not in the code list", where=where))
    for payment in body.payments:
        if payment.method not in codes.PAYMENT_METHODS:
            issues.append(Issue("error", f"ModalitaPagamento {payment.method!r} not in the code list", where=where))
        if payment.iban and not _iban_ok(payment.iban):
            issues.append(Issue("error", f"IBAN {payment.iban} has a wrong length or check digits", where=where))
        if payment.due and not _valid_date(payment.due):
            issues.append(Issue("error", f"DataScadenzaPagamento {payment.due!r} is not a date", where=where))
    paid = [p.amount for p in body.payments if p.amount is not None]
    if paid and not simplified:
        expected = body.net_to_pay
        if abs(sum(paid, Decimal(0)) - expected) > CENT:
            issues.append(Issue("warning", f"payments add up to {_money(sum(paid, Decimal(0)))}, the net to pay is "
                                           f"{_money(expected)} (total - withholdings - split-payment VAT); fine for "
                                           "advances or partial instalments", where=where))
    for attachment in body.attachments:
        if not attachment["name"]:
            issues.append(Issue("error", "attachment without NomeAttachment", where=where))


def check_invoice(invoice: Invoice) -> list[Issue]:
    issues: list[Issue] = []
    _check_header(invoice, issues)
    for body in invoice.bodies:
        _check_body(invoice, body, issues)
    return issues


# ---------------------------------------------------------------- readable view

def counts(issues: list[Issue]) -> tuple[int, int]:
    return sum(i.level == "error" for i in issues), sum(i.level == "warning" for i in issues)
