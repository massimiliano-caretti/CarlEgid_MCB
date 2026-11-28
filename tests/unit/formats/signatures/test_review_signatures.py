"""
Review round 10, engine/formats/signatures: integrity must never be claimed without a verified signature value (a file
without the signer's certificate, a time-stamp token without a TSA signature, an XML signature without KeyInfo or
without references), ASN.1 times and OIDs read as the standards say, hostile input refused cleanly, and the
revocation fetcher never sent to the local network by the addresses of a hostile certificate.
"""

from __future__ import annotations

import hashlib
import mailbox
from datetime import datetime, timezone

import pytest
from lxml import etree

from engine.formats.signatures import asn1, read_signed_bytes
from engine.formats.signatures.cms import read_cms
from engine.formats.signatures.timestamps import verify_token
from tests.support.samples.signature_samples import (TST_INFO, later_signature_update, pki, signed_data, signed_pdf, signer_info,
                                     xades_enveloped)

DS = "http://www.w3.org/2000/09/xmldsig#"
CONTENT = b"%PDF-1.4\n% contratto di prova\n"


# --------------------------------------------------------------------------- ASN.1

@pytest.mark.parametrize("data", [b"\x80", b"\x2a\x86"])
def test_truncated_oid_is_an_asn1_error_not_an_index_error(data):
    with pytest.raises(asn1.Asn1Error):
        asn1.decode_oid(data)


def test_utctime_years_follow_rfc5280():
    assert asn1.decode_time(asn1.UTC_TIME, b"500101000000Z").year == 1950
    assert asn1.decode_time(asn1.UTC_TIME, b"491231235959Z").year == 2049
    assert asn1.decode_time(asn1.UTC_TIME, b"2601010930Z") == datetime(2026, 1, 1, 9, 30, tzinfo=timezone.utc)


def test_time_offsets_are_applied():
    assert asn1.decode_time(asn1.UTC_TIME, b"260101093000+0200") == datetime(2026, 1, 1, 7, 30, tzinfo=timezone.utc)
    moment = asn1.decode_time(asn1.GENERALIZED_TIME, b"20240101120000.25-0130")
    assert moment == datetime(2024, 1, 1, 13, 30, 0, 250000, tzinfo=timezone.utc)


@pytest.mark.parametrize("text", [b"2601", b"20240101120000.x", b"abcdefghijklZ"])
def test_bad_times_are_asn1_errors(text):
    with pytest.raises(asn1.Asn1Error):
        asn1.decode_time(asn1.GENERALIZED_TIME if len(text) > 13 else asn1.UTC_TIME, text)


# --------------------------------------------------------------------------- CMS

def test_cms_without_the_signer_certificate_is_not_intact():
    """A forger can change the content and its messageDigest when nobody verifies the signature value."""
    keys = pki()
    forged = b"%PDF-1.4\n% contratto MODIFICATO\n"
    data = signed_data(forged, [signer_info(keys["signer"], forged)], certs=[])
    report = read_cms(data, "contratto.pdf.p7m")
    signature = report.signatures[0]
    assert [c.status for c in signature.checks if c.name == "content digest"] == ["ok"]
    assert signature.intact is None and report.intact is None
    assert any(c.name == "signature value" and c.integrity and c.status == "not checked" for c in signature.checks)


def test_cms_with_damaged_signed_attributes_is_failed_not_a_crash():
    keys = pki()
    info = asn1.parse(signer_info(keys["signer"], CONTENT))
    damaged_attrs = asn1.encode(0xA0, asn1.seq(asn1.oid("1.2.840.113549.1.9.4"), asn1.octet_string(b"x")))
    parts = [child.raw for child in info.children]
    index = next(i for i, child in enumerate(info.children) if child.is_context(0))
    parts[index] = damaged_attrs
    data = signed_data(CONTENT, [asn1.seq(*parts)], certs=[keys["signer"], keys["ca"], keys["root"]])
    report = read_cms(data, "contratto.pdf.p7m")
    assert report.intact is False
    assert any(c.name == "signed attributes" and c.status == "FAILED" for c in report.signatures[0].checks)


# --------------------------------------------------------------------------- time-stamps

def test_timestamp_token_without_tsa_signature_is_not_intact():
    stamped = b"the stamped bytes"
    tst = asn1.seq(asn1.integer(1), asn1.oid("1.3.6.1.4.1.99999.1"),
                   asn1.seq(asn1.algorithm("2.16.840.1.101.3.4.2.1"), asn1.octet_string(hashlib.sha256(stamped).digest())),
                   asn1.integer(7), asn1.generalized_time(datetime(2026, 10, 1, tzinfo=timezone.utc)))
    token = signed_data(tst, [], certs=[], content_type=TST_INFO)
    stamp = verify_token(token, stamped, "the bytes")
    assert stamp.intact is False
    assert any(c.name == "TSA signature value" and c.status == "FAILED" for c in stamp.checks)


# --------------------------------------------------------------------------- XAdES

def _without(xml: bytes, path: str) -> bytes:
    root = etree.fromstring(xml)
    for element in root.iter(f"{{{DS}}}{path}"):
        element.getparent().remove(element)
    return etree.tostring(root)


def test_xades_without_certificate_is_not_intact():
    report = read_signed_bytes(_without(xades_enveloped(), "KeyInfo"), "fattura.xml")
    signature = report.signatures[0]
    assert all(c.status == "ok" for c in signature.checks if c.name.startswith("reference"))
    assert signature.intact is None
    assert any(c.name == "signature value" and c.integrity for c in signature.checks)


def test_xades_without_references_is_failed():
    report = read_signed_bytes(_without(xades_enveloped(), "Reference"), "fattura.xml")
    assert report.signatures[0].intact is False
    assert any(c.name == "references" and c.status == "FAILED" for c in report.signatures[0].checks)


def test_xades_damaged_base64_in_signing_certificate_and_timestamp_does_not_crash():
    root = etree.fromstring(xades_enveloped(timestamp=True))
    for element in root.iter():
        if isinstance(element.tag, str) and element.tag.endswith("}EncapsulatedTimeStamp"):
            element.text = "not*base64"
        if isinstance(element.tag, str) and element.tag == f"{{{DS}}}DigestValue" and \
                element.getparent().tag.endswith("}CertDigest"):
            element.text = "@@@"
    report = read_signed_bytes(etree.tostring(root), "fattura.xml")
    signature = report.signatures[0]
    assert any("time-stamp not readable" in note for note in signature.notes)


# --------------------------------------------------------------------------- PDF

def test_final_pdf_text_is_extracted_once_for_all_signatures(monkeypatch):
    from engine.formats.signatures import pades

    data = later_signature_update(signed_pdf()) + b"\n1 0 obj\n<< /Type /Annot >>\nendobj\n%%EOF\n"
    calls = []
    original = pades._page_texts
    monkeypatch.setattr(pades, "_page_texts", lambda raw: calls.append(len(raw)) or original(raw))
    report = read_signed_bytes(data, "contratto.pdf")
    assert len(report.signatures) == 2
    assert calls.count(len(data)) == 1


# --------------------------------------------------------------------------- certificates, revocation, PEC

def test_damaged_qc_extension_is_tolerated():
    from engine.formats.signatures.certs import qc_statements

    class Extensions:
        def get_extension_for_oid(self, oid):
            raise ValueError("duplicate extension")

    class Cert:
        extensions = Extensions()

    assert qc_statements(Cert()) == []


@pytest.mark.parametrize("url", ["http://127.0.0.1/ocsp", "http://192.168.1.1/crl", "http://169.254.169.254/x",
                                 "http://[::1]/ocsp"])
def test_revocation_addresses_of_the_local_network_are_refused(url):
    from engine.formats.signatures.revocation import _guard_request, public_address_problem

    assert public_address_problem(url)

    class Request:
        pass

    request = Request()
    request.url = url
    with pytest.raises(ValueError, match="address refused"):
        _guard_request(request)


def test_damaged_message_in_an_mbox_does_not_stop_the_reading(tmp_path, monkeypatch):
    from engine.formats.signatures import pec

    box = mailbox.mbox(str(tmp_path / "pec.mbox"))
    for subject in ("one", "two"):
        box.add(f"From: a@pec.test\r\nX-Ricevuta: accettazione\r\nSubject: {subject}\r\n\r\nx\r\n".encode())
    box.flush()
    box.close()
    original = pec.read_pec_bytes

    def flaky(data, source, trust=None):
        if b"Subject: one" in data:
            raise ValueError("damaged")
        return original(data, source, trust)

    monkeypatch.setattr(pec, "read_pec_bytes", flaky)
    messages, notes = pec.read_sources([tmp_path / "pec.mbox"])
    assert len(messages) == 1 and any("1 message(s) skipped" in note for note in notes)
