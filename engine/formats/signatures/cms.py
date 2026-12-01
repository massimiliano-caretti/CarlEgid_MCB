"""
CMS / PKCS#7 SignedData (RFC 5652) and CAdES (ETSI EN 319 122): the .p7m (attached: the signed file is inside),
.p7s (detached: the signed file is next to it) and the signatures inside PDFs and time-stamp tokens.

parse_signed_data():  ContentInfo -> SignedData: content type, content (None when detached), certificates, signers.
                      BER (indefinite lengths, constructed OCTET STRINGs) is accepted; a base64, PEM or S/MIME
                      (MIME headers + base64, as `openssl cms -outform SMIME` and mail clients save it) .p7m is
                      decoded first (decode_container).
verify_signer():      one SignerInfo checked byte by byte:
                        - signed attributes: the digest of the content == messageDigest; contentType matches; the
                          signature value verified over the DER SET of the signed attributes (as RFC 5652 5.4 says);
                        - no signed attributes (old PKCS#7): the signature is over the content itself;
                        - signingTime (claimed by the signer's computer), ESS signing-certificate v1 / v2 (CAdES-BES:
                          the certificate the signer meant), signature time-stamp (CAdES-T, verified: imprint over the
                          signature value, TSA signature), countersignatures (verified over the signature value);
                        - the certificate: facts, validity at the signing moment (trusted time-stamp > claimed time >
                          now), chain issuer by issuer (engine/formats/signatures/certs.py).
read_cms():           a whole .p7m / .p7s: the levels of a nested .p7m.p7m (each signature of each level), the
                      content of the innermost level.
"""

from __future__ import annotations

import base64
import email
import email.policy
import re
from dataclasses import dataclass, field
from datetime import datetime

from cryptography import x509

from engine.formats.signatures import asn1
from engine.formats.signatures.certs import (TrustList, build_chain, cert_facts, load_certificate, subject_key_identifier,
                                     validity_check)
from engine.formats.signatures.crypto import (WEAK_DIGESTS, UnsupportedAlgorithm, algorithm_name, digest, digest_name,
                                      verify_signature)
from engine.formats.signatures.model import FAILED, NOT_CHECKED, OK, WARNING, Check, Report, Signature, when

SIGNED_DATA = "1.2.840.113549.1.7.2"
DATA = "1.2.840.113549.1.7.1"
TST_INFO = "1.2.840.113549.1.9.16.1.4"
TIMESTAMPED_DATA = "1.2.840.113549.1.9.16.1.31"
ATTR_CONTENT_TYPE = "1.2.840.113549.1.9.3"
ATTR_MESSAGE_DIGEST = "1.2.840.113549.1.9.4"
ATTR_SIGNING_TIME = "1.2.840.113549.1.9.5"
ATTR_COUNTERSIGNATURE = "1.2.840.113549.1.9.6"
ATTR_SIGNING_CERT = "1.2.840.113549.1.9.16.2.12"
ATTR_SIGNING_CERT_V2 = "1.2.840.113549.1.9.16.2.47"
ATTR_SIGNATURE_TIMESTAMP = "1.2.840.113549.1.9.16.2.14"
ATTR_SIGNATURE_POLICY = "1.2.840.113549.1.9.16.2.15"
ATTR_CONTENT_TIMESTAMP = "1.2.840.113549.1.9.16.2.20"
CONTENT_TYPES = {DATA: "data", SIGNED_DATA: "signed data", TST_INFO: "time-stamp info",
                 "1.2.840.113549.1.9.16.1.1": "receipt", TIMESTAMPED_DATA: "time-stamped data"}
MAX_LEVELS = 8
TRUSTED_TIME = "trusted time-stamp"
CLAIMED_TIME = "time claimed by the signer's computer, not a trusted time"


class CmsError(ValueError):
    """Not a CMS / PKCS#7 signature that can be read."""


@dataclass
class SignerInfo:
    node: asn1.Node
    issuer: bytes | None            # DER of the issuer Name (IssuerAndSerialNumber)
    serial: int | None
    key_id: bytes | None            # SubjectKeyIdentifier
    digest_oid: str
    signed_attrs: asn1.Node | None
    signature_oid: str
    signature_params: asn1.Node | None
    signature: bytes
    unsigned_attrs: asn1.Node | None

    def attributes(self, signed: bool = True) -> dict[str, list[asn1.Node]]:
        node = self.signed_attrs if signed else self.unsigned_attrs
        found: dict[str, list[asn1.Node]] = {}
        if node is None:
            return found
        for attribute in node.children:
            found.setdefault(attribute[0].oid(), []).extend(attribute[1].children)
        return found

    def signed_attrs_der(self) -> bytes:
        """The DER SET the signature covers: the [0] IMPLICIT tag replaced by SET (RFC 5652 5.4)."""
        node = self.signed_attrs
        if node.indefinite:
            return asn1.set_of(*(child.raw for child in node.children))
        raw = node.raw
        return b"\x31" + raw[1:]


@dataclass
class SignedData:
    content_type: str
    content: bytes | None
    certificates: list[x509.Certificate]
    signers: list[SignerInfo]
    crls: int = 0
    digest_oids: list[str] = field(default_factory=list)


SMIME_TYPES = ("application/pkcs7-mime", "application/x-pkcs7-mime", "application/pkcs7-signature",
               "application/x-pkcs7-signature")


def smime_payload(data: bytes) -> bytes | None:
    """The DER inside a single-part S/MIME message (MIME headers, then the base64 signature): None when data is not
    one. A multipart message (PEC, clear-signed mail, .m7m) is never unwrapped here."""
    head = data[:4096].lstrip()[:2048].lower()
    if not (head.startswith(b"mime-version:") or head.startswith(b"content-")) or b"pkcs7-" not in head:
        return None
    message = email.message_from_bytes(data, policy=email.policy.compat32)
    if message.is_multipart() or message.get_content_type() not in SMIME_TYPES:
        return None
    payload = message.get_payload(decode=True)
    return payload if isinstance(payload, bytes) and payload[:1] == b"\x30" else None


def decode_container(data: bytes) -> bytes:
    """DER bytes of a .p7m / .p7s / .tsr that may be base64, PEM or S/MIME text."""
    stripped = data.strip()
    if stripped[:1] == b"\x30":
        return data
    if stripped[:1] in (b"M", b"m", b"C", b"c"):
        unwrapped = smime_payload(stripped)
        if unwrapped is not None:
            return unwrapped
    if stripped.startswith(b"-----BEGIN"):
        body = re.sub(rb"-----(BEGIN|END)[^-]*-----", b"", stripped)
        return base64.b64decode(b"".join(body.split()), validate=False)
    if re.fullmatch(rb"[A-Za-z0-9+/=\s]+", stripped[:4096] or b"-") and stripped[:2] in (b"MI", b"ME", b"MD"):
        try:
            return base64.b64decode(b"".join(stripped.split()), validate=True)
        except ValueError:
            return data
    return data


def content_info(data: bytes) -> tuple[str, asn1.Node]:
    """(content type OID, the [0] EXPLICIT content) of a ContentInfo."""
    try:
        root = asn1.parse(data)
        root.expect(asn1.UNIVERSAL, asn1.SEQUENCE, "ContentInfo")
        content_type = root[0].oid()
        if len(root.children) < 2 or not root[1].is_context(0):
            raise CmsError("ContentInfo without content")
        return content_type, root[1][0]
    except asn1.Asn1Error as exc:
        raise CmsError(f"not a CMS / PKCS#7 structure ({exc})") from exc


def is_signed_data(data: bytes | None) -> bool:
    if not data or data.lstrip()[:1] not in (b"\x30", b"M", b"-", b"m", b"C", b"c"):
        return False
    try:
        return content_info(decode_container(data))[0] == SIGNED_DATA
    except (CmsError, ValueError):
        return False


def _signer_info(node: asn1.Node) -> SignerInfo:
    children = node.children
    index = 1
    sid = children[index]
    issuer = serial = key_id = None
    if sid.is_(asn1.UNIVERSAL, asn1.SEQUENCE):
        issuer, serial = sid[0].raw, sid[1].integer()
    elif sid.is_context(0):
        key_id = sid.octets() if not sid.constructed else sid[0].octets()
    index += 1
    digest_oid = children[index][0].oid()
    index += 1
    signed_attrs = None
    if children[index].is_context(0):
        signed_attrs = children[index]
        index += 1
    algorithm = children[index]
    signature_oid = algorithm[0].oid()
    params = algorithm[1] if len(algorithm.children) > 1 else None
    index += 1
    signature = children[index].octets()
    index += 1
    unsigned = children[index] if index < len(children) and children[index].is_context(1) else None
    return SignerInfo(node, issuer, serial, key_id, digest_oid, signed_attrs, signature_oid, params, signature,
                      unsigned)


def parse_signed_data(data: bytes) -> SignedData:
    content_type, content = content_info(decode_container(data))
    if content_type != SIGNED_DATA:
        raise CmsError(f"not signed data (content type {CONTENT_TYPES.get(content_type, content_type)})")
    try:
        children = content.children
        digest_oids = [algorithm[0].oid() for algorithm in children[1].children]
        encap = children[2]
        inner_type = encap[0].oid()
        inner = None
        if len(encap.children) > 1 and encap[1].is_context(0):
            value = encap[1][0]
            inner = value.octets() if value.is_(asn1.UNIVERSAL, asn1.OCTET_STRING) else value.raw
        certificates, crls = [], 0
        for child in children[3:]:
            if child.is_context(0):
                for item in child.children:
                    if item.is_(asn1.UNIVERSAL, asn1.SEQUENCE):
                        cert = load_certificate(item.raw)
                        if cert is not None:
                            certificates.append(cert)
            elif child.is_context(1):
                crls = len(child.children)
        signers = [_signer_info(node) for node in children[-1].children]
    except (asn1.Asn1Error, IndexError) as exc:
        raise CmsError(f"damaged SignedData ({exc})") from exc
    return SignedData(inner_type, inner, certificates, signers, crls, digest_oids)


def find_certificate(signer: SignerInfo, certificates: list[x509.Certificate]) -> x509.Certificate | None:
    for cert in certificates:
        if signer.serial is not None and cert.serial_number == signer.serial and \
                cert.issuer.public_bytes() == signer.issuer:
            return cert
        if signer.key_id and subject_key_identifier(cert) == signer.key_id:
            return cert
    if signer.serial is not None:                     # issuer DER written differently: the serial alone
        same = [c for c in certificates if c.serial_number == signer.serial]
        if len(same) == 1:
            return same[0]
    return None


def find_trusted_certificate(signer: SignerInfo, trust: TrustList | None) -> x509.Certificate | None:
    """The signer's certificate from the local trust list, matched exactly (issuer + serial, or key identifier; never
    the serial alone: a list holds many CAs): a TSA token sent without its certificate (the default of an RFC 3161
    request without certReq) can still be verified when the trusted list names that TSA."""
    for cert, _ in (trust.certs if trust else []):
        if signer.serial is not None and cert.serial_number == signer.serial and \
                cert.issuer.public_bytes() == signer.issuer:
            return cert
        if signer.key_id and subject_key_identifier(cert) == signer.key_id:
            return cert
    return None


def _value_check(name: str, computed: bytes, expected: bytes, what: str) -> Check:
    if computed == expected:
        return Check(name, OK, what, integrity=True)
    return Check(name, FAILED, f"{what}: computed {computed.hex()[:32]}..., signed {expected.hex()[:32]}...",
                 integrity=True)


def _ess_check(attrs: dict[str, list[asn1.Node]], cert: x509.Certificate) -> Check | None:
    """ESS signing-certificate (v1: SHA-1) / v2 (default SHA-256): the signer named the certificate it used."""
    for oid, default in ((ATTR_SIGNING_CERT_V2, "sha256"), (ATTR_SIGNING_CERT, "sha1")):
        if oid not in attrs:
            continue
        try:
            first = attrs[oid][0][0][0]               # SigningCertificate -> certs -> ESSCertID(v2)
            if first[0].is_(asn1.UNIVERSAL, asn1.SEQUENCE):
                name, hash_value = digest_name(first[0][0].oid()), first[1].octets()
            else:
                name, hash_value = default, first[0].octets()
        except (asn1.Asn1Error, UnsupportedAlgorithm, IndexError) as exc:
            return Check("signing-certificate attribute", WARNING, f"not readable ({exc})")
        from cryptography.hazmat.primitives.serialization import Encoding

        computed = digest(name, cert.public_bytes(Encoding.DER))
        version = "v2" if oid == ATTR_SIGNING_CERT_V2 else "v1"
        if computed == hash_value:
            return Check("signing-certificate attribute", OK, f"ESS {version}: the signed reference matches the "
                         "certificate in the file")
        return Check("signing-certificate attribute", FAILED, f"ESS {version}: the certificate in the file is NOT the "
                     "one the signer referenced (certificate substituted?)")
    return None


def _oid_of(nodes: list[asn1.Node]) -> str:
    """The OID value of a single-valued attribute ('' when damaged: compared, it never matches)."""
    try:
        return nodes[0].oid()
    except (asn1.Asn1Error, IndexError):
        return ""


def _octets_of(node: asn1.Node) -> bytes:
    try:
        return node.octets()
    except asn1.Asn1Error:
        return b""


def _time_of(nodes: list[asn1.Node]) -> datetime | None:
    try:
        return nodes[0].time() if nodes else None
    except asn1.Asn1Error:
        return None


def verify_signer(signed: SignedData, signer: SignerInfo, content: bytes | None, label: str,
                  trust: TrustList | None = None, tsa: bool = False, missing_content: str = "",
                  unsigned: bool = True, claimed_time: datetime | None = None,
                  claimed_source: str = "") -> Signature:
    """The checks of one signer over content (None: a detached signature whose file was not given)."""
    result = Signature(label, "CMS / PKCS#7")
    cert = find_certificate(signer, signed.certificates)
    try:
        result.digest_algorithm = algorithm_name(signer.digest_oid)
    except UnsupportedAlgorithm:
        result.digest_algorithm = signer.digest_oid
    result.signature_algorithm = algorithm_name(signer.signature_oid)
    if cert is not None:
        result.cert = cert_facts(cert)
    else:
        result.checks.append(Check("signer certificate", FAILED if signed.certificates else NOT_CHECKED,
                                   "not in the file" + ("" if signed.certificates else " (no certificates included)")))
    try:
        attrs = signer.attributes(True) if signer.signed_attrs is not None else {}
    except (asn1.Asn1Error, IndexError) as exc:
        result.checks.append(Check("signed attributes", FAILED, f"not readable ({exc})", integrity=True))
        return result
    try:
        name = digest_name(signer.digest_oid)
    except UnsupportedAlgorithm as exc:
        name = ""
        result.checks.append(Check("content digest", NOT_CHECKED, str(exc), integrity=True))
    if name in WEAK_DIGESTS:
        result.notes.append(f"{name.upper()} is a weak digest algorithm (no longer accepted for new qualified "
                            "signatures)")
    if signer.signed_attrs is not None:
        if ATTR_CONTENT_TYPE in attrs:
            declared = _oid_of(attrs[ATTR_CONTENT_TYPE])
            if declared != signed.content_type:
                result.checks.append(Check("content type attribute", FAILED, f"signed {declared}, file "
                                           f"{signed.content_type}", integrity=True))
        expected = attrs.get(ATTR_MESSAGE_DIGEST, [None])[0]
        if expected is None:
            result.checks.append(Check("content digest", FAILED, "no messageDigest attribute", integrity=True))
        elif content is None:
            result.checks.append(Check("content digest", NOT_CHECKED, missing_content or
                                       "detached signature: the signed file was not given", integrity=True))
        elif name:
            result.checks.append(_value_check("content digest", digest(name, content), _octets_of(expected),
                                              f"{name.upper()} of the signed content"))
        signed_bytes = signer.signed_attrs_der()
    else:
        signed_bytes = content
    if cert is not None and signed_bytes is not None:
        try:
            good = verify_signature(cert.public_key(), signer.signature_oid, signer.signature_params,
                                    signer.signature, signed_bytes, signer.digest_oid)
            result.checks.append(Check("signature value", OK if good else FAILED,
                                       "verified with the signer's public key" if good else
                                       "does not verify with the signer's public key", integrity=True))
        except (UnsupportedAlgorithm, ValueError, TypeError) as exc:
            result.checks.append(Check("signature value", NOT_CHECKED, str(exc), integrity=True))
    elif cert is None:
        # without the certificate nothing proves who made the signature, nor that the signed attributes (and so the
        # messageDigest compared above) are the signer's: integrity is NOT verified
        result.checks.append(Check("signature value", NOT_CHECKED, "the signer's certificate is not in the file: "
                                   "the signature value cannot be verified", integrity=True))
    elif signed_bytes is None and not any(c.name == "content digest" for c in result.checks):
        result.checks.append(Check("signature value", NOT_CHECKED, missing_content or
                                   "the signed content is not available", integrity=True))
    # attributes
    result.signing_time = _time_of(attrs.get(ATTR_SIGNING_TIME, []))
    if result.signing_time:
        result.signing_time_source = CLAIMED_TIME
    elif claimed_time:                                 # PAdES: the time is the /M of the PDF, not an attribute
        result.signing_time, result.signing_time_source = claimed_time, claimed_source or CLAIMED_TIME
    if cert is not None:
        ess = _ess_check(attrs, cert)
        if ess is not None:
            result.checks.append(ess)
            result.form = "CAdES-BES" if not tsa else result.form
    if ATTR_SIGNATURE_POLICY in attrs:
        result.form = "CAdES-EPES"
    if ATTR_CONTENT_TIMESTAMP in attrs:
        result.notes.append("a content time-stamp is present (signed attribute, not verified separately)")
    if unsigned and not tsa:
        try:
            _unsigned(signed, signer, result, trust)
        except (asn1.Asn1Error, IndexError) as exc:
            result.notes.append(f"unsigned attributes not readable ({exc})")
    # certificate
    if cert is not None:
        moment, source = _moment(result)
        order = stamp_order_check(result)
        if order is not None:
            result.checks.append(order)
        result.checks.append(validity_check(cert, moment, source))
        chain, chain_checks = build_chain(cert, signed.certificates, trust, moment)
        result.chain = [cert_facts(c) for c in chain]
        result.certificates, result.moment, result.moment_trusted = chain, moment, source == TRUSTED_TIME
        result.checks += chain_checks
        if tsa and "time stamping" not in result.cert.extended_key_usage:
            result.checks.append(Check("TSA certificate purpose", WARNING, "no 'time stamping' extended key usage"))
    return result


def trusted_stamps(signature: Signature) -> list:
    """The intact time-stamps whose TSA chain is anchored in the trust list: a token that verifies only against the
    certificate it carries itself proves nothing about the time, so it never becomes the trusted signing time
    (review 2026-10-29)."""
    return [t for t in signature.timestamps if t.gen_time and t.intact and
            any(c.name == "TSA trust" and c.status == OK for c in t.checks)]


def stamp_order_check(signature: Signature) -> Check | None:
    """A signature time-stamp made before the claimed signing time: the claimed time (or the stamp) is false; the
    time-stamp covers the signature value, so it cannot precede it (review 2026-10-29)."""
    early = [t for t in signature.timestamps if t.gen_time and signature.signing_time and
             t.gen_time < signature.signing_time]
    if not early:
        return None
    return Check("time-stamp order", WARNING, f"the time-stamp of {when(min(t.gen_time for t in early))} is earlier "
                 f"than the claimed signing time {when(signature.signing_time)}: one of the two is false")


def _moment(signature: Signature) -> tuple[datetime | None, str]:
    stamps = trusted_stamps(signature)
    if stamps:
        return min(t.gen_time for t in stamps), TRUSTED_TIME
    if signature.signing_time:
        return signature.signing_time, CLAIMED_TIME
    return None, "now: the file has no signing time"


def _unsigned(signed: SignedData, signer: SignerInfo, result: Signature, trust: TrustList | None) -> None:
    from engine.formats.signatures.timestamps import verify_token

    attrs = signer.attributes(False)
    for node in attrs.get(ATTR_SIGNATURE_TIMESTAMP, []):
        stamp = verify_token(node.raw, signer.signature, "the signature value (CAdES-T)", trust, "signature time-stamp")
        result.timestamps.append(stamp)
        result.form = "CAdES-T"
    for index, node in enumerate(attrs.get(ATTR_COUNTERSIGNATURE, []), 1):
        try:
            counter = _signer_info(node)
        except (asn1.Asn1Error, IndexError) as exc:
            result.notes.append(f"countersignature {index} not readable ({exc})")
            continue
        nested = verify_signer(signed, counter, signer.signature, f"Countersignature {index}", trust, unsigned=False)
        state = {True: "intact", False: "DOES NOT MATCH", None: "not verified"}[nested.intact]
        who = nested.cert.display_name if nested.cert else "unknown signer"
        result.notes.append(f"countersignature {index} by {who}: {state}")
    other = [oid for oid in attrs if oid not in (ATTR_SIGNATURE_TIMESTAMP, ATTR_COUNTERSIGNATURE)]
    if other:
        result.notes.append("other unsigned attributes (CAdES-X / -A validation data, not verified): " +
                            ", ".join(other[:6]))


def strip_signature_suffixes(name: str) -> str:
    """contratto.pdf.p7m.p7m -> contratto.pdf (also .p7s, .tsd, .m7m, .tsr: the name of the signed file)."""
    lowered = name
    while True:
        match = re.search(r"\.(p7m|p7s|p7c|tsd|m7m|tsr|tst|p7)$", lowered, re.IGNORECASE)
        if not match:
            return lowered
        lowered = lowered[:match.start()]


def sniff(data: bytes | None) -> str:
    """A short description of a content's format by its first bytes."""
    if not data:
        return ""
    head = data[:16]
    for magic, kind in ((b"%PDF", "PDF"), (b"PK\x03\x04", "ZIP container (Office / OpenDocument / zip)"),
                        (b"\xd0\xcf\x11\xe0", "OLE2 (old Office document / Outlook msg)"), (b"{\\rtf", "RTF"),
                        (b"\x89PNG", "PNG image"), (b"\xff\xd8\xff", "JPEG image"), (b"II*\x00", "TIFF image"),
                        (b"MM\x00*", "TIFF image"), (b"GIF8", "GIF image")):
        if head.startswith(magic):
            return kind
    stripped = data.lstrip()[:200]
    if stripped.startswith(b"<?xml") or stripped.startswith(b"<"):
        return "XML" if b"<?xml" in stripped or b"xmlns" in data[:2000] else "XML / HTML"
    if is_signed_data(data):
        return "signed data (another .p7m level)"
    try:
        data[:4096].decode("utf-8")
        return "text"
    except UnicodeDecodeError:
        return "binary data"


def read_cms(data: bytes, name: str, detached: bytes | None = None, trust: TrustList | None = None,
             detached_name: str = "") -> Report:
    """A .p7m / .p7s file: every level of a nested signature, the signers of each, the innermost content."""
    is_detached_file = name.lower().endswith(".p7s")
    report = Report(name, "CAdES / PKCS#7 signature (.p7s, detached)" if is_detached_file else
                    "CAdES / PKCS#7 signed file (.p7m)")
    current = data
    level = 0
    while True:
        level += 1
        signed = parse_signed_data(current)
        content = signed.content
        missing = ""
        if content is None:
            report.kind = "CAdES / PKCS#7 detached signature"
            content = detached
            if detached is None:
                missing = ("detached signature: the signed file was not given (pass it as content, or keep it next to "
                           "the .p7s with the same name)")
            else:
                report.details.append(f"Detached content checked: {detached_name or 'the given file'}")
        for index, signer in enumerate(signed.signers, 1):
            label = f"Signature {index}" + (f" of level {level}" if level > 1 or _nested(content) else "")
            report.signatures.append(verify_signer(signed, signer, content, label, trust, missing_content=missing))
        if signed.crls:
            report.details.append(f"Level {level}: {signed.crls} CRL(s) embedded (not used: revocation is checked "
                                  "online only on request)")
        if level >= MAX_LEVELS or not _nested(content):
            break
        current = content
    report.layers = level
    report.content = content
    report.content_name = detached_name or strip_signature_suffixes(name)
    report.content_kind = sniff(content) if content is not None else ""
    if signed.content_type != DATA:
        report.details.append(f"Content type: {CONTENT_TYPES.get(signed.content_type, signed.content_type)}")
    return report


def _nested(content: bytes | None) -> bool:
    return content is not None and is_signed_data(content)
