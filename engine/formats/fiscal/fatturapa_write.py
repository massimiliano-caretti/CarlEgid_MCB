"""
A FatturaPA invoice (FPR12 / FPA12, schema 1.2.x; element order of the XSD of the technical specifications v1.9)
written from a JSON description, then read back and checked by engine/formats/fiscal/fatturapa.check_invoice: a description
that would give an error is refused with the list of problems, nothing is written.

The description (amounts as numbers or strings; everything not given is computed):
{
  "format": "FPR12" | "FPA12",                     default FPR12
  "progressive": "00001",                          ProgressivoInvio (also the file name suffix)
  "transmitter": {"country": "IT", "id": "..."},   default: the supplier's VAT number
  "recipient_code": "0000000", "pec": "...",       CodiceDestinatario (FPA12: the 6-character office code)
  "supplier": {"vat": "IT01234567890", "tax_code": "...", "name": "..." | "first_name", "last_name",
               "regime": "RF01", "address": {"street", "number", "cap", "city", "province", "country"},
               "rea": {"office": "MI", "number": "123456", "status": "LN"}},
  "customer": {same keys; vat or tax_code},
  "document": {"type": "TD01", "currency": "EUR", "date": "2026-10-09", "number": "12/2026", "reasons": ["..."],
               "rounding": 0},
  "lines": [{"description", "quantity", "unit", "unit_price", "vat_rate", "nature", "withholding": true,
             "discount_percent" | "discount_amount", "code", "reference" (RiferimentoNormativo of its nature)}],
  "withholding": {"type": "RT01", "rate": 20, "reason": "A"},
  "pension_fund": {"type": "TC22", "rate": 4, "vat_rate": 22, "nature": "", "withholding": false},
  "stamp_duty": true | {"charge_to_customer": true},  2.00 EUR virtual stamp (charged: a line N1 is added)
  "vat_due": "I" | "D" | "S",
  "payment": {"conditions": "TP02", "method": "MP05", "due_date": "...", "iban": "...", "beneficiary": "..."}
}
"""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from xml.etree import ElementTree

from engine.formats.fiscal import codes
from engine.formats.fiscal.fatturapa import CENT, Invoice, parse_invoice

NAMESPACE = "http://ivaservizi.agenziaentrate.gov.it/docs/xsd/fatture/v1.2"
XSI = "http://www.w3.org/2001/XMLSchema-instance"
DSIG = "http://www.w3.org/2000/09/xmldsig#"
SCHEMA_LOCATION = f"{NAMESPACE} http://www.fatturapa.gov.it/export/fatturazione/sdi/fatturapa/v1.2/Schema_del_file_xml_FatturaPA_versione_1.2.xsd"
STAMP_REFERENCE = "Imposta di bollo assolta in modo virtuale - escluso art. 15 DPR 633/72"
MAX_AMOUNT = Decimal(10) ** 13


class InvoiceSpecError(ValueError):
    """The JSON description cannot make a valid invoice (the message lists why)."""


def _dec(value, what: str) -> Decimal:
    try:
        number = Decimal(str(value).replace(",", ".")) if not isinstance(value, Decimal) else value
    except InvalidOperation as exc:
        raise InvoiceSpecError(f"{what}: {value!r} is not a number") from exc
    if not number.is_finite():
        raise InvoiceSpecError(f"{what}: {value!r} is not a number")
    if abs(number) >= MAX_AMOUNT:                    # the schema's amounts have at most 13 integer digits
        raise InvoiceSpecError(f"{what}: {value!r} is too large for a FatturaPA amount")
    return number


def _round(value: Decimal) -> Decimal:
    return value.quantize(CENT, ROUND_HALF_UP)


def _fmt(value: Decimal, places: int = 2) -> str:
    """Decimal with at least 2 and at most 8 decimals, '.' separator (format of the amounts of the schema)."""
    value = value.quantize(Decimal(1).scaleb(-8), ROUND_HALF_UP).normalize()
    exponent = -value.as_tuple().exponent if value.as_tuple().exponent < 0 else 0
    return f"{value:.{max(places, min(exponent, 8))}f}"


def _sub(parent: ElementTree.Element, tag: str, text=None) -> ElementTree.Element:
    element = ElementTree.SubElement(parent, tag)
    if text is not None:
        element.text = str(text)
    return element


def _split_vat(value: str, what: str) -> tuple[str, str]:
    value = re.sub(r"\s+", "", str(value or "")).upper()
    match = re.fullmatch(r"([A-Z]{2})([A-Z0-9]{1,28})", value)
    if match:
        return match.group(1), match.group(2)
    if re.fullmatch(r"\d{11}", value):
        return "IT", value
    raise InvoiceSpecError(f"{what}: VAT number {value!r} should look like IT01234567890")


def _anagrafica(parent, party: dict, what: str) -> None:
    registry = _sub(parent, "Anagrafica")
    if party.get("name"):
        _sub(registry, "Denominazione", str(party["name"])[:80])
    elif party.get("first_name") and party.get("last_name"):
        _sub(registry, "Nome", str(party["first_name"])[:60])
        _sub(registry, "Cognome", str(party["last_name"])[:60])
    else:
        raise InvoiceSpecError(f"{what}: name (company) or first_name + last_name required")


def _sede(parent, address: dict, what: str) -> None:
    if not isinstance(address, dict):
        raise InvoiceSpecError(f"{what}: address must be an object {{street, number, cap, city, province, country}}")
    sede = _sub(parent, "Sede")
    _sub(sede, "Indirizzo", str(address.get("street") or "")[:60])
    if address.get("number"):
        _sub(sede, "NumeroCivico", str(address["number"])[:8])
    _sub(sede, "CAP", str(address.get("cap") or ""))
    _sub(sede, "Comune", str(address.get("city") or "")[:60])
    if address.get("province"):
        _sub(sede, "Provincia", str(address["province"]).upper()[:2])
    _sub(sede, "Nazione", str(address.get("country") or "IT").upper())


def _party(parent, tag: str, party: dict, supplier: bool) -> None:
    what = "supplier" if supplier else "customer"
    if not isinstance(party, dict):
        raise InvoiceSpecError(f"{what} must be an object")
    element = _sub(parent, tag)
    data = _sub(element, "DatiAnagrafici")
    if party.get("vat"):
        country, code = _split_vat(party["vat"], what)
        vat = _sub(data, "IdFiscaleIVA")
        _sub(vat, "IdPaese", country)
        _sub(vat, "IdCodice", code)
    elif supplier:
        raise InvoiceSpecError("supplier: vat (VAT number) required")
    if party.get("tax_code"):
        _sub(data, "CodiceFiscale", str(party["tax_code"]).upper())
    _anagrafica(data, party, what)
    if supplier:
        regime = str(party.get("regime") or "RF01")
        if regime not in codes.FISCAL_REGIMES:
            raise InvoiceSpecError(f"supplier: regime {regime} not in the code list")
        _sub(data, "RegimeFiscale", regime)
    _sede(element, party.get("address") or {}, what)
    rea = party.get("rea") if supplier else None
    if isinstance(rea, dict) and rea.get("office") and rea.get("number"):
        block = _sub(element, "IscrizioneREA")
        _sub(block, "Ufficio", str(rea["office"]).upper()[:2])
        _sub(block, "NumeroREA", str(rea["number"])[:20])
        _sub(block, "StatoLiquidazione", str(rea.get("status") or "LN"))


def _lines(spec: dict, stamp_charged: bool) -> list[dict]:
    lines = spec.get("lines")
    if not isinstance(lines, list) or not lines:
        raise InvoiceSpecError("lines must be a non-empty list of {description, quantity, unit_price, vat_rate}")
    computed = []
    for index, raw in enumerate(lines, 1):
        if not isinstance(raw, dict) or not raw.get("description"):
            raise InvoiceSpecError(f"line {index}: description required")
        where = f"line {index}"
        quantity = _dec(raw["quantity"], f"{where} quantity") if raw.get("quantity") not in (None, "") else None
        price = _dec(raw.get("unit_price", raw.get("price", 0)), f"{where} unit_price")
        discount = None
        unit = price
        if raw.get("discount_percent") not in (None, "", 0):
            discount = ("percent", _dec(raw["discount_percent"], f"{where} discount_percent"))
            unit = price - price * discount[1] / 100
        elif raw.get("discount_amount") not in (None, "", 0):
            discount = ("amount", _dec(raw["discount_amount"], f"{where} discount_amount"))
            unit = price - discount[1]
        total = _round(unit * (quantity if quantity is not None else Decimal(1)))
        rate = _dec(raw.get("vat_rate", 22), f"{where} vat_rate")
        nature = str(raw.get("nature") or "")
        if rate == 0 and not nature:
            raise InvoiceSpecError(f"{where}: vat_rate 0 needs a nature (N1, N2.1 ... N7)")
        computed.append({"description": str(raw["description"]), "quantity": quantity, "unit": str(raw.get("unit") or ""),
                         "price": price, "discount": discount, "total": total, "rate": rate,
                         "nature": "" if rate else nature, "withholding": bool(raw.get("withholding")),
                         "code": str(raw.get("code") or ""), "reference": str(raw.get("reference") or ""),
                         "period": (raw.get("period_start"), raw.get("period_end"))})
    if stamp_charged:
        computed.append({"description": "Imposta di bollo", "quantity": None, "unit": "", "price": Decimal(codes.STAMP_AMOUNT),
                         "discount": None, "total": Decimal(codes.STAMP_AMOUNT), "rate": Decimal(0), "nature": "N1",
                         "withholding": False, "code": "", "reference": STAMP_REFERENCE, "period": (None, None)})
    return computed


def build_invoice_xml(spec: dict) -> bytes:
    """The XML bytes of the invoice described by spec (InvoiceSpecError when something essential is missing)."""
    if not isinstance(spec, dict):
        raise InvoiceSpecError("the invoice description must be a JSON object")
    version = str(spec.get("format") or "FPR12").upper()
    if version not in ("FPR12", "FPA12"):
        raise InvoiceSpecError("format must be FPR12 (private parties) or FPA12 (public administration)")
    supplier, customer = spec.get("supplier") or {}, spec.get("customer") or {}
    document = spec.get("document") or {}
    doc_type = str(document.get("type") or "TD01").upper()
    if doc_type not in codes.DOCUMENT_TYPES or doc_type in codes.SIMPLIFIED_TYPES:
        raise InvoiceSpecError(f"document type {doc_type} is not an ordinary FatturaPA type")
    stamp = spec.get("stamp_duty")
    stamp_charged = isinstance(stamp, dict) and bool(stamp.get("charge_to_customer"))
    lines = _lines(spec, stamp_charged)
    vat_due = str(spec.get("vat_due") or ("S" if version == "FPA12" else "I")).upper()
    if vat_due not in codes.VAT_DUE:
        raise InvoiceSpecError("vat_due must be I, D or S")

    ElementTree.register_namespace("p", NAMESPACE)
    ElementTree.register_namespace("ds", DSIG)
    ElementTree.register_namespace("xsi", XSI)
    root = ElementTree.Element(f"{{{NAMESPACE}}}FatturaElettronica", {"versione": version,
                                                                    f"{{{XSI}}}schemaLocation": SCHEMA_LOCATION})
    header = _sub(root, "FatturaElettronicaHeader")
    transmission = _sub(header, "DatiTrasmissione")
    sender = spec.get("transmitter") or {}
    if sender.get("id"):
        sender_country, sender_id = str(sender.get("country") or "IT").upper(), str(sender["id"])
    else:
        sender_country, sender_id = _split_vat(supplier.get("vat") or "", "supplier")
    ident = _sub(transmission, "IdTrasmittente")
    _sub(ident, "IdPaese", sender_country)
    _sub(ident, "IdCodice", sender_id)
    progressive = str(spec.get("progressive") or "00001")
    _sub(transmission, "ProgressivoInvio", progressive)
    _sub(transmission, "FormatoTrasmissione", version)
    default_code = "0000000" if version == "FPR12" else ""
    _sub(transmission, "CodiceDestinatario", str(spec.get("recipient_code") or default_code).upper())
    if spec.get("pec"):
        _sub(transmission, "PECDestinatario", str(spec["pec"]))
    _party(header, "CedentePrestatore", supplier, supplier=True)
    _party(header, "CessionarioCommittente", customer, supplier=False)

    body = _sub(root, "FatturaElettronicaBody")
    general = _sub(_sub(body, "DatiGenerali"), "DatiGeneraliDocumento")
    _sub(general, "TipoDocumento", doc_type)
    _sub(general, "Divisa", str(document.get("currency") or "EUR").upper())
    _sub(general, "Data", str(document.get("date") or ""))
    _sub(general, "Numero", str(document.get("number") or ""))

    fund_spec = spec.get("pension_fund") or None
    fund = None
    if fund_spec:
        base = sum((line["total"] for line in lines if line["nature"] != "N1" or line["reference"] != STAMP_REFERENCE),
                   Decimal(0))
        rate = _dec(fund_spec.get("rate", 4), "pension_fund rate")
        vat_rate = _dec(fund_spec.get("vat_rate", 22), "pension_fund vat_rate")
        fund = {"type": str(fund_spec.get("type") or "TC22"), "rate": rate, "amount": _round(base * rate / 100),
                "base": base, "vat_rate": vat_rate, "nature": "" if vat_rate else str(fund_spec.get("nature") or ""),
                "withholding": bool(fund_spec.get("withholding"))}
    withholding_spec = spec.get("withholding") or None
    withholding = None
    if withholding_spec:
        base = (sum((line["total"] for line in lines if line["withholding"]), Decimal(0))
                + (fund["amount"] if fund and fund["withholding"] else Decimal(0)))
        if not base:
            raise InvoiceSpecError("withholding given but no line has \"withholding\": true")
        rate = _dec(withholding_spec.get("rate", 20), "withholding rate")
        amount = (_dec(withholding_spec["amount"], "withholding amount") if withholding_spec.get("amount") not in (None, "")
                  else _round(base * rate / 100))
        withholding = {"type": str(withholding_spec.get("type") or "RT01"), "rate": rate, "amount": amount,
                       "reason": str(withholding_spec.get("reason") or "A")}
        block = _sub(general, "DatiRitenuta")
        _sub(block, "TipoRitenuta", withholding["type"])
        _sub(block, "ImportoRitenuta", _fmt(amount))
        _sub(block, "AliquotaRitenuta", _fmt(rate))
        _sub(block, "CausalePagamento", withholding["reason"])
    if stamp:
        block = _sub(general, "DatiBollo")
        _sub(block, "BolloVirtuale", "SI")
        _sub(block, "ImportoBollo", codes.STAMP_AMOUNT)
    if fund:
        block = _sub(general, "DatiCassaPrevidenziale")
        _sub(block, "TipoCassa", fund["type"])
        _sub(block, "AlCassa", _fmt(fund["rate"]))
        _sub(block, "ImportoContributoCassa", _fmt(fund["amount"]))
        _sub(block, "ImponibileCassa", _fmt(fund["base"]))
        _sub(block, "AliquotaIVA", _fmt(fund["vat_rate"]))
        if fund["withholding"]:
            _sub(block, "Ritenuta", "SI")
        if fund["nature"]:
            _sub(block, "Natura", fund["nature"])

    # VAT summary by (rate, nature): lines + pension fund
    groups: dict[tuple[Decimal, str], dict] = {}
    for line in lines:
        group = groups.setdefault((line["rate"], line["nature"]), {"taxable": Decimal(0), "reference": line["reference"]})
        group["taxable"] += line["total"]
    if fund:
        group = groups.setdefault((fund["vat_rate"], fund["nature"]), {"taxable": Decimal(0), "reference": ""})
        group["taxable"] += fund["amount"]
    rounding = _dec(document.get("rounding") or 0, "rounding")
    taxable_total = sum((g["taxable"] for g in groups.values()), Decimal(0))
    tax_total = sum((_round(g["taxable"] * rate / 100) for (rate, _), g in groups.items()), Decimal(0))
    total = taxable_total + tax_total + rounding
    _sub(general, "ImportoTotaleDocumento", _fmt(total))
    if rounding:
        _sub(general, "Arrotondamento", _fmt(rounding))
    for reason in document.get("reasons") or []:
        text = str(reason)
        for start in range(0, len(text), 200):                 # Causale is 200 characters, repeatable
            _sub(general, "Causale", text[start:start + 200])

    goods = _sub(body, "DatiBeniServizi")
    for number, line in enumerate(lines, 1):
        item = _sub(goods, "DettaglioLinee")
        _sub(item, "NumeroLinea", number)
        if line["code"]:
            article = _sub(item, "CodiceArticolo")
            _sub(article, "CodiceTipo", "INTERNO")
            _sub(article, "CodiceValore", line["code"][:35])
        _sub(item, "Descrizione", line["description"][:1000])
        if line["quantity"] is not None:
            _sub(item, "Quantita", _fmt(line["quantity"]))
            if line["unit"]:
                _sub(item, "UnitaMisura", line["unit"][:10])
        start, end = line["period"]
        if start:
            _sub(item, "DataInizioPeriodo", str(start))
        if end:
            _sub(item, "DataFinePeriodo", str(end))
        _sub(item, "PrezzoUnitario", _fmt(line["price"]))
        if line["discount"]:
            block = _sub(item, "ScontoMaggiorazione")
            _sub(block, "Tipo", "SC")
            if line["discount"][0] == "percent":
                _sub(block, "Percentuale", _fmt(line["discount"][1]))
            else:
                _sub(block, "Importo", _fmt(line["discount"][1]))
        _sub(item, "PrezzoTotale", _fmt(line["total"]))
        _sub(item, "AliquotaIVA", _fmt(line["rate"]))
        if line["withholding"]:
            _sub(item, "Ritenuta", "SI")
        if line["nature"]:
            _sub(item, "Natura", line["nature"])
    for (rate, nature), group in groups.items():
        row = _sub(goods, "DatiRiepilogo")
        _sub(row, "AliquotaIVA", _fmt(rate))
        if nature:
            _sub(row, "Natura", nature)
        _sub(row, "ImponibileImporto", _fmt(group["taxable"]))
        _sub(row, "Imposta", _fmt(_round(group["taxable"] * rate / 100)))
        if rate:
            _sub(row, "EsigibilitaIVA", vat_due)
        if nature:
            _sub(row, "RiferimentoNormativo", (group["reference"] or codes.NATURES.get(nature, nature))[:100])

    payment = spec.get("payment") or None
    if payment:
        net = total - (withholding["amount"] if withholding else Decimal(0))
        if vat_due == "S":
            net -= sum((_round(g["taxable"] * rate / 100) for (rate, _), g in groups.items() if rate), Decimal(0))
        block = _sub(body, "DatiPagamento")
        _sub(block, "CondizioniPagamento", str(payment.get("conditions") or "TP02"))
        detail = _sub(block, "DettaglioPagamento")
        if payment.get("beneficiary"):
            _sub(detail, "Beneficiario", str(payment["beneficiary"])[:200])
        _sub(detail, "ModalitaPagamento", str(payment.get("method") or "MP05"))
        if payment.get("due_date"):
            _sub(detail, "DataScadenzaPagamento", str(payment["due_date"]))
        _sub(detail, "ImportoPagamento", _fmt(_dec(payment["amount"], "payment amount") if payment.get("amount") else net))
        if payment.get("iban"):
            _sub(detail, "IBAN", re.sub(r"\s+", "", str(payment["iban"])).upper())
    ElementTree.indent(root, "  ")
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ElementTree.tostring(root, encoding="utf-8", xml_declaration=False)


def file_name(spec: dict, invoice: Invoice) -> str:
    """The SdI name: IdPaese + IdCodice of the transmitter, '_', progressive (5 characters max)."""
    t = invoice.transmission
    progressive = re.sub(r"[^A-Za-z0-9]", "", t.get("progressive") or "00001")[-5:] or "00001"
    return f"{t.get('country', 'IT')}{t.get('id', '')}_{progressive}.xml"


def create_invoice(spec: dict) -> tuple[bytes, Invoice]:
    """XML + the invoice read back; InvoiceSpecError listing the errors when the checks fail."""
    data = build_invoice_xml(spec)
    invoice = parse_invoice(data, "")
    errors = [issue.text() for issue in invoice.issues if issue.level == "error"]
    if errors:
        raise InvoiceSpecError("the invoice would not pass the checks:\n" + "\n".join(errors))
    invoice.source = file_name(spec, invoice)
    return data, invoice
