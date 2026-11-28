"""Reading FatturaPA XML (ordinary and simplified) and the SdI notifications."""

from __future__ import annotations

import re
from decimal import Decimal
from xml.etree import ElementTree

from engine.formats.fiscal import codes

from engine.formats.fiscal.fatturapa.model import (
    Body,
    DECIMAL_TEXT,
    Fund,
    Invoice,
    InvoiceError,
    Line,
    Party,
    Payment,
    SummaryRow,
    Withholding,
)
from engine.formats.fiscal.fatturapa.check import check_invoice


# ---------------------------------------------------------------- parsing

def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _kids(element: ElementTree.Element | None, name: str) -> list[ElementTree.Element]:
    if element is None:
        return []
    return [child for child in element if _local(child.tag) == name]


def _kid(element: ElementTree.Element | None, path: str) -> ElementTree.Element | None:
    for name in path.split("/"):
        found = _kids(element, name)
        element = found[0] if found else None
        if element is None:
            return None
    return element


def _text(element: ElementTree.Element | None, path: str) -> str:
    found = _kid(element, path)
    return (found.text or "").strip() if found is not None else ""


class _Numbers:
    """Decimal parsing that remembers the fields whose value is not a number (reported by the checks)."""

    def __init__(self, body: Body):
        self.body = body

    def __call__(self, element, path: str, where: str = "") -> Decimal | None:
        raw = _text(element, path)
        if not raw:
            return None
        # xs:decimal as the schema allows it (no exponent, no NaN / Infinity, bounded size): "1E30" would also make
        # every later rounding to cents fail
        if not DECIMAL_TEXT.fullmatch(raw):
            self.body.bad_numbers.append(f"{where + ' ' if where else ''}{path.rsplit('/', 1)[-1]} = {raw!r}")
            return None
        return Decimal(raw)


def _address(element) -> dict:
    return {key: _text(element, tag) for key, tag in (("street", "Indirizzo"), ("number", "NumeroCivico"), ("cap", "CAP"),
                                                      ("city", "Comune"), ("province", "Provincia"), ("country", "Nazione"))
            if _text(element, tag)}


def _party(element, simplified_customer: bool = False) -> Party:
    if element is None:
        return Party()
    if simplified_customer:                    # FSM10: IdentificativiFiscali + AltriDatiIdentificativi
        ids, other = _kid(element, "IdentificativiFiscali"), _kid(element, "AltriDatiIdentificativi")
        name = _text(other, "Denominazione") or " ".join(x for x in (_text(other, "Nome"), _text(other, "Cognome")) if x)
        return Party(name, _text(ids, "IdFiscaleIVA/IdPaese"), _text(ids, "IdFiscaleIVA/IdCodice"),
                     _text(ids, "CodiceFiscale"), "", _address(_kid(other, "Sede")))
    data = _kid(element, "DatiAnagrafici")
    holder = data if data is not None else element               # FSM10 supplier: the fields sit directly in it
    registry = _kid(holder, "Anagrafica")
    names = registry if registry is not None else holder
    name = _text(names, "Denominazione") or " ".join(x for x in (_text(names, "Nome"), _text(names, "Cognome")) if x)
    rea = _kid(element, "IscrizioneREA")
    rea_text = f"{_text(rea, 'Ufficio')}-{_text(rea, 'NumeroREA')}" if rea is not None else ""
    return Party(name, _text(holder, "IdFiscaleIVA/IdPaese"), _text(holder, "IdFiscaleIVA/IdCodice"),
                 _text(holder, "CodiceFiscale"), _text(holder, "RegimeFiscale") or _text(element, "RegimeFiscale"),
                 _address(_kid(element, "Sede")), rea_text)


def _discounts(element, number: _Numbers, where: str) -> list[tuple[str, Decimal | None, Decimal | None]]:
    return [(_text(d, "Tipo"), number(d, "Percentuale", where), number(d, "Importo", where))
            for d in _kids(element, "ScontoMaggiorazione")]


def _ordinary_body(element) -> Body:
    body = Body()
    number = _Numbers(body)
    general = _kid(element, "DatiGenerali/DatiGeneraliDocumento")
    body.doc_type, body.currency = _text(general, "TipoDocumento"), _text(general, "Divisa")
    body.date, body.number = _text(general, "Data"), _text(general, "Numero")
    body.reasons = [(c.text or "").strip() for c in _kids(general, "Causale") if (c.text or "").strip()]
    body.total, body.rounding = number(general, "ImportoTotaleDocumento"), number(general, "Arrotondamento")
    for item in _kids(general, "DatiRitenuta"):
        body.withholdings.append(Withholding(_text(item, "TipoRitenuta"), number(item, "ImportoRitenuta"),
                                             number(item, "AliquotaRitenuta"), _text(item, "CausalePagamento")))
    stamp = _kid(general, "DatiBollo")
    if stamp is not None:
        body.has_stamp, body.stamp_virtual = True, _text(stamp, "BolloVirtuale")
        body.stamp_amount = number(stamp, "ImportoBollo")
    for item in _kids(general, "DatiCassaPrevidenziale"):
        body.funds.append(Fund(_text(item, "TipoCassa"), number(item, "AlCassa"), number(item, "ImportoContributoCassa"),
                               number(item, "ImponibileCassa"), number(item, "AliquotaIVA"),
                               _text(item, "Ritenuta").upper() == "SI", _text(item, "Natura")))
    body.doc_discounts = _discounts(general, number, "document")
    data = _kid(element, "DatiGenerali")
    body.linked = [f"{_text(d, 'IdDocumento')} {_text(d, 'Data')}".strip() for d in _kids(data, "DatiFattureCollegate")]
    body.orders = [f"{_text(d, 'IdDocumento')} {_text(d, 'Data')}".strip() for d in _kids(data, "DatiOrdineAcquisto")]
    body.ddt = [f"{_text(d, 'NumeroDDT')} {_text(d, 'DataDDT')}".strip() for d in _kids(data, "DatiDDT")]
    goods = _kid(element, "DatiBeniServizi")
    for item in _kids(goods, "DettaglioLinee"):
        where = f"line {_text(item, 'NumeroLinea')}"
        body.lines.append(Line(_text(item, "NumeroLinea"), _text(item, "Descrizione"), number(item, "Quantita", where),
                               _text(item, "UnitaMisura"), number(item, "PrezzoUnitario", where),
                               number(item, "PrezzoTotale", where), number(item, "AliquotaIVA", where),
                               _text(item, "Natura"), _text(item, "Ritenuta").upper() == "SI",
                               _discounts(item, number, where)))
    for item in _kids(goods, "DatiRiepilogo"):
        body.summary.append(SummaryRow(number(item, "AliquotaIVA", "summary"), _text(item, "Natura"),
                                       number(item, "ImponibileImporto", "summary"), number(item, "Imposta", "summary"),
                                       _text(item, "EsigibilitaIVA"), number(item, "Arrotondamento", "summary"),
                                       number(item, "SpeseAccessorie", "summary"), _text(item, "RiferimentoNormativo")))
    for payment in _kids(element, "DatiPagamento"):
        body.payment_conditions = body.payment_conditions or _text(payment, "CondizioniPagamento")
        for item in _kids(payment, "DettaglioPagamento"):
            body.payments.append(Payment(_text(item, "ModalitaPagamento"), _text(item, "DataScadenzaPagamento"),
                                         number(item, "ImportoPagamento", "payment"), _text(item, "IBAN"),
                                         _text(item, "Beneficiario")))
    body.attachments = _attachments(element)
    return body


def _attachments(element) -> list[dict]:
    found = []
    for item in _kids(element, "Allegati"):
        encoded = re.sub(r"\s+", "", _text(item, "Attachment"))
        found.append({"name": _text(item, "NomeAttachment"), "format": _text(item, "FormatoAttachment"),
                      "compression": _text(item, "AlgoritmoCompressione"),
                      "description": _text(item, "DescrizioneAttachment"), "bytes": len(encoded) * 3 // 4})
    return found


def _simplified_body(element) -> Body:
    body = Body(_simplified=True)
    number = _Numbers(body)
    general = _kid(element, "DatiGenerali/DatiGeneraliDocumento")
    body.doc_type, body.currency = _text(general, "TipoDocumento"), _text(general, "Divisa")
    body.date, body.number = _text(general, "Data"), _text(general, "Numero")
    if _text(general, "BolloVirtuale"):
        body.has_stamp, body.stamp_virtual = True, _text(general, "BolloVirtuale")
    fixed = _kid(element, "DatiGenerali/DatiFatturaRettificata")
    if fixed is not None:
        body.linked = [f"{_text(fixed, 'NumeroFR')} {_text(fixed, 'DataFR')}".strip()]
    for index, item in enumerate(_kids(element, "DatiBeniServizi"), 1):
        where = f"line {index}"
        # Importo of the simplified invoice is the amount of the good / service including VAT; DatiIVA gives the
        # VAT as an amount (Imposta) or as a rate (Aliquota)
        body.lines.append(Line(str(index), _text(item, "Descrizione"), None, "", None, number(item, "Importo", where),
                               number(item, "DatiIVA/Aliquota", where), _text(item, "Natura"), False, [],
                               number(item, "DatiIVA/Imposta", where)))
    body.attachments = _attachments(element)
    return body


def notification_kind(root: ElementTree.Element) -> str:
    """'' or the description of an SdI notification file (receipts and outcome notices that travel with invoices)."""
    return codes.SDI_NOTIFICATIONS.get(_local(root.tag), "")


def describe_notification(root: ElementTree.Element, name: str) -> str:
    kind = notification_kind(root)
    lines = [f"SdI notification: {kind} - {name}"]
    for label, tag in (("SdI identifier", "IdentificativoSdI"), ("invoice file", "NomeFile"),
                       ("received", "DataOraRicezione"), ("delivered", "DataOraConsegna"), ("outcome", "Esito"),
                       ("description", "Descrizione"), ("message id", "MessageId")):
        value = _text(root, tag)
        if value:
            lines.append(f"  {label}: {value}")
    for error in root.iter():
        if _local(error.tag) == "Errore":
            lines.append(f"  error {_text(error, 'Codice')}: {_text(error, 'Descrizione')} {_text(error, 'Suggerimento')}".rstrip())
    return "\n".join(lines)


def root_of(data: bytes) -> ElementTree.Element:
    from engine.formats.common.safety import safe_xml

    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    try:
        return safe_xml(data)
    except ElementTree.ParseError as exc:
        raise InvoiceError(f"malformed XML: {exc}") from exc


def is_invoice_root(root: ElementTree.Element) -> bool:
    return _local(root.tag) in ("FatturaElettronica", "FatturaElettronicaSemplificata")


def parse_invoice(data: bytes, name: str = "") -> Invoice:
    root = root_of(data)
    local = _local(root.tag)
    if not is_invoice_root(root):
        raise InvoiceError(f"{name or 'the file'} is not a FatturaPA invoice (root element {local})")
    simplified = local == "FatturaElettronicaSemplificata"
    header = _kid(root, "FatturaElettronicaHeader")
    transmission = _kid(header, "DatiTrasmissione")
    invoice = Invoice("simplified" if simplified else "ordinary", root.get("versione", ""), source=name, size=len(data))
    invoice.transmission = {
        "country": _text(transmission, "IdTrasmittente/IdPaese"), "id": _text(transmission, "IdTrasmittente/IdCodice"),
        "progressive": _text(transmission, "ProgressivoInvio"), "format": _text(transmission, "FormatoTrasmissione"),
        "recipient_code": _text(transmission, "CodiceDestinatario"), "pec": _text(transmission, "PECDestinatario"),
    }
    invoice.supplier = _party(_kid(header, "CedentePrestatore"))
    invoice.customer = _party(_kid(header, "CessionarioCommittente"), simplified_customer=simplified)
    invoice.issuer = _text(header, "SoggettoEmittente")
    reader = _simplified_body if simplified else _ordinary_body
    invoice.bodies = [reader(body) for body in _kids(root, "FatturaElettronicaBody")]
    invoice.issues = check_invoice(invoice)
    return invoice
