"""
Italian e-invoices (FatturaPA FPA12 / FPR12 1.2.x, simplified FSM10) - engine/formats/fiscal: parsing, the checks of
mandatory fields / codes / totals (SdI error codes), signed .p7m content (DER, BER indefinite lengths, base64,
nested), zip of invoices with SdI notifications, invoice XML written from JSON and refused when invalid, the
summary table (CSV + XLSX), the fiscal_files tool, inspect_file, upload descriptions, keyword-only selection.
"""

from __future__ import annotations

import asyncio
import base64
import csv
import datetime
import json
import zipfile
from decimal import Decimal

import pytest

from engine.formats.fiscal import NOTICE, describe_path, is_fiscal_file, read_path
from engine.formats.fiscal.cms import CmsError, extract_signed_content, looks_like_cms
from engine.formats.fiscal.fatturapa import describe_invoice, parse_invoice, summary_rows
from engine.formats.fiscal.fatturapa_write import InvoiceSpecError, build_invoice_xml, create_invoice
from engine.formats.fiscal.ids import codice_fiscale_ok, partita_iva_ok

SUPPLIER_VAT = "01234567897"            # valid check digit
CUSTOMER_VAT = "12345678903"


def spec(**changes) -> dict:
    base = {
        "supplier": {"vat": f"IT{SUPPLIER_VAT}", "name": "Studio Rossi", "regime": "RF01",
                     "address": {"street": "Via Roma", "number": "1", "cap": "20100", "city": "Milano", "province": "MI"}},
        "customer": {"vat": f"IT{CUSTOMER_VAT}", "name": "Cliente Srl",
                     "address": {"street": "Via Po", "cap": "10100", "city": "Torino", "province": "TO"}},
        "document": {"type": "TD06", "date": "2026-10-01", "number": "12/2026", "reasons": ["Consulenza"]},
        "lines": [{"description": "Consulenza", "quantity": 2, "unit": "h", "unit_price": "50", "vat_rate": 22,
                   "withholding": True}],
        "withholding": {"type": "RT01", "rate": 20, "reason": "A"},
        "pension_fund": {"type": "TC22", "rate": 4, "vat_rate": 22},
        "payment": {"method": "MP05", "due_date": "2026-10-31", "iban": "IT60X0542811101000000123456"},
    }
    base.update(changes)
    return base


def invoice_xml(body: str, *, version="FPR12", recipient="0000000", supplier_vat=SUPPLIER_VAT) -> bytes:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<p:FatturaElettronica versione="{version}" xmlns:p="http://ivaservizi.agenziaentrate.gov.it/docs/xsd/fatture/v1.2">
 <FatturaElettronicaHeader>
  <DatiTrasmissione><IdTrasmittente><IdPaese>IT</IdPaese><IdCodice>{supplier_vat}</IdCodice></IdTrasmittente>
   <ProgressivoInvio>00007</ProgressivoInvio><FormatoTrasmissione>{version}</FormatoTrasmissione>
   <CodiceDestinatario>{recipient}</CodiceDestinatario></DatiTrasmissione>
  <CedentePrestatore><DatiAnagrafici><IdFiscaleIVA><IdPaese>IT</IdPaese><IdCodice>{supplier_vat}</IdCodice></IdFiscaleIVA>
   <Anagrafica><Denominazione>Fornitore Spa</Denominazione></Anagrafica><RegimeFiscale>RF01</RegimeFiscale></DatiAnagrafici>
   <Sede><Indirizzo>Via A</Indirizzo><CAP>00100</CAP><Comune>Roma</Comune><Provincia>RM</Provincia><Nazione>IT</Nazione></Sede>
  </CedentePrestatore>
  <CessionarioCommittente><DatiAnagrafici><CodiceFiscale>RSSMRA85T10A562S</CodiceFiscale>
   <Anagrafica><Nome>Mario</Nome><Cognome>Rossi</Cognome></Anagrafica></DatiAnagrafici>
   <Sede><Indirizzo>Via B</Indirizzo><CAP>00100</CAP><Comune>Roma</Comune><Nazione>IT</Nazione></Sede>
  </CessionarioCommittente>
 </FatturaElettronicaHeader>
 <FatturaElettronicaBody>{body}</FatturaElettronicaBody>
</p:FatturaElettronica>""".encode()


GOOD_BODY = """
  <DatiGenerali><DatiGeneraliDocumento><TipoDocumento>TD01</TipoDocumento><Divisa>EUR</Divisa><Data>2026-09-30</Data>
   <Numero>A-15</Numero><DatiBollo><BolloVirtuale>SI</BolloVirtuale><ImportoBollo>2.00</ImportoBollo></DatiBollo>
   <ImportoTotaleDocumento>224.00</ImportoTotaleDocumento></DatiGeneraliDocumento></DatiGenerali>
  <DatiBeniServizi>
   <DettaglioLinee><NumeroLinea>1</NumeroLinea><Descrizione>Widget</Descrizione><Quantita>4.00</Quantita>
    <PrezzoUnitario>25.00</PrezzoUnitario><ScontoMaggiorazione><Tipo>SC</Tipo><Percentuale>10.00</Percentuale></ScontoMaggiorazione>
    <PrezzoTotale>90.00</PrezzoTotale><AliquotaIVA>22.00</AliquotaIVA></DettaglioLinee>
   <DettaglioLinee><NumeroLinea>2</NumeroLinea><Descrizione>Exempt service</Descrizione>
    <PrezzoUnitario>112.20</PrezzoUnitario><PrezzoTotale>112.20</PrezzoTotale><AliquotaIVA>0.00</AliquotaIVA><Natura>N4</Natura></DettaglioLinee>
   <DatiRiepilogo><AliquotaIVA>22.00</AliquotaIVA><ImponibileImporto>90.00</ImponibileImporto><Imposta>19.80</Imposta>
    <EsigibilitaIVA>I</EsigibilitaIVA></DatiRiepilogo>
   <DatiRiepilogo><AliquotaIVA>0.00</AliquotaIVA><Natura>N4</Natura><ImponibileImporto>112.20</ImponibileImporto>
    <Imposta>0.00</Imposta><RiferimentoNormativo>Art. 10 DPR 633/72</RiferimentoNormativo></DatiRiepilogo>
  </DatiBeniServizi>
  <DatiPagamento><CondizioniPagamento>TP02</CondizioniPagamento><DettaglioPagamento><ModalitaPagamento>MP05</ModalitaPagamento>
   <DataScadenzaPagamento>2026-10-30</DataScadenzaPagamento><ImportoPagamento>224.00</ImportoPagamento></DettaglioPagamento></DatiPagamento>
  <Allegati><NomeAttachment>fattura.pdf</NomeAttachment><FormatoAttachment>PDF</FormatoAttachment><Attachment>JVBERi0xLjQK</Attachment></Allegati>
"""

BAD_BODY = """
  <DatiGenerali><DatiGeneraliDocumento><TipoDocumento>TD01</TipoDocumento><Divisa>EUR</Divisa><Data>2026-09-30</Data>
   <Numero>ABC</Numero><ImportoTotaleDocumento>500.00</ImportoTotaleDocumento></DatiGeneraliDocumento></DatiGenerali>
  <DatiBeniServizi>
   <DettaglioLinee><NumeroLinea>1</NumeroLinea><Descrizione>Wrong total</Descrizione><Quantita>3</Quantita>
    <PrezzoUnitario>10.00</PrezzoUnitario><PrezzoTotale>31.00</PrezzoTotale><AliquotaIVA>22.00</AliquotaIVA><Ritenuta>SI</Ritenuta></DettaglioLinee>
   <DettaglioLinee><NumeroLinea>2</NumeroLinea><Descrizione>Zero without nature</Descrizione>
    <PrezzoUnitario>5.00</PrezzoUnitario><PrezzoTotale>5.00</PrezzoTotale><AliquotaIVA>0.00</AliquotaIVA></DettaglioLinee>
   <DettaglioLinee><NumeroLinea>3</NumeroLinea><Descrizione>Generic nature</Descrizione>
    <PrezzoUnitario>5.00</PrezzoUnitario><PrezzoTotale>5.00</PrezzoTotale><AliquotaIVA>0.00</AliquotaIVA><Natura>N2</Natura></DettaglioLinee>
   <DatiRiepilogo><AliquotaIVA>22.00</AliquotaIVA><ImponibileImporto>50.00</ImponibileImporto><Imposta>3.00</Imposta></DatiRiepilogo>
  </DatiBeniServizi>
"""


def issue_codes(invoice) -> set[str]:
    return {issue.code for issue in invoice.issues if issue.code}


# --------------------------------------------------------------------------- identifiers

def test_identifier_check_characters():
    assert codice_fiscale_ok("RSSMRA85T10A562S")
    assert not codice_fiscale_ok("RSSMRA85T10A562A")
    assert partita_iva_ok(SUPPLIER_VAT) and partita_iva_ok(CUSTOMER_VAT)
    assert not partita_iva_ok("01234567890")
    assert codice_fiscale_ok(SUPPLIER_VAT)                 # an entity's codice fiscale is 11 digits


# --------------------------------------------------------------------------- reading and checks

def test_a_correct_invoice_reads_with_no_errors():
    invoice = parse_invoice(invoice_xml(GOOD_BODY), "IT01234567897_00007.xml")
    assert [i.text() for i in invoice.issues if i.level == "error"] == []
    body = invoice.bodies[0]
    assert body.taxable_total == Decimal("202.20") and body.tax_total == Decimal("19.80")
    assert invoice.customer.name == "Mario Rossi" and invoice.customer.tax_code == "RSSMRA85T10A562S"
    text = describe_invoice(invoice)
    assert "TD01 invoice no. A-15" in text and "4 x 25.00, SC 10% = 90.00" in text
    assert "N4 exempt" in text and "Attachment: fattura.pdf (PDF" in text
    assert "includes the stamp duty 2.00" in text          # total = taxable + VAT + bollo without a line
    assert "Stamp duty: virtual SI, amount 2.00" in text


def test_the_checks_mirror_the_sdi_errors():
    invoice = parse_invoice(invoice_xml(BAD_BODY, recipient="ABC123"), "bad.xml")
    found = issue_codes(invoice)
    for code in ("00423", "00400", "00445", "00411", "00419", "00421", "00422", "00425", "00427"):
        assert code in found, code
    texts = "\n".join(i.text() for i in invoice.issues)
    assert "PrezzoTotale 31.00 but PrezzoUnitario x Quantita (with discounts) = 30.00" in texts
    assert "ImportoTotaleDocumento 500.00" in texts


def test_wrong_identifiers_and_formats_are_reported():
    invoice = parse_invoice(invoice_xml(GOOD_BODY, supplier_vat="01234567890", version="FPA12", recipient="0000000"), "x.xml")
    texts = "\n".join(i.text() for i in invoice.issues)
    assert "Partita IVA 01234567890" in texts
    assert "00427" in issue_codes(invoice)                  # FPA12 needs the 6-character office code
    simplified_root = invoice_xml(GOOD_BODY, version="FSM10")
    assert any("versione 'FSM10'" in i.message for i in parse_invoice(simplified_root).issues)


def test_withholding_pension_fund_and_payment_checks():
    data, invoice = create_invoice(spec())
    body = invoice.bodies[0]
    assert body.funds[0].amount == Decimal("4.00") and body.withholdings[0].amount == Decimal("20.00")
    assert body.total == Decimal("126.88") and body.net_to_pay == Decimal("106.88")
    tampered = data.replace(b"<ImportoRitenuta>20.00", b"<ImportoRitenuta>25.00").replace(
        b"<ImportoPagamento>106.88", b"<ImportoPagamento>126.88")
    texts = "\n".join(i.text() for i in parse_invoice(tampered).issues)
    assert "ImportoRitenuta 25.00 but 20% of the base 100.00 = 20.00" in texts
    assert "payments add up to 126.88, the net to pay is 101.88" in texts
    assert not [i for i in parse_invoice(tampered).issues if i.level == "error"]   # warnings: the law allows shares


def test_split_payment_and_stamp_duty_hint():
    data, invoice = create_invoice(spec(format="FPA12", recipient_code="UFABCD", withholding=None, pension_fund=None,
                                        lines=[{"description": "Servizio", "unit_price": 1000, "vat_rate": 22}]))
    body = invoice.bodies[0]
    assert body.summary[0].vat_due == "S" and body.net_to_pay == Decimal("1000.00")
    exempt = spec(withholding=None, pension_fund=None, document={"type": "TD01", "date": "2026-10-01", "number": "3"},
                  lines=[{"description": "Formazione", "unit_price": 100, "vat_rate": 0, "nature": "N4"}])
    _, without_stamp = create_invoice(exempt)
    assert any("stamp duty is usually due above 77.47" in i.message for i in without_stamp.issues)
    _, charged = create_invoice({**exempt, "stamp_duty": {"charge_to_customer": True}})
    lines = charged.bodies[0].lines
    assert lines[-1].description == "Imposta di bollo" and lines[-1].nature == "N1"
    assert charged.bodies[0].total == Decimal("102.00")
    assert not any("stamp duty is usually due" in i.message for i in charged.issues)


def test_simplified_invoice_fsm10():
    data = b"""<?xml version="1.0"?>
<p:FatturaElettronicaSemplificata versione="FSM10" xmlns:p="http://ivaservizi.agenziaentrate.gov.it/docs/xsd/fatture/v1.0">
 <FatturaElettronicaHeader>
  <DatiTrasmissione><IdTrasmittente><IdPaese>IT</IdPaese><IdCodice>01234567897</IdCodice></IdTrasmittente>
   <ProgressivoInvio>1</ProgressivoInvio><FormatoTrasmissione>FSM10</FormatoTrasmissione><CodiceDestinatario>0000000</CodiceDestinatario></DatiTrasmissione>
  <CedentePrestatore><IdFiscaleIVA><IdPaese>IT</IdPaese><IdCodice>01234567897</IdCodice></IdFiscaleIVA>
   <Denominazione>Bar Centrale</Denominazione><Sede><Indirizzo>Piazza 1</Indirizzo><CAP>50100</CAP><Comune>Firenze</Comune><Nazione>IT</Nazione></Sede>
   <RegimeFiscale>RF01</RegimeFiscale></CedentePrestatore>
  <CessionarioCommittente><IdentificativiFiscali><CodiceFiscale>RSSMRA85T10A562S</CodiceFiscale></IdentificativiFiscali>
   <AltriDatiIdentificativi><Nome>Mario</Nome><Cognome>Rossi</Cognome><Sede><Indirizzo>Via C</Indirizzo><CAP>50100</CAP><Comune>Firenze</Comune><Nazione>IT</Nazione></Sede></AltriDatiIdentificativi>
  </CessionarioCommittente>
 </FatturaElettronicaHeader>
 <FatturaElettronicaBody>
  <DatiGenerali><DatiGeneraliDocumento><TipoDocumento>TD07</TipoDocumento><Divisa>EUR</Divisa><Data>2026-09-01</Data><Numero>9</Numero></DatiGeneraliDocumento></DatiGenerali>
  <DatiBeniServizi><Descrizione>Catering</Descrizione><Importo>366.00</Importo><DatiIVA><Aliquota>22.00</Aliquota></DatiIVA></DatiBeniServizi>
  <DatiBeniServizi><Descrizione>Extra</Descrizione><Importo>61.00</Importo><DatiIVA><Imposta>11.00</Imposta></DatiIVA></DatiBeniServizi>
 </FatturaElettronicaBody>
</p:FatturaElettronicaSemplificata>"""
    invoice = parse_invoice(data, "IT01234567897_00001.xml")
    assert invoice.kind == "simplified" and invoice.supplier.name == "Bar Centrale"
    body = invoice.bodies[0]
    assert body.computed_total == Decimal("427.00") and body.tax_total == Decimal("77.00")
    assert any("exceeds the 400.00 EUR limit" in i.message for i in invoice.issues)
    assert "(VAT included)" in describe_invoice(invoice)


# --------------------------------------------------------------------------- signed .p7m

def _sign(content: bytes) -> bytes:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import pkcs7
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test Signer")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(1).not_valid_before(now).not_valid_after(now + datetime.timedelta(days=1))
            .sign(key, hashes.SHA256()))
    return (pkcs7.PKCS7SignatureBuilder().set_data(content).add_signer(cert, key, hashes.SHA256())
            .sign(serialization.Encoding.DER, [pkcs7.PKCS7Options.Binary]))


def _ber_envelope(content: bytes) -> bytes:
    """A SignedData written with BER indefinite lengths and a constructed (chunked) eContent, as some tools do."""
    oid_signed = bytes.fromhex("06092a864886f70d010702")
    oid_data = bytes.fromhex("06092a864886f70d010701")
    chunks = b"".join(b"\x04" + bytes([len(content[i:i + 100])]) + content[i:i + 100] for i in range(0, len(content), 100))
    econtent = b"\xa0\x80" + b"\x24\x80" + chunks + b"\x00\x00" + b"\x00\x00"
    encap = b"\x30\x80" + oid_data + econtent + b"\x00\x00"
    signed = b"\x30\x80" + b"\x02\x01\x01" + b"\x31\x00" + encap + b"\x31\x00" + b"\x00\x00"
    return b"\x30\x80" + oid_signed + b"\xa0\x80" + signed + b"\x00\x00" + b"\x00\x00"


def test_p7m_content_is_extracted_in_every_encoding():
    xml = invoice_xml(GOOD_BODY)
    der = _sign(xml)
    assert looks_like_cms(der)
    signed = extract_signed_content(der)
    assert signed.content == xml and signed.layers == 1 and signed.signers == 1
    assert extract_signed_content(base64.encodebytes(der)).content == xml                  # base64 text
    pem = b"-----BEGIN PKCS7-----\n" + base64.encodebytes(der) + b"-----END PKCS7-----\n"
    assert extract_signed_content(pem).content == xml
    nested = extract_signed_content(_sign(der))                                             # signed twice
    assert nested.content == xml and nested.layers == 2
    assert extract_signed_content(_ber_envelope(xml)).content == xml                        # BER, chunked


def test_detached_and_damaged_envelopes_are_refused():
    from cryptography.hazmat.primitives.serialization import pkcs7

    with pytest.raises(CmsError):
        extract_signed_content(b"\x30\x03\x02\x01\x01")
    with pytest.raises(CmsError):
        extract_signed_content(_sign(b"x")[:40])
    detached = _ber_envelope(b"x").replace(b"\xa0\x80\x24\x80\x04\x01x\x00\x00\x00\x00", b"")
    with pytest.raises(CmsError, match="detached"):
        extract_signed_content(detached)
    assert pkcs7                                                                             # imported for the builder


def test_signed_invoice_file_is_read_and_noted(tmp_path):
    path = tmp_path / "IT01234567897_00007.xml.p7m"
    path.write_bytes(_sign(invoice_xml(GOOD_BODY)))
    assert is_fiscal_file(path)
    text = describe_path(path)
    assert "Signed file (.p7m): 1 signature envelope, 1 signer declared" in text
    assert "signature itself was not verified" in text and text.endswith(NOTICE)


# --------------------------------------------------------------------------- zip, folders, summary

NOTIFICATION = b"""<?xml version="1.0"?><ns2:RicevutaConsegna xmlns:ns2="http://ivaservizi.agenziaentrate.gov.it/docs/xsd/fatture/messaggi/v1.0" versione="1.0">
<IdentificativoSdI>123456</IdentificativoSdI><NomeFile>IT01234567897_00007.xml</NomeFile><DataOraRicezione>2026-09-30T10:00:00</DataOraRicezione>
</ns2:RicevutaConsegna>"""


def _zip(tmp_path):
    path = tmp_path / "fatture.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("IT01234567897_00007.xml", invoice_xml(GOOD_BODY))
        archive.writestr("IT01234567897_00008.xml.p7m", _sign(invoice_xml(BAD_BODY)))
        archive.writestr("IT01234567897_00007_RC_001.xml", NOTIFICATION)
    return path


def test_zip_of_invoices_with_notifications(tmp_path):
    path = _zip(tmp_path)
    assert is_fiscal_file(path)
    result = read_path(path)
    assert len(result.invoices) == 2 and len(result.texts) == 1
    assert "delivery receipt (RC)" in result.texts[0] and "SdI identifier: 123456" in result.texts[0]
    rows = summary_rows(result.invoices)
    assert rows[0][2] == "A-15" and rows[0][11] == 224.0 and rows[1][16] > 0
    other = tmp_path / "other.zip"
    with zipfile.ZipFile(other, "w") as archive:
        archive.writestr("readme.txt", "hello")
    assert not is_fiscal_file(other)


def test_unrelated_xml_is_not_claimed(tmp_path):
    path = tmp_path / "pom.xml"
    path.write_text("<project><modelVersion>4.0.0</modelVersion></project>")
    assert not is_fiscal_file(path)
    invoice = tmp_path / "invoice.xml"
    invoice.write_bytes(invoice_xml(GOOD_BODY))
    assert is_fiscal_file(invoice)


# --------------------------------------------------------------------------- writing

def test_written_invoice_follows_the_schema_order():
    data = build_invoice_xml(spec())
    text = data.decode()
    order = ["<TipoDocumento>", "<Divisa>", "<Data>", "<Numero>", "<DatiRitenuta>", "<DatiCassaPrevidenziale>",
             "<ImportoTotaleDocumento>", "<Causale>"]
    positions = [text.index(tag) for tag in order]
    assert positions == sorted(positions)
    assert 'versione="FPR12"' in text and "<ImponibileImporto>104.00</ImponibileImporto>" in text


def test_invalid_descriptions_are_refused():
    with pytest.raises(InvoiceSpecError, match="vat_rate 0 needs a nature"):
        create_invoice(spec(lines=[{"description": "x", "unit_price": 1, "vat_rate": 0}]))
    with pytest.raises(InvoiceSpecError, match="Partita IVA"):
        create_invoice(spec(supplier={**spec()["supplier"], "vat": "IT01234567890"}))
    with pytest.raises(InvoiceSpecError, match="withholding"):
        create_invoice(spec(lines=[{"description": "x", "unit_price": 1, "vat_rate": 22}]))
    with pytest.raises(InvoiceSpecError, match="CodiceDestinatario missing"):
        create_invoice(spec(format="FPA12", withholding=None, pension_fund=None))       # office code missing


# --------------------------------------------------------------------------- tool, inspect_file, uploads

def make_context(services, conversation_id="fiscal"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


def test_tool_creates_reads_and_summarises(services, tmp_path, monkeypatch):
    from engine.tools.formats.fiscal import FiscalFilesTool

    marked = []
    monkeypatch.setattr("engine.security.privacy.sensitive.mark_sensitive", lambda c, category, source: marked.append(category))
    tool, context = FiscalFilesTool(), make_context(services)
    created = asyncio.run(tool.run({"action": "create_invoice", "invoice": json.dumps(spec())}, context))
    assert created.ok, created.output
    assert created.files[0].name == f"IT{SUPPLIER_VAT}_00001.xml" and NOTICE in created.output
    read = asyncio.run(tool.run({"action": "read", "path": str(created.files[0])}, context))
    assert read.ok and "0 errors" in read.output and marked == ["financial"]
    summary = asyncio.run(tool.run({"action": "summary", "path": str(_zip(tmp_path)), "name": "q3"}, context))
    assert summary.ok, summary.output
    assert [f.suffix for f in summary.files] == [".csv", ".xlsx"]
    with summary.files[0].open(encoding="utf-8-sig") as handle:
        table = list(csv.reader(handle, delimiter=";"))
    assert table[0][0] == "file" and len(table) == 3
    refused = asyncio.run(tool.run({"action": "create_invoice", "invoice": {"lines": []}}, context))
    assert not refused.ok


def test_inspect_file_and_upload_description(services, tmp_path):
    from engine.api.routes.files.files import describe_fiscal_upload
    from engine.tools.files.inspect import InspectFileTool

    path = tmp_path / "IT01234567897_00007.xml"
    path.write_bytes(invoice_xml(GOOD_BODY))
    result = asyncio.run(InspectFileTool().run({"path": str(path)}, make_context(services)))
    assert result.ok and "FatturaPA FPR12" in result.output and NOTICE in result.output
    conversation = services.conversations.create_conversation(model="m")
    info = services.files.save_bytes(conversation["id"], path.name, path.read_bytes(), origin="upload")
    described = asyncio.run(describe_fiscal_upload(services, info))
    assert described["description"].startswith("FatturaPA FPR12 TD01 no. A-15")


class SameVector:
    async def embed(self, model, texts):
        return [[1.0, 0.0, 0.0] for _ in texts]


def selected(registry, text):
    from engine.agents.tool_choice.tool_selector import ToolSelector

    return asyncio.run(ToolSelector(registry, SameVector(), "embed-model").select(text, computer_access=True))


@pytest.mark.parametrize("text", ["controlla la fattura elettronica IT0123_00001.xml", "read this .p7m invoice",
                                  "verifica la LIPE del trimestre", "check the F24 totals"])
def test_requests_naming_the_files_get_the_tool(text):
    from engine.tools.framework.registry import ToolRegistry

    assert "fiscal_files" in [t.name for t in selected(ToolRegistry(), text)]


@pytest.mark.parametrize("text", ["scrivi una poesia sul mare", "what's the weather tomorrow?", "send an invoice reminder email"])
def test_unrelated_turns_do_not_get_it(text):
    from engine.tools.framework.registry import ToolRegistry, default_tools

    with_tool = selected(ToolRegistry(), text)
    without = selected(ToolRegistry([t for t in default_tools() if t.name != "fiscal_files"]), text)
    assert "fiscal_files" not in {t.name for t in with_tool}
    assert json.dumps([t.schema() for t in with_tool]) == json.dumps([t.schema() for t in without])
