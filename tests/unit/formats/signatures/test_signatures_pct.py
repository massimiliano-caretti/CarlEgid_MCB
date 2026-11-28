"""
Processo Civile Telematico checklist (engine/formats/signatures/pct.py): an envelope as a folder, a .zip and a MIME message;
main act native and signed (CAdES and PAdES), a scanned main act, an altered signature, attachment formats, file
names, DatiAtto.xml, the size limit with the PEC growth, the encrypted .enc refused with an explanation, and the four
PEC messages of a deposit recognised in order.
"""

from __future__ import annotations

import zipfile
from email.message import EmailMessage

import pytest

from engine.formats.signatures.model import FAILED, OK, WARNING
from engine.formats.signatures.pct import PctError, check_envelope, describe_envelope, describe_receipts, native_pdf_checks
from engine.formats.signatures.pec import read_pec_bytes
from tests.support.samples.signature_samples import _pdf, _stream, cades, pec_message, signed_pdf

NATIVE = signed_pdf("Ricorso per decreto ingiuntivo - Tribunale di Roma")       # its own PAdES signature too
DATI_ATTO = (b'<?xml version="1.0" encoding="UTF-8"?><AttoIntroduttivo><Ufficio>Tribunale di Roma</Ufficio>'
             b'<Avvocato codiceFiscale="RSSMRA80A01H501U"><Nome>Mario</Nome></Avvocato><Ruolo>contenzioso</Ruolo>'
             b'</AttoIntroduttivo>')


def scanned_pdf() -> bytes:
    return _pdf({1: b"<< /Type /Catalog /Pages 2 0 R >>", 2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
                 3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 4 0 R >>",
                 4: _stream(b"q 300 0 0 200 0 0 cm Q")})


def checklist(result):
    return {check.name: check for check in result.checks}


def envelope(folder, main: bytes, main_name="AttoPrincipale.pdf.p7m", extra=None):
    folder.mkdir(exist_ok=True)
    (folder / main_name).write_bytes(main)
    (folder / "allegato_1.pdf").write_bytes(NATIVE)
    (folder / "DatiAtto.xml").write_bytes(DATI_ATTO)
    for name, data in (extra or {}).items():
        (folder / name).write_bytes(data)
    return folder


def test_a_good_envelope_passes_the_checklist(tmp_path):
    result = check_envelope(envelope(tmp_path / "busta", cades(NATIVE)))
    items = checklist(result)
    assert result.main.name == "AttoPrincipale.pdf.p7m"
    for name in ("main act present", "main act: signature valid", "main act: native PDF", "main act: no active content",
                 "attachments: formats allowed", "DatiAtto.xml well formed", "file names", "envelope size"):
        assert items[name].status == OK, (name, items[name].detail)
    assert result.signers["AttoPrincipale.pdf.p7m"] == ["ROSSI MARIO (qualified certificate)"]
    text = describe_envelope(result)
    assert "not legal advice" in text and "no technical problem found" in text
    assert "AttoIntroduttivo/Ufficio: Tribunale di Roma" in text or "Ufficio: Tribunale di Roma" in text


def test_problems_are_reported(tmp_path):
    folder = envelope(tmp_path / "busta", scanned_pdf(), "atto_principale.pdf",
                      {"documento con spazi.docx": b"PK\x03\x04 not really", "nota.pdf.p7m": cades(b"x")})
    result = check_envelope(folder, max_envelope_mb=0.001)
    items = checklist(result)
    assert items["main act: signed"].status == FAILED
    assert items["main act: native PDF"].status == FAILED and "SCAN" in items["main act: native PDF"].detail
    assert items["attachment documento con spazi.docx: format allowed"].status == FAILED
    assert items["file names"].status == WARNING and "documento con spazi.docx" in items["file names"].detail
    assert items["envelope size"].status == FAILED
    assert "requirement(s) not met" in describe_envelope(result)


def test_altered_signed_main_act_and_explicit_main(tmp_path):
    altered = cades(NATIVE).replace(b"Tribunale di Roma", b"Tribunale di Rima")
    result = check_envelope(envelope(tmp_path / "b", altered), main="AttoPrincipale.pdf.p7m")
    assert checklist(result)["main act: signature valid"].status == FAILED
    missing = check_envelope(tmp_path / "b", main="nope.pdf")
    assert checklist(missing)["main act present"].status == FAILED


def test_pades_main_act_zip_and_mime_envelopes(tmp_path):
    archive = tmp_path / "busta.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("Ricorso.pdf", NATIVE)
        handle.writestr("DatiAtto.xml", DATI_ATTO)
    result = check_envelope(archive)
    assert result.main.name == "Ricorso.pdf" and checklist(result)["main act: signature valid"].status == OK
    message = EmailMessage()
    message["Subject"] = "busta"
    message.set_content("envelope")
    message.add_attachment(cades(NATIVE), maintype="application", subtype="pkcs7-mime", filename="Atto.pdf.p7m")
    message.add_attachment(DATI_ATTO, maintype="application", subtype="xml", filename="DatiAtto.xml")
    (tmp_path / "busta.eml").write_bytes(message.as_bytes())
    assert checklist(check_envelope(tmp_path / "busta.eml"))["main act: signature valid"].status == OK


def test_encrypted_envelope_is_explained(tmp_path):
    (tmp_path / "atto.enc").write_bytes(b"\x30\x82 encrypted")
    with pytest.raises(PctError, match="ENCRYPTED for the court office"):
        check_envelope(tmp_path / "atto.enc")


def test_active_content_is_flagged():
    checks = native_pdf_checks(NATIVE.replace(b"/Type /Catalog", b"/Type /Catalog /OpenAction << /S /JavaScript "
                                                                  b"/JS (app.alert(1)) >>"), "main act")
    active = next(c for c in checks if c.name == "main act: no active content")
    assert active.status == WARNING and "JavaScript" in active.detail


def test_deposit_receipts_in_order():
    outcome = b'<?xml version="1.0"?><EsitoAtto><Esito>OK</Esito><Descrizione>Controlli superati</Descrizione></EsitoAtto>'
    messages = [
        read_pec_bytes(pec_message("accettazione", include_original=False, own_id="<1@x>"), "1.eml"),
        read_pec_bytes(pec_message("avvenuta-consegna", own_id="<2@x>", delivery="tribunale@giustiziacert.it"),
                       "2.eml"),
        read_pec_bytes(pec_message("posta-certificata", own_id="<3@x>", include_original=False,
                                   subject_prefix="POSTA CERTIFICATA: ESITO CONTROLLI AUTOMATICI DEPOSITO",
                                   extra_xml=("EsitoAtto.xml", outcome)), "3.eml"),
    ]
    text = describe_receipts(messages)
    assert "acceptance of the deposit PEC (1st PEC" in text and "2nd PEC, RdAC: the deposit is made" in text
    assert "outcome of the automatic checks (3rd PEC)" in text and "Esito: OK" in text
    assert "Not among these messages: the outcome of the court office (4th PEC)" in text
    assert "Missing: the delivery receipt" not in text
    assert "Missing: the delivery receipt" in describe_receipts(messages[:1])
