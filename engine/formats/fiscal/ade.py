"""
Agenzia delle Entrate telematic files: readable view and totals / field checks.

  LIPE           XML "Comunicazione liquidazioni periodiche IVA" (namespace urn:www.agenziaentrate.gov.it:
                 specificheTecniche:sco:ivp, supply code IVP18): the VP2-VP14 fields of each module and the
                 arithmetic of VP6 and VP14 as in the instructions of the model (VP14 = VP6 col.1 - VP6 col.2 + VP7 - VP8
                 - VP9 - VP10 - VP11 + VP12 - VP13), identifiers checked
  receipts       XML of the daily receipts ("corrispettivi") sent by the telematic cash registers (DatiCorrispettivi,
                 namespace .../docs/xsd/corrispettivi/dati/v1.0): VAT summary per rate / nature, VAT against amount x
                 rate, returns and voids, totals of payments
  fixed-width    the record files of the AdE "forniture" (CU, 770 and the other declarations sent through Entratel /
                 Fisconline; F24 telematic files): record types, record length, the supply code, fiscal codes, the
                 non-positional "field code + value" elements, the trailer (record Z) counters against the records
  F24 rows       check_f24(): the sections of an F24 (tax code, reference year, instalment, debit, credit) given as
                 data (e.g. read from the PDF): section totals, balance, field formats

What is VERIFIED here and what is not (be honest with the user):
  - fixed-width layouts: the 1900-character record (1897 data + control character "A" + CR LF), the record type in
    position 1, the supply code in positions 16-20 and the supplier's fiscal code in 23-38 of record A, the fiscal
    code in positions 2-17 of the other records, and the non-positional elements (8-character field code + 16-
    character value) from position 90 to 1889 of records C-Y are the common layout of the AdE declaration
    specifications; a single model can differ, so a file whose structure does not match is reported, not forced.
    The meaning of each field code (e.g. DA001001) depends on the model and year: it is shown, not interpreted.
  - the layout of the F24 telematic records (the Entratel F24 supply) could not be verified field by field: only
    the record structure, fiscal codes and counters are shown for those files; F24 amounts are checked from rows.
  - receipts XML: the element names follow the "Tipi dati per i corrispettivi" specifications as far as known; the
    reader works by element name and reports what it finds, the payment totals check is a consistency hint.
Every result is a technical check of the file, not tax advice.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from xml.etree import ElementTree

from engine.formats.fiscal.ids import identifier_problem

CENT = Decimal("0.01")
LIPE_NAMESPACE_MARK = "specificheTecniche:sco:ivp"
RECEIPTS_ROOTS = ("DatiCorrispettivi", "Corrispettivi")
RECORD_LENGTH = 1900                     # with CR LF; 1898 without them
NP_START, NP_END, NP_SIZE = 90, 1889, 24  # non-positional part of records C-Y (1-based positions)
NP_CODE = re.compile(r"^[A-Z]{2}[0-9A-Z]{6}$")
LIPE_FIELDS = (                          # element -> line of the model
    ("TotaleOperazioniAttive", "VP2 total active operations"), ("TotaleOperazioniPassive", "VP3 total passive operations"),
    ("IvaEsigibile", "VP4 VAT due on sales"), ("IvaDetratta", "VP5 VAT deducted"), ("IvaDovuta", "VP6 col.1 VAT payable"),
    ("IvaCredito", "VP6 col.2 VAT credit"), ("DebitoPrecedente", "VP7 debt of the previous period"),
    ("CreditoPeriodoPrecedente", "VP8 credit of the previous period"), ("CreditoAnnoPrecedente", "VP9 credit of the previous year"),
    ("VersamentiAutoUE", "VP10 EU car payments"), ("CreditiImposta", "VP11 tax credits"),
    ("InteressiDovuti", "VP12 interest due (quarterly)"), ("Acconto", "VP13 advance payment"),
    ("ImportoDaVersare", "VP14 col.1 amount to pay"), ("ImportoACredito", "VP14 col.2 credit"),
)


@dataclass
class Report:
    title: str
    lines: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)       # what could not be verified

    def text(self) -> str:
        out = [self.title, *self.lines, "", f"Checks: {len(self.errors)} errors, {len(self.warnings)} warnings"]
        out += [f"  [error] {e}" for e in self.errors] + [f"  [warning] {w}" for w in self.warnings]
        out += [f"  [not verified] {n}" for n in self.notes]
        return "\n".join(out)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _find(element, name: str):
    return next((child for child in element.iter() if _local(child.tag) == name), None)


def _value(element, name: str) -> str:
    found = next((child for child in element if _local(child.tag) == name), None)
    return (found.text or "").strip() if found is not None else ""


AMOUNT_TEXT = re.compile(r"[+-]?\d{1,15}(\.\d{1,8})?")


def _amount(text: str) -> Decimal | None:
    """An amount of the AdE XML ("1234,56", "1.234,56" or "1234.56"); None when it is not a plain, bounded number
    (never NaN / Infinity / 1E30: they would break every comparison and rounding after it)."""
    if not text:
        return None
    plain = text.strip().replace(".", "").replace(",", ".") if "," in text else text.strip()
    return Decimal(plain) if AMOUNT_TEXT.fullmatch(plain) else None


def _row_amount(value) -> Decimal | None:
    """A debit / credit given as data (number or text, "," or "." decimal mark); 0 when empty."""
    if value in (None, ""):
        return Decimal(0)
    if isinstance(value, bool):
        return None
    return _amount(str(value))


def _money(value: Decimal | None) -> str:
    return "-" if value is None else f"{value.quantize(CENT, ROUND_HALF_UP):,.2f}"


# ---------------------------------------------------------------- detection

def xml_kind(root: ElementTree.Element) -> str:
    """'lipe', 'receipts' or '' for the root of an AdE XML file."""
    tag = root.tag
    if LIPE_NAMESPACE_MARK in tag or (_local(tag) == "Fornitura" and _find(root, "Comunicazione") is not None
                                      and _find(root, "DatiContabili") is not None):
        return "lipe"
    if _local(tag) in RECEIPTS_ROOTS or "corrispettivi" in tag.lower():
        return "receipts"
    return ""


def looks_like_records(data: bytes) -> bool:
    """A fixed-width AdE supply: lines of 1897-1898 characters, the first starting with 'A'."""
    if not data[:1] == b"A":
        return False
    first = data.split(b"\n", 1)[0].rstrip(b"\r")
    return len(first) in (RECORD_LENGTH - 2, RECORD_LENGTH - 3) or (len(first) >= 1000 and first[-1:] == b"A")


# ---------------------------------------------------------------- LIPE

def lipe_report(root: ElementTree.Element, name: str) -> Report:
    report = Report(f"LIPE - periodic VAT settlements (Comunicazione liquidazioni periodiche IVA) - {name}")
    header = _find(root, "Intestazione")
    supply = _value(header, "CodiceFornitura") if header is not None else ""
    report.lines.append(f"Supply code: {supply or '-'}" + ("" if supply in ("", "IVP18") else " (expected IVP18)"))
    if supply and supply != "IVP18":
        report.warnings.append(f"supply code {supply}: the current specifications use IVP18")
    for comunicazione in (c for c in root.iter() if _local(c.tag) == "Comunicazione"):
        front = _find(comunicazione, "Frontespizio")
        cf, vat = _value(front, "CodiceFiscale"), _value(front, "PartitaIVA")
        year = _value(front, "AnnoImposta")
        report.lines.append(f"Communication {comunicazione.get('identificativo', '')}: taxpayer CF {cf or '-'}, VAT "
                            f"{vat or '-'}, year {year or '-'}" + (f", declarant {_value(front, 'CFDichiarante')}"
                                                                  if _value(front, "CFDichiarante") else "")
                            + (f", intermediary {_value(front, 'CFIntermediario')}" if _value(front, "CFIntermediario") else ""))
        for code, kind in ((cf, "cf"), (vat, "piva"), (_value(front, "CFDichiarante"), "cf"),
                           (_value(front, "CFIntermediario"), "cf")):
            problem = identifier_problem(code, kind)
            if problem:
                report.errors.append(problem)
        if not re.fullmatch(r"\d{4}", year):
            report.errors.append(f"AnnoImposta {year!r} is not a year")
        modules = [m for m in comunicazione.iter() if _local(m.tag) == "Modulo"]
        if not modules:
            report.errors.append("no Modulo in DatiContabili")
        if len(modules) > 5:
            report.errors.append(f"{len(modules)} modules: at most 5 per communication")
        for module in modules:
            _lipe_module(module, report)
    report.notes.append("rules on carrying forward small debts (VP7, under 25.82 EUR), the 1% quarterly interest "
                        "(VP12) and the advance method are shown, not judged")
    return report


def _lipe_module(module, report: Report) -> None:
    month, quarter = _value(module, "Mese"), _value(module, "Trimestre")
    period = f"month {month}" if month else f"quarter {quarter}" if quarter else "period ?"
    report.lines.append(f"  Module {_value(module, 'NumeroModulo') or '?'} ({period}):")
    if month and not (month.isdigit() and 1 <= int(month) <= 12):
        report.errors.append(f"Mese {month!r} is not 1-12")
    if quarter and not (quarter.isdigit() and 1 <= int(quarter) <= 5):
        report.errors.append(f"Trimestre {quarter!r} is not 1-5")
    if not month and not quarter:
        report.errors.append("module without Mese or Trimestre")
    values: dict[str, Decimal] = {}
    for tag, label in LIPE_FIELDS:
        raw = _value(module, tag)
        if raw:
            amount = _amount(raw)
            if amount is None:
                report.errors.append(f"{label}: {raw!r} is not an amount")
                continue
            values[tag] = amount
            report.lines.append(f"    {label}: {_money(amount)}")
    get = lambda tag: values.get(tag, Decimal(0))                      # noqa: E731
    vp6 = get("IvaEsigibile") - get("IvaDetratta")
    if "IvaEsigibile" in values or "IvaDetratta" in values:
        declared = get("IvaDovuta") - get("IvaCredito")
        if abs(declared - vp6) > CENT:
            report.errors.append(f"{period}: VP6 is {_money(declared)} (payable - credit) but VP4 - VP5 = {_money(vp6)}")
        if get("IvaDovuta") and get("IvaCredito"):
            report.errors.append(f"{period}: VP6 has both columns filled (payable and credit)")
    vp14 = (get("IvaDovuta") - get("IvaCredito") + get("DebitoPrecedente") - get("CreditoPeriodoPrecedente")
            - get("CreditoAnnoPrecedente") - get("VersamentiAutoUE") - get("CreditiImposta") + get("InteressiDovuti")
            - get("Acconto"))
    declared14 = get("ImportoDaVersare") - get("ImportoACredito")
    if values and abs(declared14 - vp14) > CENT:
        report.errors.append(f"{period}: VP14 is {_money(declared14)} but VP6 + VP7 - VP8 - VP9 - VP10 - VP11 + VP12 - "
                             f"VP13 = {_money(vp14)}")
    if get("ImportoDaVersare") and get("ImportoACredito"):
        report.errors.append(f"{period}: VP14 has both columns filled (to pay and credit)")
    if values:
        report.lines.append(f"    computed VP14: {'to pay' if vp14 >= 0 else 'credit'} {_money(abs(vp14))}")


# ---------------------------------------------------------------- daily receipts

def receipts_report(root: ElementTree.Element, name: str) -> Report:
    report = Report(f"Daily receipts (corrispettivi) - {name}")
    version = root.get("versione", "")
    device = _find(root, "Dispositivo")
    report.lines.append(f"Version {version or '-'}; device {(_value(device, 'Tipo') + ' ' + _value(device, 'IdDispositivo')).strip() if device is not None else '-'}")
    for label, tag in (("Taxpayer VAT", "IdCodice"), ("Progressive", "Progressivo"), ("Survey time", "DataOraRilevazione")):
        element = _find(root, tag)
        if element is not None and (element.text or "").strip():
            report.lines.append(f"{label}: {element.text.strip()}")
    rows = [r for r in root.iter() if _local(r.tag) == "Riepilogo"]
    total_amount, total_tax, total_returns, total_voids = Decimal(0), Decimal(0), Decimal(0), Decimal(0)
    for row in rows:
        vat = next((c for c in row if _local(c.tag) == "IVA"), None)
        rate = _amount(_value(vat, "AliquotaIVA")) if vat is not None else None
        tax = _amount(_value(vat, "Imposta")) if vat is not None else None
        nature = _value(row, "Natura")
        amount = _amount(_value(row, "Ammontare"))
        returns = _amount(_value(row, "TotaleAmmontareResi")) or Decimal(0)
        voids = _amount(_value(row, "TotaleAmmontareAnnulli")) or Decimal(0)
        ventilation = _value(row, "VentilazioneIVA").upper() == "SI"
        label = f"{rate.normalize():f}%" if rate is not None else (nature or "?")
        report.lines.append(f"  {label}: amount {_money(amount)}, VAT {_money(tax)}, returns {_money(returns)}, voids "
                            f"{_money(voids)}" + (" (VAT ventilation)" if ventilation else ""))
        if amount is None:
            report.errors.append(f"{label}: Ammontare missing or not a number")
            continue
        total_amount += amount
        total_tax += tax or Decimal(0)
        total_returns += returns
        total_voids += voids
        if rate is not None and tax is not None and not ventilation:
            expected = (amount * rate / 100).quantize(CENT, ROUND_HALF_UP)
            if abs(expected - tax) > CENT:
                report.warnings.append(f"{label}: VAT {_money(tax)} but {_money(amount)} x {rate.normalize():f}% = "
                                       f"{_money(expected)}")
        if rate is None and not nature:
            report.errors.append("summary row without VAT rate or Natura")
    if not rows:
        report.errors.append("no Riepilogo (VAT summary) found")
    report.lines.append(f"Totals: amount {_money(total_amount)}, VAT {_money(total_tax)}, gross "
                        f"{_money(total_amount + total_tax)}, returns {_money(total_returns)}, voids {_money(total_voids)}")
    totals = _find(root, "Totali")
    if totals is not None:
        paid = {_local(c.tag): _amount((c.text or "").strip()) for c in totals}
        shown = ", ".join(f"{k} {v if k.startswith('Numero') else _money(v)}" for k, v in paid.items())
        report.lines.append(f"Payments: {shown}")
        collected = sum((v for k, v in paid.items() if k.startswith("Pagato") and v is not None), Decimal(0))
        if collected and abs(collected - (total_amount + total_tax)) > Decimal("1.00"):
            report.warnings.append(f"payments collected {_money(collected)} differ from amount + VAT "
                                   f"{_money(total_amount + total_tax)} (discounts, tickets or not-collected amounts "
                                   "can explain it)")
    report.notes.append("receipts layout: element names as known from the 'Tipi dati per i corrispettivi' "
                        "specifications; the payments check is a consistency hint")
    return report


# ---------------------------------------------------------------- fixed-width records

@dataclass
class Record:
    number: int
    kind: str
    text: str


def _records(data: bytes) -> list[Record]:
    text = data.decode("latin-1")
    lines = [line.rstrip("\r") for line in text.split("\n")]
    if lines and lines[-1] == "":
        lines.pop()
    if len(lines) == 1 and len(lines[0]) > RECORD_LENGTH and len(lines[0]) % (RECORD_LENGTH - 2) == 0:
        size = RECORD_LENGTH - 2                                     # records without line ends
        lines = [lines[0][i:i + size] for i in range(0, len(lines[0]), size)]
    return [Record(n, line[:1], line) for n, line in enumerate(lines, 1)]


def _non_positional(record: Record) -> list[tuple[str, str]]:
    """The 'field code + value' elements of a record C-Y (empty when the layout does not match)."""
    elements = []
    for start in range(NP_START - 1, min(NP_END, len(record.text)), NP_SIZE):
        chunk = record.text[start:start + NP_SIZE]
        code, value = chunk[:8], chunk[8:]
        if not code.strip():
            continue
        if not NP_CODE.match(code):
            return []
        elements.append((code, value.strip()))
    return elements


def supply_kind(code: str) -> str:
    code = code.strip().upper()
    if code.startswith("CUR"):
        return "Certificazione Unica (CU)"
    if code.startswith("77"):
        return "770 (withholding agents' declaration)"
    if code.startswith("F24"):
        return "F24 telematic payments"
    return "AdE declaration supply"


def records_report(data: bytes, name: str, max_listed: int = 40) -> Report:
    records = _records(data)
    report = Report(f"Agenzia delle Entrate fixed-width supply - {name}")
    if not records:
        report.errors.append("empty file")
        return report
    lengths = Counter(len(r.text) for r in records)
    length, _ = lengths.most_common(1)[0]
    kinds = Counter(r.kind for r in records)
    head = records[0]
    code = head.text[15:20] if head.kind == "A" else ""
    report.title += f" ({supply_kind(code)})"
    report.lines.append(f"Records: {len(records)}, length {length} characters"
                        + (" (the standard 1900 with the line end)" if length in (RECORD_LENGTH - 2, RECORD_LENGTH - 3) else ""))
    report.lines.append("Record types: " + ", ".join(f"{k} x{v}" for k, v in sorted(kinds.items())))
    if head.kind == "A":
        supplier = head.text[22:38].strip()
        report.lines.append(f"Header (record A): supply code {code.strip() or '-'}, supplier type {head.text[20:22].strip() or '-'}, "
                            f"supplier fiscal code {supplier or '-'}")
        problem = identifier_problem(supplier, "cf")
        if problem:
            report.warnings.append(f"record A: {problem} (positions 23-38)")
    else:
        report.errors.append("the first record is not of type A (header)")
    if records[-1].kind != "Z":
        report.errors.append("the last record is not of type Z (trailer)")
    odd = [r.number for r in records if len(r.text) != length]
    if odd:
        report.errors.append(f"{len(odd)} records of a different length (first: record {odd[0]})")
    if length in (RECORD_LENGTH - 2, RECORD_LENGTH - 3):
        no_control = [r.number for r in records if len(r.text) >= RECORD_LENGTH - 2 and r.text[RECORD_LENGTH - 3] != "A"]
        if no_control:
            report.errors.append(f"{len(no_control)} records without the control character 'A' in position 1898 "
                                 f"(first: record {no_control[0]})")
    # Fiscal codes of the records B-Y (positions 2-17)
    codes_seen: Counter = Counter()
    for record in records:
        if record.kind not in ("A", "Z"):
            code_text = record.text[1:17].strip()
            codes_seen[code_text] += 1
    bad = [c for c in codes_seen if identifier_problem(c, "cf")]
    report.lines.append(f"Fiscal codes in the records (positions 2-17): {len(codes_seen)} distinct"
                        + (f", e.g. {', '.join(list(codes_seen)[:5])}" if codes_seen else ""))
    for code_text in bad[:10]:
        report.warnings.append(f"positions 2-17 {code_text!r}: {identifier_problem(code_text, 'cf')}")
    # Non-positional elements of the detail records
    detail = [r for r in records if r.kind not in ("A", "B", "Z")]
    parsed = {r.number: _non_positional(r) for r in detail}
    readable = [n for n, elements in parsed.items() if elements]
    if detail:
        if readable:
            report.lines.append(f"Detail records with field-code elements (positions {NP_START}-{NP_END}): "
                                f"{len(readable)}/{len(detail)}")
            fields = Counter(code for elements in parsed.values() for code, _ in elements)
            report.lines.append("Most used field codes: " + ", ".join(f"{c} x{n}" for c, n in fields.most_common(12)))
            for number in readable[:3]:
                elements = parsed[number]
                report.lines.append(f"  record {number} ({records[number - 1].kind}): "
                                    + "; ".join(f"{c}={v}" for c, v in elements[:max_listed // 3]))
        else:
            report.notes.append(f"the detail records do not hold field-code elements at positions {NP_START}-{NP_END}: "
                                "this model uses another layout (e.g. the F24 supply), shown by structure only")
    # Trailer: record Z counters (9 digits each from position 16) against the records per type
    trailer = records[-1] if records[-1].kind == "Z" else None
    if trailer is not None:
        counters = []
        for start in range(15, min(len(trailer.text), 15 + 9 * 20), 9):
            chunk = trailer.text[start:start + 9]
            if not chunk.isdigit():
                break
            counters.append(int(chunk))
        report.lines.append(f"Trailer (record Z) counters: {counters or '-'}")
        expected = [kinds[k] for k in sorted(kinds) if k not in ("A", "Z")]
        non_zero = [c for c in counters if c]
        if counters and counters[0] != kinds.get("B", 0):
            report.errors.append(f"record Z declares {counters[0]} records B, the file has {kinds.get('B', 0)}")
        elif non_zero and sorted(non_zero) != sorted(e for e in expected if e):
            report.warnings.append(f"record Z counters {non_zero} do not match the records per type "
                                   f"{dict((k, kinds[k]) for k in sorted(kinds) if k not in ('A', 'Z'))}")
        report.notes.append("which record type each counter of record Z refers to depends on the model: matched by "
                            "the first counter (records B) and by the set of the others")
    report.notes.append("field meanings (e.g. what DA001001 holds) depend on the model and year and are not "
                        "interpreted; F24 telematic record fields could not be verified against the specifications")
    return report


# ---------------------------------------------------------------- F24 rows

F24_SECTIONS = {"erario": "Erario (State taxes)", "inps": "INPS", "regioni": "Regions", "imu": "IMU and local taxes",
                "inail": "INAIL", "altri": "other social security bodies", "accise": "excise duties"}


def check_f24(spec: dict) -> Report:
    """Totals and formats of the F24 sections given as rows (from a model, a PDF read by the model, a spreadsheet)."""
    if not isinstance(spec, dict):
        raise ValueError("f24 must be an object {taxpayer_cf, sections: [{section, rows: [...]}], balance}")
    report = Report("F24 payment form - totals and field formats")
    taxpayer = str(spec.get("taxpayer_cf") or "").strip().upper()
    report.lines.append(f"Taxpayer: {taxpayer or '-'}")
    problem = identifier_problem(taxpayer, "cf")
    if problem:
        report.errors.append(problem)
    grand_debit, grand_credit = Decimal(0), Decimal(0)
    sections = spec.get("sections") or []
    if not isinstance(sections, list) or not sections:
        raise ValueError("f24.sections must be a non-empty list of {section, rows}")
    for number, section in enumerate(sections, 1):
        if not isinstance(section, dict):
            report.errors.append(f"section {number}: not an object {{section, rows, balance}}")
            continue
        name = str(section.get("section") or "erario").lower()
        label = F24_SECTIONS.get(name, name)
        debit_sum, credit_sum = Decimal(0), Decimal(0)
        report.lines.append(f"Section {label}:")
        rows = section.get("rows") or []
        for index, row in enumerate(rows if isinstance(rows, list) else [], 1):
            at = f"{label} row {index}"
            if not isinstance(row, dict):
                report.errors.append(f"{at}: not an object {{code, year, installment, debit, credit}}")
                continue
            code = str(row.get("code") or "").strip().upper()
            year = str(row.get("year") or "").strip()
            installment = str(row.get("installment") or "").strip()
            debit, credit = _row_amount(row.get("debit")), _row_amount(row.get("credit"))
            if debit is None or credit is None:
                report.errors.append(f"{at}: debit / credit not a number")
                continue
            if name in ("erario", "imu", "regioni") and not re.fullmatch(r"[0-9A-Z]{4}", code):
                report.errors.append(f"{at}: tax code {code!r} should be 4 letters / digits")
            if year and not re.fullmatch(r"\d{4}", year):
                report.errors.append(f"{at}: reference year {year!r} should be 4 digits")
            if installment and not re.fullmatch(r"\d{4}", installment):
                report.errors.append(f"{at}: instalment / month {installment!r} should be 4 digits (NNRR or 00MM)")
            elif installment and installment[:2] != "00" and int(installment[:2]) > int(installment[2:] or 0):
                report.errors.append(f"{at}: instalment {installment[:2]} of {installment[2:]}")
            if debit < 0 or credit < 0:
                report.errors.append(f"{at}: negative amount")
            if debit and credit:
                report.warnings.append(f"{at}: debit and credit on the same row")
            for value in (debit, credit):
                if value != value.quantize(CENT):
                    report.errors.append(f"{at}: amount {value} has more than 2 decimals")
            debit_sum += debit
            credit_sum += credit
            report.lines.append(f"  {code or '-'} {year} {installment}: debit {_money(debit)}, credit {_money(credit)}")
        balance = debit_sum - credit_sum
        report.lines.append(f"  totals: debit {_money(debit_sum)}, credit {_money(credit_sum)}, balance {_money(balance)}")
        declared = section.get("balance")
        if declared not in (None, ""):
            value = _row_amount(declared)
            if value is None:
                report.errors.append(f"{label}: declared balance {declared!r} is not a number")
            elif abs(value - balance) > CENT:
                report.errors.append(f"{label}: declared balance {declared} but debit - credit = {_money(balance)}")
        grand_debit += debit_sum
        grand_credit += credit_sum
    final = grand_debit - grand_credit
    report.lines.append(f"Final balance: {_money(final)}")
    if final < 0:
        report.errors.append(f"final balance {_money(final)} is negative: an F24 cannot have a negative balance")
    declared = spec.get("balance")
    if declared not in (None, ""):
        value = _row_amount(declared)
        if value is None:
            report.errors.append(f"declared final balance {declared!r} is not a number")
        elif abs(value - final) > CENT:
            report.errors.append(f"declared final balance {declared} but the sections give {_money(final)}")
    if grand_credit and final == 0:
        report.lines.append("Zero balance with credits offset: such an F24 can be sent only through the Agenzia "
                            "delle Entrate services (F24 web / Entratel / Fisconline), not through home banking")
    report.notes.append("tax codes are checked by format only, not against the official code tables")
    return report


def describe_file(data: bytes, name: str, root: ElementTree.Element | None = None) -> str:
    """Readable view + checks of an AdE file (LIPE, receipts XML, fixed-width supply)."""
    if root is not None:
        kind = xml_kind(root)
        if kind == "lipe":
            return lipe_report(root, name).text()
        if kind == "receipts":
            return receipts_report(root, name).text()
        raise ValueError(f"{name}: not an Agenzia delle Entrate file known here")
    return records_report(data, name).text()


def is_records_file(path: Path) -> bool:
    try:
        with Path(path).open("rb") as handle:
            head = handle.read(4096)
    except OSError:
        return False
    return looks_like_records(head)
