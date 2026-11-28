"""
Signed samples built in the tests (no real certificates, no network): a small PKI made with `cryptography` (root,
qualified CA, an Italian signer with fiscal code and QC statements, a time-stamp authority, a PEC provider) and the
builders of CAdES .p7m / .p7s, RFC 3161 tokens / responses, RFC 5544 .tsd, .m7m, signed PDFs (with incremental
updates), XAdES XML, PEC messages and receipts.
"""

from __future__ import annotations

import base64
import copy
import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from xml.sax.saxutils import escape

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from engine.formats.signatures import asn1
from engine.formats.signatures.certs import ODD

NOW = datetime(2026, 10, 1, 9, 30, tzinfo=timezone.utc)
SHA256 = "2.16.840.1.101.3.4.2.1"
DATA = "1.2.840.113549.1.7.1"
SIGNED_DATA = "1.2.840.113549.1.7.2"
TST_INFO = "1.2.840.113549.1.9.16.1.4"


def fiscal_code(first15: str) -> str:
    total = sum(ODD[c] if i % 2 == 0 else (int(c) if c.isdigit() else ord(c) - 65) for i, c in enumerate(first15))
    return first15 + chr(65 + total % 26)


CF = fiscal_code("RSSMRA80A01H501")


@dataclass
class Party:
    key: object
    cert: x509.Certificate

    @property
    def der(self) -> bytes:
        return self.cert.public_bytes(serialization.Encoding.DER)


def _name(cn: str, **extra) -> x509.Name:
    attributes = [x509.NameAttribute(NameOID.COUNTRY_NAME, "IT")]
    for oid, value in extra.items():
        attributes.append(x509.NameAttribute(getattr(NameOID, oid) if hasattr(NameOID, oid) else
                                             x509.ObjectIdentifier(oid), value))
    attributes.append(x509.NameAttribute(NameOID.COMMON_NAME, cn))
    return x509.Name(attributes)


def qc_statements_der(kind: str = "0.4.0.1862.1.6.1") -> bytes:
    return asn1.seq(asn1.seq(asn1.oid("0.4.0.1862.1.1")), asn1.seq(asn1.oid("0.4.0.1862.1.4")),
                    asn1.seq(asn1.oid("0.4.0.1862.1.6"), asn1.seq(asn1.oid(kind))))


def _cert(subject: x509.Name, key, issuer: Party | None, ca: bool, days=(-3650, 3650), extensions=()) -> x509.Certificate:
    builder = (x509.CertificateBuilder().subject_name(subject)
               .issuer_name(issuer.cert.subject if issuer else subject).public_key(key.public_key())
               .serial_number(x509.random_serial_number())
               .not_valid_before(NOW + timedelta(days=days[0])).not_valid_after(NOW + timedelta(days=days[1]))
               .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
               .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False))
    for extension, critical in extensions:
        builder = builder.add_extension(extension, critical=critical)
    signing_key = issuer.key if issuer else key
    return builder.sign(signing_key, hashes.SHA256())


def _usage(**flags) -> x509.KeyUsage:
    names = ("digital_signature", "content_commitment", "key_encipherment", "data_encipherment", "key_agreement",
             "key_cert_sign", "crl_sign", "encipher_only", "decipher_only")
    return x509.KeyUsage(**{name: flags.get(name, False) for name in names})


@lru_cache(maxsize=1)
def pki() -> dict[str, Party]:
    root_key = ec.generate_private_key(ec.SECP256R1())
    root = Party(root_key, _cert(_name("Test Root CA", ORGANIZATION_NAME="Test Trust Services"), root_key, None, True,
                                 extensions=[(_usage(key_cert_sign=True, crl_sign=True), True)]))
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca = Party(ca_key, _cert(_name("Test Qualified CA", ORGANIZATION_NAME="Test Trust Services"), ca_key, root, True,
                             extensions=[(_usage(key_cert_sign=True, crl_sign=True), True)]))
    signer_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    signer_name = _name("ROSSI MARIO", SURNAME="ROSSI", GIVEN_NAME="MARIO", SERIAL_NUMBER=f"TINIT-{CF}",
                        ORGANIZATION_NAME="Studio Legale Rossi", **{"2.5.4.97": "VATIT-01234567890"})
    signer = Party(signer_key, _cert(signer_name, signer_key, ca, False, days=(-365, 730), extensions=[
        (_usage(content_commitment=True), True),
        (x509.UnrecognizedExtension(x509.ObjectIdentifier("1.3.6.1.5.5.7.1.3"), qc_statements_der()), False),
        (x509.CertificatePolicies([x509.PolicyInformation(x509.ObjectIdentifier("0.4.0.194112.1.2"), None)]), False),
        (x509.AuthorityInformationAccess([x509.AccessDescription(
            x509.oid.AuthorityInformationAccessOID.OCSP, x509.UniformResourceIdentifier("http://ocsp.test/"))]), False),
        (x509.CRLDistributionPoints([x509.DistributionPoint([x509.UniformResourceIdentifier("http://crl.test/ca.crl")],
                                                            None, None, None)]), False),
    ]))
    tsa_key = ec.generate_private_key(ec.SECP256R1())
    tsa = Party(tsa_key, _cert(_name("Test TSA", ORGANIZATION_NAME="Test Trust Services"), tsa_key, ca, False,
                               extensions=[(_usage(digital_signature=True), True),
                                           (x509.ExtendedKeyUsage([ExtendedKeyUsageOID.TIME_STAMPING]), True)]))
    pec_key = ec.generate_private_key(ec.SECP256R1())
    pec = Party(pec_key, _cert(_name("Gestore PEC di prova", ORGANIZATION_NAME="PEC Provider Test"), pec_key, ca,
                               False, extensions=[(_usage(digital_signature=True), True)]))
    second_key = ec.generate_private_key(ec.SECP256R1())
    second = Party(second_key, _cert(_name("BIANCHI ANNA", SERIAL_NUMBER="TINIT-" + fiscal_code("BNCNNA85M41F205")),
                                     second_key, ca, False, days=(-100, 700),
                                     extensions=[(_usage(content_commitment=True), True)]))
    return {"root": root, "ca": ca, "signer": signer, "tsa": tsa, "pec": pec, "second": second}


# ---------------------------------------------------------------------------
# CMS
# ---------------------------------------------------------------------------

def _attribute(oid: str, *values: bytes) -> bytes:
    return asn1.seq(asn1.oid(oid), asn1.set_of(*values))


def _sign(party: Party, data: bytes) -> tuple[bytes, bytes]:
    """(signature, AlgorithmIdentifier)."""
    if isinstance(party.key, rsa.RSAPrivateKey):
        return party.key.sign(data, padding.PKCS1v15(), hashes.SHA256()), asn1.algorithm("1.2.840.113549.1.1.11")
    return party.key.sign(data, ec.ECDSA(hashes.SHA256())), asn1.algorithm("1.2.840.10045.4.3.2", None)


def signer_info(party: Party, content: bytes, content_type: str = DATA, signing_time: datetime | None = NOW,
                ess: bool = True, unsigned: list[bytes] | None = None, digest_override: bytes | None = None) -> bytes:
    attributes = [_attribute("1.2.840.113549.1.9.3", asn1.oid(content_type)),
                  _attribute("1.2.840.113549.1.9.4", asn1.octet_string(digest_override or
                                                                       hashlib.sha256(content).digest()))]
    if signing_time:
        attributes.append(_attribute("1.2.840.113549.1.9.5", asn1.utc_time(signing_time)))
    if ess:
        ess_id = asn1.seq(asn1.octet_string(hashlib.sha256(party.der).digest()))     # sha256 = default: omitted
        attributes.append(_attribute("1.2.840.113549.1.9.16.2.47", asn1.seq(asn1.seq(ess_id))))
    signed_set = asn1.set_of(*attributes)
    signature, algorithm = _sign(party, signed_set)
    issuer_serial = asn1.seq(party.cert.issuer.public_bytes(), asn1.integer(party.cert.serial_number))
    parts = [asn1.integer(1), issuer_serial, asn1.algorithm(SHA256), b"\xa0" + signed_set[1:], algorithm,
             asn1.octet_string(signature)]
    if unsigned:
        parts.append(asn1.encode(0xA1, b"".join(unsigned)))
    return asn1.seq(*parts)


def signed_data(content: bytes, signers: list[bytes], certs: list[Party], detached: bool = False,
                content_type: str = DATA) -> bytes:
    encap = asn1.seq(asn1.oid(content_type), *([] if detached else [asn1.explicit(0, asn1.octet_string(content))]))
    body = asn1.seq(asn1.integer(1 if content_type == DATA else 3), asn1.set_of(asn1.algorithm(SHA256)), encap,
                    asn1.encode(0xA0, b"".join(p.der for p in certs)), asn1.set_of(*signers))
    return asn1.seq(asn1.oid(SIGNED_DATA), asn1.explicit(0, body))


def signature_value(signer_info_der: bytes) -> bytes:
    node = asn1.parse(signer_info_der)
    return next(child for child in node.children if child.is_(asn1.UNIVERSAL, asn1.OCTET_STRING)).octets()


def cades(content: bytes, party: Party | None = None, detached: bool = False, timestamp: bool = False,
          signing_time: datetime | None = NOW, extra_signers: list[Party] = (), ess: bool = True) -> bytes:
    keys = pki()
    party = party or keys["signer"]
    infos = []
    for who in [party, *extra_signers]:
        info = signer_info(who, content, signing_time=signing_time, ess=ess)
        if timestamp:
            token = timestamp_token(signature_value(info), NOW + timedelta(minutes=2))
            info = signer_info(who, content, signing_time=signing_time, ess=ess,
                               unsigned=[_attribute("1.2.840.113549.1.9.16.2.14", token)])
            # the signature of an RSA PKCS#1 v1.5 / ECDSA signer: re-signing changes ECDSA values, so stamp again
            token = timestamp_token(signature_value(info), NOW + timedelta(minutes=2))
            info = _replace_unsigned(info, [_attribute("1.2.840.113549.1.9.16.2.14", token)])
        infos.append(info)
    certs = list({id(p): p for p in [party, *extra_signers, keys["ca"], keys["root"]]}.values())
    return signed_data(content, infos, certs, detached)


def _replace_unsigned(info: bytes, unsigned: list[bytes]) -> bytes:
    node = asn1.parse(info)
    kept = [child.raw for child in node.children if not child.is_context(1)]
    return asn1.seq(*kept, asn1.encode(0xA1, b"".join(unsigned)))


def timestamp_token(stamped: bytes, gen_time: datetime = NOW, serial: int = 4242, hashed: bytes | None = None) -> bytes:
    keys = pki()
    tsa_name = keys["tsa"].cert.subject.public_bytes()
    tst = asn1.seq(asn1.integer(1), asn1.oid("1.3.6.1.4.1.99999.1"),
                   asn1.seq(asn1.algorithm(SHA256), asn1.octet_string(hashed or hashlib.sha256(stamped).digest())),
                   asn1.integer(serial), asn1.generalized_time(gen_time),
                   asn1.explicit(0, asn1.explicit(4, tsa_name)))
    info = signer_info(keys["tsa"], tst, TST_INFO, signing_time=None)
    return signed_data(tst, [info], [keys["tsa"], keys["ca"]], content_type=TST_INFO)


def timestamp_response(token: bytes) -> bytes:
    return asn1.seq(asn1.seq(asn1.integer(0)), token)


def tsd(content: bytes, file_name: str = "") -> bytes:
    token = timestamp_token(content)
    meta = [asn1.seq(asn1.boolean(False), asn1.utf8(file_name))] if file_name else []
    body = asn1.seq(asn1.integer(1), *meta, asn1.octet_string(content),
                    asn1.encode(0xA0, asn1.seq(token)))
    return asn1.seq(asn1.oid("1.2.840.113549.1.9.16.1.31"), asn1.explicit(0, body))


def m7m(p7m: bytes, name: str = "atto.pdf.p7m") -> bytes:
    token = timestamp_response(timestamp_token(p7m))
    boundary = "M7MBOUNDARY"

    def part(data: bytes, content_type: str, filename: str) -> str:
        encoded = base64.encodebytes(data).decode("ascii")
        return (f"--{boundary}\r\nContent-Type: {content_type}; name=\"{filename}\"\r\nContent-Transfer-Encoding: "
                f"base64\r\nContent-Disposition: attachment; filename=\"{filename}\"\r\n\r\n{encoded}\r\n")
    text = (f"MIME-Version: 1.0\r\nContent-Type: multipart/mixed; boundary=\"{boundary}\"\r\n\r\n" +
            part(p7m, "application/pkcs7-mime", name) + part(token, "application/timestamp-reply", name + ".tsr") +
            f"--{boundary}--\r\n")
    return text.encode("ascii")


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------

def _pdf(objects: dict[int, bytes], root: int = 1) -> bytes:
    out = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    offsets = {}
    for number in sorted(objects):
        offsets[number] = len(out)
        out += f"{number} 0 obj\n".encode() + objects[number] + b"\nendobj\n"
    xref = len(out)
    size = max(objects) + 1
    out += f"xref\n0 {size}\n0000000000 65535 f \n".encode()
    for number in range(1, size):
        out += f"{offsets.get(number, 0):010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {size} /Root {root} 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def _stream(text: bytes) -> bytes:
    return b"<< /Length " + str(len(text)).encode() + b" >>\nstream\n" + text + b"\nendstream"


PLACEHOLDER_RANGE = b"/ByteRange [0 0000000000 0000000000 0000000000]"
CONTENTS_HEX = 8192 * 2


def signed_pdf(page_text: str = "Contratto di prestazione d'opera", party: Party | None = None,
               sub_filter: str = "ETSI.CAdES.detached", doc_timestamp: bool = False) -> bytes:
    keys = pki()
    party = party or keys["signer"]
    kind = b"/DocTimeStamp" if doc_timestamp else b"/Sig"
    sub = b"/ETSI.RFC3161" if doc_timestamp else b"/" + sub_filter.encode()
    sig_dict = (b"<< /Type " + kind + b" /Filter /Adobe.PPKLite /SubFilter " + sub + b" " + PLACEHOLDER_RANGE +
                b" /Contents <" + b"0" * CONTENTS_HEX + b"> /M (D:20261001113000+02'00') /Name (Mario Rossi) "
                b"/Reason (Approvazione del contratto) /Location (Roma) >>")
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [4 0 R] /SigFlags 3 >> >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 5 0 R "
           b"/Resources << /Font << /F1 6 0 R >> >> /Annots [4 0 R] >>",
        4: b"<< /Type /Annot /Subtype /Widget /FT /Sig /T (Firma1) /V 7 0 R /Rect [0 0 0 0] /P 3 0 R /F 132 >>",
        5: _stream(f"BT /F1 12 Tf 20 100 Td ({page_text}) Tj ET".encode("latin-1")),
        6: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        7: sig_dict,
    }
    pdf = _pdf(objects)
    return fill_signature(pdf, party, sub_filter, doc_timestamp)


def fill_signature(pdf: bytes, party: Party, sub_filter: str = "ETSI.CAdES.detached", doc_timestamp: bool = False) -> bytes:
    start = pdf.rindex(b"/Contents <" + b"0" * 16) + len(b"/Contents ")
    end = start + CONTENTS_HEX + 2
    a, b, c, d = 0, start, end, len(pdf) - end
    byte_range = f"/ByteRange [{a} {b} {c} {d}]".encode()
    byte_range = byte_range.ljust(len(PLACEHOLDER_RANGE))
    pdf = pdf.replace(PLACEHOLDER_RANGE, byte_range, 1)
    covered = pdf[a:b] + pdf[c:c + d]
    if doc_timestamp:
        blob = timestamp_token(covered)
    elif sub_filter == "adbe.pkcs7.sha1":
        inner = hashlib.sha1(covered).digest()
        blob = signed_data(inner, [signer_info(party, inner)], [party, pki()["ca"]])
    else:
        blob = signed_data(covered, [signer_info(party, covered, signing_time=None)], [party, pki()["ca"],
                                                                                         pki()["root"]], detached=True)
    hex_value = blob.hex().encode().ljust(CONTENTS_HEX, b"0")
    return pdf[:start] + b"<" + hex_value + b">" + pdf[end:]


def incremental_update(pdf: bytes, objects: dict[int, bytes]) -> bytes:
    """An incremental update (new versions of objects) appended after the last %%EOF."""
    out = bytearray(pdf)
    offsets = {}
    for number in sorted(objects):
        offsets[number] = len(out)
        out += f"{number} 0 obj\n".encode() + objects[number] + b"\nendobj\n"
    previous = int(pdf[pdf.rindex(b"startxref") + 9:].split()[0])
    xref = len(out)
    out += b"xref\n"
    for number in sorted(objects):
        out += f"{number} 1\n{offsets[number]:010d} 00000 n \n".encode()
    size = max(max(objects) + 1, 8)
    out += f"trailer\n<< /Size {size} /Root 1 0 R /Prev {previous} >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def changed_text_update(pdf: bytes, text: str = "Contratto MODIFICATO dopo la firma") -> bytes:
    return incremental_update(pdf, {5: _stream(f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET".encode("latin-1"))})


def later_signature_update(pdf: bytes) -> bytes:
    """A second signature appended the normal way (new field, widget and signature dictionary)."""
    keys = pki()
    sig = (b"<< /Type /Sig /Filter /Adobe.PPKLite /SubFilter /ETSI.CAdES.detached " + PLACEHOLDER_RANGE +
           b" /Contents <" + b"0" * CONTENTS_HEX + b"> /M (D:20261002100000Z) /Name (Anna Bianchi) >>")
    updated = incremental_update(pdf, {
        1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [4 0 R 8 0 R] /SigFlags 3 >> >>",
        8: b"<< /Type /Annot /Subtype /Widget /FT /Sig /T (Firma2) /V 9 0 R /Rect [0 0 0 0] /P 3 0 R /F 132 >>",
        9: sig,
    })
    return fill_signature(updated, keys["second"])


# ---------------------------------------------------------------------------
# XAdES
# ---------------------------------------------------------------------------

DS = "http://www.w3.org/2000/09/xmldsig#"
XADES = "http://uri.etsi.org/01903/v1.3.2#"
EXC = "http://www.w3.org/2001/10/xml-exc-c14n#"
INC = "http://www.w3.org/TR/2001/REC-xml-c14n-20010315"


def xades_enveloped(document: bytes = b'<p:FatturaElettronica xmlns:p="urn:fattura" versione="FPR12">\n'
                                      b'  <Body><Importo valuta="EUR">100.00</Importo></Body>\n'
                                      b'</p:FatturaElettronica>',
                    party: Party | None = None, exclusive: bool = True, timestamp: bool = False) -> bytes:
    from lxml import etree

    keys = pki()
    party = party or keys["signer"]
    c14n = EXC if exclusive else INC
    root = etree.fromstring(document)
    E = lambda tag, parent=None, **attrs: (etree.SubElement(parent, f"{{{DS}}}{tag}", attrs)       # noqa: E731
                                           if parent is not None else etree.Element(f"{{{DS}}}{tag}", attrs,
                                                                                     nsmap={"ds": DS}))
    signature = E("Signature", Id="sig1")
    root.append(signature)
    signature.tail = "\n"
    info = E("SignedInfo", signature)
    E("CanonicalizationMethod", info, Algorithm=c14n)
    algorithm = ("http://www.w3.org/2001/04/xmldsig-more#rsa-sha256" if isinstance(party.key, rsa.RSAPrivateKey)
                 else "http://www.w3.org/2001/04/xmldsig-more#ecdsa-sha256")
    E("SignatureMethod", info, Algorithm=algorithm)
    ref = E("Reference", info, URI="")
    transforms = E("Transforms", ref)
    E("Transform", transforms, Algorithm=DS + "enveloped-signature")
    if exclusive:
        E("Transform", transforms, Algorithm=EXC)
    E("DigestMethod", ref, Algorithm="http://www.w3.org/2001/04/xmlenc#sha256")
    doc_digest = E("DigestValue", ref)
    prop_ref = E("Reference", info, URI="#sp1", Type="http://uri.etsi.org/01903#SignedProperties")
    prop_transforms = E("Transforms", prop_ref)
    E("Transform", prop_transforms, Algorithm=c14n)
    E("DigestMethod", prop_ref, Algorithm="http://www.w3.org/2001/04/xmlenc#sha256")
    prop_digest = E("DigestValue", prop_ref)
    value = E("SignatureValue", signature)
    key_info = E("KeyInfo", signature)
    x509_data = E("X509Data", key_info)
    E("X509Certificate", x509_data).text = base64.b64encode(party.der).decode()
    obj = E("Object", signature)
    qualifying = etree.SubElement(obj, f"{{{XADES}}}QualifyingProperties", Target="#sig1", nsmap={"xades": XADES})
    signed_props = etree.SubElement(qualifying, f"{{{XADES}}}SignedProperties", Id="sp1")
    ssp = etree.SubElement(signed_props, f"{{{XADES}}}SignedSignatureProperties")
    etree.SubElement(ssp, f"{{{XADES}}}SigningTime").text = "2026-10-01T11:30:00+02:00"
    cert_v2 = etree.SubElement(etree.SubElement(ssp, f"{{{XADES}}}SigningCertificateV2"), f"{{{XADES}}}Cert")
    cert_digest = etree.SubElement(cert_v2, f"{{{XADES}}}CertDigest")
    etree.SubElement(cert_digest, f"{{{DS}}}DigestMethod", Algorithm="http://www.w3.org/2001/04/xmlenc#sha256")
    etree.SubElement(cert_digest, f"{{{DS}}}DigestValue").text = base64.b64encode(
        hashlib.sha256(party.der).digest()).decode()
    # digests
    copy_root = copy.deepcopy(root)
    copy_sig = copy_root.find(f"{{{DS}}}Signature")
    tail = copy_sig.tail
    copy_root.remove(copy_sig)
    last = copy_root[-1] if len(copy_root) else None
    if last is not None:
        last.tail = (last.tail or "") + (tail or "")
    else:
        copy_root.text = (copy_root.text or "") + (tail or "")
    canonical_doc = etree.tostring(copy_root, method="c14n", exclusive=exclusive, with_comments=False)
    doc_digest.text = base64.b64encode(hashlib.sha256(canonical_doc).digest()).decode()
    canonical_props = etree.tostring(signed_props, method="c14n", exclusive=exclusive, with_comments=False)
    prop_digest.text = base64.b64encode(hashlib.sha256(canonical_props).digest()).decode()
    canonical_info = etree.tostring(info, method="c14n", exclusive=exclusive, with_comments=False)
    if isinstance(party.key, rsa.RSAPrivateKey):
        raw = party.key.sign(canonical_info, padding.PKCS1v15(), hashes.SHA256())
    else:
        r, s = decode_dss_signature(party.key.sign(canonical_info, ec.ECDSA(hashes.SHA256())))
        raw = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    value.text = base64.b64encode(raw).decode()
    if timestamp:
        unsigned = etree.SubElement(qualifying, f"{{{XADES}}}UnsignedProperties")
        usp = etree.SubElement(unsigned, f"{{{XADES}}}UnsignedSignatureProperties")
        stamp = etree.SubElement(usp, f"{{{XADES}}}SignatureTimeStamp")
        etree.SubElement(stamp, f"{{{DS}}}CanonicalizationMethod", Algorithm=EXC)
        stamped = etree.tostring(value, method="c14n", exclusive=True, with_comments=False)
        etree.SubElement(stamp, f"{{{XADES}}}EncapsulatedTimeStamp").text = base64.b64encode(
            timestamp_token(stamped, NOW + timedelta(minutes=3))).decode()
    return etree.tostring(root.getroottree(), xml_declaration=True, encoding="UTF-8")


# ---------------------------------------------------------------------------
# PEC
# ---------------------------------------------------------------------------

def daticert(kind: str, msgid: str, subject: str = "Ricorso per decreto ingiuntivo", sender="mario.rossi@pec.test",
             recipient="cancelleria.tribunale@civile.ptel.giustiziacert.it", day="01/10/2026", hour="11:31:05",
             delivery: str = "", error: str = "nessuno") -> bytes:
    consegna = f"<consegna>{delivery}</consegna>" if delivery else ""
    return (f'<?xml version="1.0" encoding="UTF-8"?>\r\n<postacert tipo="{kind}" errore="{error}">'
            f'<intestazione><mittente>{sender}</mittente><destinatari tipo="certificato">{recipient}</destinatari>'
            f'<risposte>{sender}</risposte><oggetto>{subject}</oggetto></intestazione>'
            f'<dati><gestore-emittente>PEC Provider Test</gestore-emittente><data zona="+0200"><giorno>{day}</giorno>'
            f'<ora>{hour}</ora></data><identificativo>opec-{abs(hash((kind, msgid))) % 10**8}@pec.test</identificativo>'
            f'<msgid>{escape(msgid)}</msgid><ricevuta tipo="completa"/>{consegna}</dati></postacert>').encode("utf-8")


def original_message(msgid: str = "<orig-1@pec.test>", attachment: bytes = b"%PDF-1.4 atto",
                     attachment_name: str = "atto.pdf.p7m") -> bytes:
    from email.message import EmailMessage

    message = EmailMessage()
    message["From"], message["To"] = "mario.rossi@pec.test", "cancelleria.tribunale@civile.ptel.giustiziacert.it"
    message["Subject"], message["Date"], message["Message-ID"] = ("Ricorso per decreto ingiuntivo",
                                                                  "Thu, 01 Oct 2026 11:31:00 +0200", msgid)
    message.set_content("Si deposita il ricorso.")
    message.add_attachment(attachment, maintype="application", subtype="pkcs7-mime", filename=attachment_name)
    return message.as_bytes(policy=message.policy.clone(linesep="\r\n"))


def pec_message(kind: str, msgid: str = "<orig-1@pec.test>", own_id: str = "<opec-1@pec.test>",
                include_original: bool = True, tamper: bool = False, attachment: bytes = b"%PDF-1.4 atto",
                subject_prefix: str = "", extra_xml: tuple[str, bytes] | None = None, delivery: str = "") -> bytes:
    """A PEC message of the provider: transport envelope (posta-certificata) or a receipt, S/MIME signed."""
    keys = pki()
    receipt = kind != "posta-certificata"
    prefix = subject_prefix or {"posta-certificata": "POSTA CERTIFICATA", "accettazione": "ACCETTAZIONE",
                                "avvenuta-consegna": "CONSEGNA", "errore-consegna": "AVVISO DI MANCATA CONSEGNA",
                                "non-accettazione": "AVVISO DI NON ACCETTAZIONE"}.get(kind, kind.upper())
    mix = "MIXBOUNDARY"
    parts = [f"--{mix}\r\nContent-Type: text/plain; charset=UTF-8\r\n\r\nMessaggio di {kind}\r\n"]
    parts.append(f"--{mix}\r\nContent-Type: application/xml; name=\"daticert.xml\"\r\nContent-Disposition: attachment; "
                 f"filename=\"daticert.xml\"\r\n\r\n" + daticert(kind, msgid, delivery=delivery).decode() + "\r\n")
    if include_original:
        original = original_message(msgid, attachment).decode("utf-8")
        parts.append(f"--{mix}\r\nContent-Type: message/rfc822; name=\"postacert.eml\"\r\nContent-Disposition: "
                     f"attachment; filename=\"postacert.eml\"\r\n\r\n{original}\r\n")
    if extra_xml:
        parts.append(f"--{mix}\r\nContent-Type: application/xml; name=\"{extra_xml[0]}\"\r\nContent-Disposition: "
                     f"attachment; filename=\"{extra_xml[0]}\"\r\n\r\n{extra_xml[1].decode()}\r\n")
    body = (f"Content-Type: multipart/mixed; boundary=\"{mix}\"\r\n\r\n" + "".join(parts) + f"--{mix}--").encode()
    blob = signed_data(body, [signer_info(keys["pec"], body)], [keys["pec"], keys["ca"]], detached=True)
    if tamper:
        body = body.replace(b"Messaggio di", b"Messaggio DI")
    sig = base64.encodebytes(blob).decode("ascii")
    headers = (f"From: \"Per conto di: mario.rossi@pec.test\" <posta-certificata@pec.test>\r\n"
               f"To: cancelleria.tribunale@civile.ptel.giustiziacert.it\r\n"
               f"Subject: {prefix}: Ricorso per decreto ingiuntivo\r\nDate: Thu, 01 Oct 2026 11:31:06 +0200\r\n"
               f"Message-ID: {own_id}\r\nMIME-Version: 1.0\r\n"
               + (f"X-Ricevuta: {kind}\r\nX-Riferimento-Message-ID: {msgid}\r\n" if receipt else
                  "X-Trasporto: posta-certificata\r\nX-Riferimento-Message-ID: " + msgid + "\r\n")
               + "Content-Type: multipart/signed; protocol=\"application/pkcs7-signature\"; micalg=sha-256; "
                 "boundary=\"SIGBOUNDARY\"\r\n\r\n")
    message = (headers + "This is an S/MIME signed message\r\n--SIGBOUNDARY\r\n").encode() + body + \
        (b"\r\n--SIGBOUNDARY\r\nContent-Type: application/pkcs7-signature; name=\"smime.p7s\"\r\n"
         b"Content-Transfer-Encoding: base64\r\nContent-Disposition: attachment; filename=\"smime.p7s\"\r\n\r\n" +
         sig.encode() + b"\r\n--SIGBOUNDARY--\r\n")
    return message
