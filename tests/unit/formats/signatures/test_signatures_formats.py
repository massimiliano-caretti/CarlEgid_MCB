"""
Digital signatures and time-stamps (engine/formats/signatures): CAdES .p7m (attached, detached, nested, base64, BER),
interoperability with signatures made by `cryptography` and by openssl, PAdES (byte ranges, incremental updates,
document time-stamps), XAdES (exclusive / inclusive canonicalization, time-stamp), RFC 3161 / RFC 5544 / .m7m
time-stamps, certificate facts (fiscal code, QC statements), the local trust list, revocation through a fake
network, and every kind of tampering detected. All the signatures are created here (tests/support/samples/signature_samples.py).
"""

from __future__ import annotations

import base64
import shutil
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from engine.formats.signatures import asn1, read_signed_bytes, read_signed_file
from engine.formats.signatures.model import FAILED, NOT_CHECKED, OK, WARNING, describe_report
from tests.support.samples.signature_samples import (CF, NOW, changed_text_update, cades, later_signature_update, m7m, pki,
                                     signed_data, signed_pdf, signer_info, timestamp_response, timestamp_token, tsd,
                                     xades_enveloped)

CONTENT = b"%PDF-1.4\n% contratto di prova\n"


def checks(signature, name):
    return [c for c in signature.checks if c.name == name]


def status(signature, name):
    found = checks(signature, name)
    assert found, f"no check {name}: {[c.name for c in signature.checks]}"
    return found[0].status


# --------------------------------------------------------------------------- #
# CAdES
# --------------------------------------------------------------------------- #

def test_attached_p7m_content_signer_and_certificate_facts():
    report = read_signed_bytes(cades(CONTENT), "contratto.pdf.p7m")
    assert report.intact is True and report.content == CONTENT
    assert report.content_name == "contratto.pdf" and report.content_kind == "PDF"
    signature = report.signatures[0]
    assert signature.form == "CAdES-BES"
    assert status(signature, "content digest") == OK and status(signature, "signature value") == OK
    assert status(signature, "signing-certificate attribute") == OK
    assert status(signature, "certificate valid at signing time") == OK
    cert = signature.cert
    assert cert.common_name == "ROSSI MARIO" and cert.fiscal_code == CF and cert.fiscal_code_valid
    assert cert.organisation == "Studio Legale Rossi" and cert.organisation_id == "VATIT-01234567890"
    assert cert.issuer_cn == "Test Qualified CA" and cert.qualified and cert.qscd
    assert "non-repudiation" in cert.key_usage and any("electronic signature" in q for q in cert.qc_statements)
    assert signature.signing_time == NOW and "not a trusted time" in signature.signing_time_source
    assert [c.common_name for c in signature.chain] == ["ROSSI MARIO", "Test Qualified CA", "Test Root CA"]
    text = describe_report(report)
    assert "not checked against the EU trusted lists" in text and "Revocation (CRL / OCSP) not checked" in text
    assert CF not in text and CF[:6] + "*" * 10 in text                 # the fiscal code masked by default
    assert CF in describe_report(report, show_identifiers=True)


def test_tampered_content_signature_and_certificate_are_detected():
    blob = cades(CONTENT)
    altered = blob.replace(b"contratto di prova", b"contratto DI prova")
    report = read_signed_bytes(altered, "contratto.pdf.p7m")
    assert report.intact is False and status(report.signatures[0], "content digest") == FAILED
    assert "ALTERED" in describe_report(report)
    # the signature value itself flipped
    info = signer_info(pki()["signer"], CONTENT)
    value = info[-40:]
    flipped = signed_data(CONTENT, [info[:-40] + bytes([value[0] ^ 1]) + value[1:]], [pki()["signer"], pki()["ca"]])
    assert status(read_signed_bytes(flipped, "a.p7m").signatures[0], "signature value") == FAILED
    # a substituted certificate: same key and serial, another name; the signature verifies, the ESS reference does not
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes

    signer, ca = pki()["signer"], pki()["ca"]
    fake = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "VERDI LUCA")]))
            .issuer_name(ca.cert.subject).public_key(signer.key.public_key()).serial_number(signer.cert.serial_number)
            .not_valid_before(signer.cert.not_valid_before_utc).not_valid_after(signer.cert.not_valid_after_utc)
            .sign(ca.key, hashes.SHA256()))
    substituted = signed_data(CONTENT, [signer_info(signer, CONTENT)], [type(signer)(signer.key, fake), ca])
    signature = read_signed_bytes(substituted, "a.p7m").signatures[0]
    assert signature.cert.common_name == "VERDI LUCA" and status(signature, "signature value") == OK
    assert status(signature, "signing-certificate attribute") == FAILED


def test_detached_p7s_needs_its_content_and_detects_a_changed_file(tmp_path):
    blob = cades(CONTENT, detached=True)
    missing = read_signed_bytes(blob, "contratto.pdf.p7s")
    assert missing.intact is None and status(missing.signatures[0], "content digest") == NOT_CHECKED
    assert read_signed_bytes(blob, "contratto.pdf.p7s", CONTENT, "contratto.pdf").intact is True
    assert read_signed_bytes(blob, "contratto.pdf.p7s", CONTENT + b"x", "contratto.pdf").intact is False
    # the file next to the .p7s with the same name is used
    (tmp_path / "contratto.pdf").write_bytes(CONTENT)
    (tmp_path / "contratto.pdf.p7s").write_bytes(blob)
    assert read_signed_file(tmp_path / "contratto.pdf.p7s").intact is True


def test_nested_p7m_reports_every_level_and_the_inner_content():
    inner = cades(CONTENT)
    outer = cades(inner, party=pki()["second"])
    report = read_signed_bytes(outer, "contratto.pdf.p7m.p7m")
    assert report.layers == 2 and report.content == CONTENT and report.content_name == "contratto.pdf"
    names = [(s.label, s.cert.common_name) for s in report.signatures]
    assert names == [("Signature 1 of level 1", "BIANCHI ANNA"), ("Signature 1 of level 2", "ROSSI MARIO")]
    assert report.intact is True


def test_two_signers_on_one_level_and_base64_or_pem_p7m():
    blob = cades(CONTENT, extra_signers=[pki()["second"]])
    report = read_signed_bytes(blob, "a.pdf.p7m")
    assert len(report.signatures) == 2 and report.intact is True
    encoded = base64.encodebytes(blob)
    assert read_signed_bytes(encoded, "a.pdf.p7m").intact is True
    pem = b"-----BEGIN PKCS7-----\n" + encoded + b"-----END PKCS7-----\n"
    assert read_signed_bytes(pem, "a.pdf.p7m").content == CONTENT


def test_ber_indefinite_lengths_and_chunked_content_are_read():
    blob = cades(CONTENT)
    root = asn1.parse(blob)
    signed = root[1][0]
    encap = signed[2]
    chunks = b"".join(asn1.octet_string(CONTENT[i:i + 8]) for i in range(0, len(CONTENT), 8))
    ber_encap = b"\x30\x80" + encap[0].raw + b"\xa0\x80" + b"\x24\x80" + chunks + b"\x00\x00" * 3
    body = b"".join(child.raw if child is not encap else ber_encap for child in signed.children)
    ber = b"\x30\x80" + root[0].raw + b"\xa0\x80\x30\x80" + body + b"\x00\x00" * 3
    report = read_signed_bytes(ber, "a.pdf.p7m")
    assert report.content == CONTENT and report.intact is True


def test_signatures_made_by_cryptography_are_verified():
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.serialization import pkcs7

    signer = pki()["signer"]
    builder = pkcs7.PKCS7SignatureBuilder().set_data(CONTENT).add_signer(signer.cert, signer.key, hashes.SHA256())
    attached = builder.sign(serialization.Encoding.DER, [pkcs7.PKCS7Options.Binary])
    detached = builder.sign(serialization.Encoding.DER, [pkcs7.PKCS7Options.Binary,
                                                         pkcs7.PKCS7Options.DetachedSignature])
    report = read_signed_bytes(attached, "x.pdf.p7m")
    assert report.intact is True and report.signatures[0].cert.fiscal_code == CF
    assert report.signatures[0].form == "CMS / PKCS#7"                   # no ESS attribute: not CAdES-BES
    assert read_signed_bytes(detached, "x.pdf.p7s", CONTENT, "x.pdf").intact is True
    assert read_signed_bytes(detached, "x.pdf.p7s", CONTENT[:-1], "x.pdf").intact is False


@pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl not installed")
def test_cades_made_by_openssl_is_verified(tmp_path):
    from cryptography.hazmat.primitives import serialization

    signer = pki()["signer"]
    (tmp_path / "cert.pem").write_bytes(signer.cert.public_bytes(serialization.Encoding.PEM))
    (tmp_path / "key.pem").write_bytes(signer.key.private_bytes(serialization.Encoding.PEM,
                                                                serialization.PrivateFormat.PKCS8,
                                                                serialization.NoEncryption()))
    (tmp_path / "doc.pdf").write_bytes(CONTENT)
    command = ["openssl", "cms", "-sign", "-binary", "-nodetach", "-cades", "-md", "sha256", "-in",
               str(tmp_path / "doc.pdf"), "-signer", str(tmp_path / "cert.pem"), "-inkey", str(tmp_path / "key.pem"),
               "-outform", "DER", "-out", str(tmp_path / "doc.pdf.p7m")]
    if subprocess.run(command, capture_output=True, timeout=60).returncode != 0:
        pytest.skip("this openssl cannot write CAdES")
    report = read_signed_file(tmp_path / "doc.pdf.p7m")
    assert report.intact is True and report.content == CONTENT
    assert status(report.signatures[0], "signing-certificate attribute") == OK


# --------------------------------------------------------------------------- #
# Time-stamps
# --------------------------------------------------------------------------- #

def _trust_ca():
    from engine.formats.signatures.certs import TrustList

    return TrustList("test", [(pki()["ca"].cert, "Test Qualified CA")])


def test_signature_timestamp_gives_the_trusted_signing_moment():
    report = read_signed_bytes(cades(CONTENT, timestamp=True), "a.pdf.p7m", trust=_trust_ca())
    signature = report.signatures[0]
    assert signature.form == "CAdES-T" and report.intact is True
    stamp = signature.timestamps[0]
    assert stamp.gen_time == NOW + timedelta(minutes=2) and "Test TSA" in stamp.tsa
    assert status(stamp, "time-stamp imprint") == OK and status(stamp, "TSA signature value") == OK
    validity = checks(signature, "certificate valid at signing time")[0]
    assert "trusted time-stamp" in validity.detail and signature.moment_trusted


def test_tsr_with_and_without_the_stamped_file_and_a_wrong_file(tmp_path):
    response = timestamp_response(timestamp_token(CONTENT))
    alone = read_signed_bytes(response, "doc.pdf.tsr")
    assert alone.timestamps[0].gen_time == NOW and alone.intact is None
    assert "Response status: granted" in alone.details
    assert read_signed_bytes(response, "doc.pdf.tsr", CONTENT).intact is True
    assert read_signed_bytes(response, "doc.pdf.tsr", b"another file").intact is False
    (tmp_path / "doc.pdf").write_bytes(CONTENT)
    (tmp_path / "doc.pdf.tsr").write_bytes(response)
    assert read_signed_file(tmp_path / "doc.pdf.tsr").intact is True


def test_tsd_holds_the_content_and_its_p7m_is_verified():
    report = read_signed_bytes(tsd(cades(CONTENT), "contratto.pdf.p7m"), "contratto.tsd")
    assert "time-stamped data (.tsd) holding a signed file" in report.kind
    assert report.content == CONTENT and report.signatures[0].cert.common_name == "ROSSI MARIO"
    assert report.timestamps[0].intact is True and report.intact is True
    plain = read_signed_bytes(tsd(b"just text"), "note.txt.tsd")
    assert plain.content == b"just text" and plain.content_name == "note.txt" and plain.intact is True


def test_tsd_with_changed_content_is_detected():
    blob = tsd(b"original text")
    report = read_signed_bytes(blob.replace(b"original text", b"modified text"), "note.txt.tsd")
    assert report.timestamps[0].intact is False and report.intact is False


def test_m7m_signed_file_and_timestamp():
    report = read_signed_bytes(m7m(cades(CONTENT)), "atto.m7m")
    assert report.kind.startswith("M7M") and report.content == CONTENT
    assert report.signatures[0].intact is True and report.timestamps[0].intact is True
    stamp_of_other_file = m7m(cades(CONTENT)).split(b"--M7MBOUNDARY")
    swapped = b"--M7MBOUNDARY".join([stamp_of_other_file[0], m7m(cades(b"other")).split(b"--M7MBOUNDARY")[1],
                                     *stamp_of_other_file[2:]])
    report = read_signed_bytes(swapped, "atto.m7m")
    assert report.signatures[0].intact is True and report.timestamps[0].intact is False


# --------------------------------------------------------------------------- #
# PAdES
# --------------------------------------------------------------------------- #

def test_signed_pdf_covers_the_whole_file():
    report = read_signed_bytes(signed_pdf(), "contratto.pdf")
    signature = report.signatures[0]
    assert report.intact is True and signature.form == "PAdES-B-B (ETSI.CAdES.detached)"
    assert "the whole file" in signature.extra["Coverage"] and signature.label.endswith("(field 'Firma1')")
    assert signature.extra["Reason"] == "Approvazione del contratto" and signature.extra["Location"] == "Roma"
    assert signature.signing_time == datetime(2026, 10, 1, 9, 30, tzinfo=timezone.utc)
    assert not checks(signature, "changes after signing")


def test_pdf_changed_after_signing_is_flagged_with_what_changed():
    report = read_signed_bytes(changed_text_update(signed_pdf()), "contratto.pdf")
    signature = report.signatures[0]
    assert signature.intact is True                                     # the signed revision is intact
    change = checks(signature, "changes after signing")[0]
    assert change.status == WARNING and "MODIFIED" in change.detail and "page(s) 1" in change.detail
    assert "ATTENTION: the file was changed after" in describe_report(report)


def test_a_later_signature_is_a_normal_incremental_update():
    report = read_signed_bytes(later_signature_update(signed_pdf()), "contratto.pdf")
    first, second = report.signatures
    assert report.intact is True and second.cert.common_name == "BIANCHI ANNA"
    assert checks(first, "changes after signing")[0].status == OK and "the whole file" in second.extra["Coverage"]


def test_bytes_changed_inside_the_signed_range_break_the_signature():
    pdf = signed_pdf()
    tampered = pdf.replace(b"Contratto di prestazione", b"Contratto di PRESTAZIONE")
    report = read_signed_bytes(tampered, "contratto.pdf")
    assert report.intact is False and status(report.signatures[0], "content digest") == FAILED


def test_document_timestamp_and_sha1_subfilter():
    stamped = read_signed_bytes(signed_pdf(doc_timestamp=True), "c.pdf")
    assert not stamped.signatures and stamped.timestamps[0].intact is True
    assert stamped.timestamps[0].label == "document time-stamp 1"
    old = read_signed_bytes(signed_pdf(sub_filter="adbe.pkcs7.sha1"), "c.pdf")
    assert old.intact is True and status(old.signatures[0], "SHA-1 of the byte ranges") == OK


def test_unsigned_pdf_and_p7m_holding_a_signed_pdf():
    plain = read_signed_bytes(b"%PDF-1.4\n1 0 obj << >> endobj\n%%EOF", "plain.pdf")
    assert plain.kind == "PDF without digital signatures" and not plain.signatures
    double = read_signed_bytes(cades(signed_pdf()), "contratto.pdf.p7m")
    assert any("1 PDF signature(s) of its own" in line for line in double.details)


# --------------------------------------------------------------------------- #
# XAdES
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("exclusive", [True, False])
def test_xades_enveloped_signature_is_verified(exclusive):
    party = pki()["signer"] if exclusive else pki()["second"]             # RSA, then ECDSA (r || s values)
    report = read_signed_bytes(xades_enveloped(party=party, exclusive=exclusive), "IT01234567890_00001.xml")
    signature = report.signatures[0]
    assert report.intact is True and signature.form == "XAdES-BES"
    assert status(signature, "signature value") == OK and status(signature, "signing-certificate property") == OK
    assert signature.signing_time == datetime(2026, 10, 1, 9, 30, tzinfo=timezone.utc)
    assert b"<Importo" in report.content and b"Signature" not in report.content


def test_xades_timestamp_and_tampering():
    data = xades_enveloped(timestamp=True)
    report = read_signed_bytes(data, "fattura.xml")
    assert report.signatures[0].form == "XAdES-T" and report.signatures[0].timestamps[0].intact is True
    changed = read_signed_bytes(data.replace(b"100.00", b"900.00"), "fattura.xml")
    reference = checks(changed.signatures[0], "reference 1 (data, URI '')")[0]
    assert changed.intact is False and reference.status == FAILED and "CHANGED" in reference.detail
    later = read_signed_bytes(data.replace(b"2026-10-01T11:30:00", b"2026-09-01T11:30:00"), "fattura.xml")
    assert later.intact is False                                          # the signed properties are covered too


def test_xml_references_that_cannot_be_verified_are_said_so():
    data = xades_enveloped().replace(b'URI=""', b'URI="allegato.pdf"', 1)
    report = read_signed_bytes(data, "fattura.xml")
    reference = report.signatures[0].checks[0]
    assert reference.status == NOT_CHECKED and "external file 'allegato.pdf' not given" in reference.detail
    xslt = xades_enveloped().replace(b"http://www.w3.org/2000/09/xmldsig#enveloped-signature",
                                     b"http://www.w3.org/TR/1999/REC-xslt-19991116", 1)
    reference = read_signed_bytes(xslt, "fattura.xml").signatures[0].checks[0]
    assert reference.status == NOT_CHECKED and "transform http://www.w3.org/TR/1999/REC-xslt-19991116" in reference.detail


def test_xml_with_entity_declarations_is_refused():
    hostile = (b'<?xml version="1.0"?><!DOCTYPE a [<!ENTITY x "y">]><a xmlns:ds="http://www.w3.org/2000/09/xmldsig#">'
               b"<ds:Signature/>&x;</a>")
    with pytest.raises(ValueError):
        read_signed_bytes(hostile, "evil.xml")


# --------------------------------------------------------------------------- #
# Certificates, trust list, revocation, robustness
# --------------------------------------------------------------------------- #

def test_validity_at_signing_time_uses_the_claimed_time():
    report = read_signed_bytes(cades(CONTENT, signing_time=NOW - timedelta(days=3000)), "a.p7m")
    check = checks(report.signatures[0], "certificate valid at signing time")[0]
    assert check.status == FAILED and "before the certificate was issued" in check.detail


def test_local_trust_list_pem_and_eu_trusted_list_xml(tmp_path):
    from cryptography.hazmat.primitives import serialization

    from engine.formats.signatures.certs import load_trust_list

    pem = tmp_path / "trust.pem"
    pem.write_bytes(pki()["root"].cert.public_bytes(serialization.Encoding.PEM))
    report = read_signed_bytes(cades(CONTENT), "a.p7m", trust=load_trust_list(str(pem)))
    trust = checks(report.signatures[0], "trust")[0]
    assert trust.status == OK and "anchored in the local trust list" in trust.detail
    ca_der = base64.b64encode(pki()["ca"].der).decode()
    tsl = tmp_path / "IT_TSL.xml"
    tsl.write_text('<?xml version="1.0"?><TrustServiceStatusList xmlns="http://uri.etsi.org/02231/v2#">'
                   "<TrustServiceProviderList><TrustServiceProvider><TSPServices><TSPService><ServiceInformation>"
                   "<ServiceTypeIdentifier>http://uri.etsi.org/TrstSvc/Svctype/CA/QC</ServiceTypeIdentifier>"
                   "<ServiceName><Name>Test Qualified CA</Name></ServiceName><ServiceDigitalIdentity><DigitalId>"
                   f"<X509Certificate>{ca_der}</X509Certificate></DigitalId></ServiceDigitalIdentity>"
                   "<ServiceStatus>http://uri.etsi.org/TrstSvc/TrustedList/Svcstatus/granted</ServiceStatus>"
                   "</ServiceInformation></TSPService></TSPServices></TrustServiceProvider></TrustServiceProviderList>"
                   "</TrustServiceStatusList>")
    trust = checks(read_signed_bytes(cades(CONTENT), "a.p7m", trust=load_trust_list(str(tsl))).signatures[0],
                   "trust")[0]
    assert trust.status == OK and "CA/QC, granted" in trust.detail and "not verified" in trust.detail
    other = read_signed_bytes(cades(CONTENT), "a.p7m", trust=load_trust_list(str(tmp_path / "trust.pem")))
    assert other.signatures[0].intact is True


def _ocsp_answer(cert, issuer, issuer_key, revoked_at=None):
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.x509 import ocsp

    builder = ocsp.OCSPResponseBuilder().add_response(
        cert=cert, issuer=issuer, algorithm=hashes.SHA1(),
        cert_status=ocsp.OCSPCertStatus.REVOKED if revoked_at else ocsp.OCSPCertStatus.GOOD,
        this_update=NOW, next_update=NOW + timedelta(days=1), revocation_time=revoked_at,
        revocation_reason=None).responder_id(ocsp.OCSPResponderEncoding.HASH, issuer)
    return builder.sign(issuer_key, hashes.SHA256()).public_bytes(serialization.Encoding.DER)


def test_revocation_only_through_the_given_fetcher_ocsp_good_revoked_and_crl():
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization

    from engine.formats.signatures.revocation import check_report

    keys = pki()
    calls = []

    def good(url, body, content_type):
        calls.append(url)
        return _ocsp_answer(keys["signer"].cert, keys["ca"].cert, keys["ca"].key)

    report = read_signed_bytes(cades(CONTENT), "a.p7m")
    assert not report.revocation_checked
    check_report(report, good)
    assert calls == ["http://ocsp.test/"] and status(report.signatures[0], "revocation") == OK
    assert "Revocation (CRL / OCSP) not checked" not in describe_report(report)

    revoked = read_signed_bytes(cades(CONTENT, timestamp=True), "a.p7m", trust=_trust_ca())
    check_report(revoked, lambda u, b, t: _ocsp_answer(keys["signer"].cert, keys["ca"].cert, keys["ca"].key,
                                                         NOW + timedelta(days=5)))
    check = checks(revoked.signatures[0], "revocation")[0]
    assert check.status == WARNING and "after the trusted signing time" in check.detail

    def crl_only(url, body, content_type):
        if body is not None:
            raise OSError("OCSP down")
        crl = (x509.CertificateRevocationListBuilder().issuer_name(keys["ca"].cert.subject).last_update(NOW)
               .next_update(NOW + timedelta(days=7))
               .add_revoked_certificate(x509.RevokedCertificateBuilder().serial_number(keys["signer"].cert.serial_number)
                                        .revocation_date(NOW - timedelta(days=1)).build())
               .sign(keys["ca"].key, hashes.SHA256()))
        return crl.public_bytes(serialization.Encoding.DER)

    by_crl = read_signed_bytes(cades(CONTENT), "a.p7m")
    check_report(by_crl, crl_only)
    check = checks(by_crl.signatures[0], "revocation")[0]
    assert check.status == FAILED and "REVOKED" in check.detail and "CRL http://crl.test/ca.crl" in check.detail
    forged = read_signed_bytes(cades(CONTENT), "a.p7m")
    check_report(forged, lambda u, b, t: _ocsp_answer(keys["signer"].cert, keys["ca"].cert, keys["tsa"].key))
    assert status(forged.signatures[0], "revocation") == NOT_CHECKED     # an answer not signed by the CA is ignored


@pytest.mark.parametrize("data", [b"", b"\x30", b"\x30\x84\xff\xff\xff\xff", b"\x30\x80" * 200, b"\x04\x80\x00\x00",
                                  b"not a signature at all"])
def test_hostile_or_broken_asn1_is_refused_cleanly(data):
    with pytest.raises(ValueError):
        read_signed_bytes(data, "broken.p7m")
