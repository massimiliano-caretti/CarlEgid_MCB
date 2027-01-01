"""
Certificates of the signers and of the time-stamp authorities (cryptography.x509).

cert_facts():   subject (CN, given name, surname, Italian fiscal code from serialNumber "TINIT-..." / "IT:..." or the
                CN, organisation and organizationIdentifier "VATIT-..."), issuer, validity, key usage, policies and the
                QC statements of ETSI EN 319 412-5 (QcCompliance = EU qualified, QcSSCD = key in a qualified device,
                QcType = e-signature / e-seal / web), read with the ASN.1 reader.
validity_check(): was the certificate valid at the signing moment (a trusted time-stamp when there is one, else the
                time claimed by the signer, else now: the check says which).
build_chain():  issuer by issuer, among the certificates of the file and of the local trust list, each link checked
                (verify_directly_issued_by). No trust list is bundled: without signatures.trust_list_file the result
                says "chain not checked against the EU trusted lists". The trust list file can be an EU trusted list
                (ETSI TS 119 612 XML, e.g. the Italian one published by AgID), a PEM / DER certificate bundle or a
                folder of them; its own XML signature is NOT verified (said in the result).
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed448, ed25519, rsa
from cryptography.x509.oid import ExtensionOID, NameOID

from engine.formats.signatures import asn1
from engine.formats.signatures.model import FAILED, NOT_CHECKED, OK, WARNING, CertFacts, Check, when

logger = logging.getLogger(__name__)

QC_STATEMENTS_OID = "1.3.6.1.5.5.7.1.3"
QC_NAMES = {
    "0.4.0.1862.1.1": "QcCompliance (EU qualified certificate)",
    "0.4.0.1862.1.2": "QcLimitValue (transaction limit)",
    "0.4.0.1862.1.3": "QcRetentionPeriod",
    "0.4.0.1862.1.4": "QcSSCD (private key in a qualified signature creation device)",
    "0.4.0.1862.1.5": "QcPDS (PKI disclosure statement)",
    "0.4.0.1862.1.6": "QcType",
    "0.4.0.1862.1.7": "QcCClegislation",
    "1.3.6.1.5.5.7.11.2": "semantics identifier (PKIX QC syntax v2)",
}
QC_TYPES = {"0.4.0.1862.1.6.1": "electronic signature", "0.4.0.1862.1.6.2": "electronic seal",
            "0.4.0.1862.1.6.3": "website authentication"}
SEMANTICS = {"0.4.0.194121.1.1": "natural person", "0.4.0.194121.1.2": "legal person",
             "0.4.0.194121.1.3": "eIDAS natural person", "0.4.0.194121.1.4": "eIDAS legal person"}
POLICIES = {
    "0.4.0.194112.1.0": "QCP-n (qualified, natural person)", "0.4.0.194112.1.1": "QCP-l (qualified, legal person)",
    "0.4.0.194112.1.2": "QCP-n-qscd (qualified, natural person, QSCD)",
    "0.4.0.194112.1.3": "QCP-l-qscd (qualified, legal person, QSCD)", "0.4.0.194112.1.4": "QCP-w (website)",
    "0.4.0.1456.1.1": "QCP+ (qualified, SSCD, ETSI TS 101 456)", "0.4.0.1456.1.2": "QCP (qualified, ETSI TS 101 456)",
    "1.3.76.16.6": "AgIDcert (Italian certificate profile)",
}
EKU_NAMES = {"1.3.6.1.5.5.7.3.8": "time stamping", "1.3.6.1.5.5.7.3.4": "e-mail protection",
             "1.3.6.1.5.5.7.3.9": "OCSP signing", "1.3.6.1.5.5.7.3.2": "client authentication",
             "1.3.6.1.4.1.311.10.3.12": "document signing (Microsoft)", "1.3.6.1.5.5.7.3.36": "document signing"}
TIME_STAMPING = "1.3.6.1.5.5.7.3.8"
FISCAL_CODE = re.compile(r"[A-Z]{6}[0-9LMNPQRSTUV]{2}[A-EHLMPRST][0-9LMNPQRSTUV]{2}[A-Z][0-9LMNPQRSTUV]{3}[A-Z]")
ODD = dict(zip("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ",
               [1, 0, 5, 7, 9, 13, 15, 17, 19, 21, 1, 0, 5, 7, 9, 13, 15, 17, 19, 21, 2, 4, 18, 20, 11, 3, 6, 8, 12, 14,
                16, 10, 22, 25, 24, 23]))
MAX_CHAIN = 10


def fiscal_code_valid(code: str) -> bool:
    """The check character of an Italian codice fiscale (16 characters)."""
    code = code.upper()
    if not FISCAL_CODE.fullmatch(code):
        return False
    total = 0
    for index, char in enumerate(code[:15]):
        if index % 2 == 0:
            total += ODD[char]
        else:
            total += int(char) if char.isdigit() else ord(char) - ord("A")
    return chr(ord("A") + total % 26) == code[15]


def _attribute(name: x509.Name, oid) -> str:
    values = [str(attribute.value) for attribute in name.get_attributes_for_oid(oid)]
    return ", ".join(values)


def _fiscal_code(*texts: str) -> str:
    for text in texts:
        text = (text or "").upper()
        match = re.search(r"(?:TIN|PNO|IDC)IT-([A-Z0-9]{16})\b", text) or re.search(r"\bIT:([A-Z0-9]{16})\b", text)
        if match and FISCAL_CODE.fullmatch(match.group(1)):
            return match.group(1)
    for text in texts:
        match = FISCAL_CODE.search((text or "").upper())
        if match:
            return match.group(0)
    return ""


def _key_text(public_key) -> str:
    if isinstance(public_key, rsa.RSAPublicKey):
        return f"RSA {public_key.key_size}"
    if isinstance(public_key, ec.EllipticCurvePublicKey):
        return f"EC {public_key.curve.name}"
    if isinstance(public_key, ed25519.Ed25519PublicKey):
        return "Ed25519"
    if isinstance(public_key, ed448.Ed448PublicKey):
        return "Ed448"
    return type(public_key).__name__


def qc_statements(cert: x509.Certificate) -> list[tuple[str, list[str]]]:
    """(statement OID, details) of the QCStatements extension ([] when absent or unreadable)."""
    try:
        extension = cert.extensions.get_extension_for_oid(x509.ObjectIdentifier(QC_STATEMENTS_OID))
    except (x509.ExtensionNotFound, ValueError):     # ValueError: damaged extensions (duplicates, bad DER)
        return []
    value = extension.value
    data = value.value if isinstance(value, x509.UnrecognizedExtension) else value.public_bytes()
    found = []
    try:
        for statement in asn1.parse(data).children:
            statement_id = statement[0].oid()
            details = []
            if len(statement.children) > 1:
                info = statement[1]
                if statement_id == "0.4.0.1862.1.6" and info.constructed:
                    details = [QC_TYPES.get(child.oid(), child.oid()) for child in info.children
                               if child.is_(asn1.UNIVERSAL, asn1.OID)]
                elif statement_id == "1.3.6.1.5.5.7.11.2" and info.constructed:
                    details = [SEMANTICS.get(child.oid(), child.oid()) for child in info.children
                               if child.is_(asn1.UNIVERSAL, asn1.OID)]
                elif statement_id == "0.4.0.1862.1.7" and info.constructed:
                    details = [child.text() for child in info.children]
                elif statement_id == "0.4.0.1862.1.3":
                    details = [f"{info.integer()} years"]
            found.append((statement_id, details))
    except (asn1.Asn1Error, IndexError) as exc:
        logger.info("QC statements not readable: %s", exc)
    return found


def cert_facts(cert: x509.Certificate) -> CertFacts:
    subject, issuer = cert.subject, cert.issuer
    facts = CertFacts(
        subject=subject.rfc4514_string(), common_name=_attribute(subject, NameOID.COMMON_NAME),
        given_name=_attribute(subject, NameOID.GIVEN_NAME), surname=_attribute(subject, NameOID.SURNAME),
        organisation=_attribute(subject, NameOID.ORGANIZATION_NAME), title=_attribute(subject, NameOID.TITLE),
        email=_attribute(subject, NameOID.EMAIL_ADDRESS), country=_attribute(subject, NameOID.COUNTRY_NAME),
        organisation_id=_attribute(subject, x509.ObjectIdentifier("2.5.4.97")),
        issuer=issuer.rfc4514_string(), issuer_cn=_attribute(issuer, NameOID.COMMON_NAME),
        issuer_organisation=_attribute(issuer, NameOID.ORGANIZATION_NAME),
        serial=format(cert.serial_number, "X"),
        not_before=cert.not_valid_before_utc, not_after=cert.not_valid_after_utc,
        sha256=cert.fingerprint(hashes.SHA256()).hex(), self_signed=subject == issuer,
    )
    facts.fiscal_code = _fiscal_code(_attribute(subject, NameOID.SERIAL_NUMBER), facts.common_name,
                                     _attribute(subject, NameOID.DN_QUALIFIER))
    if facts.fiscal_code:
        facts.fiscal_code_valid = fiscal_code_valid(facts.fiscal_code)
    try:
        facts.key = _key_text(cert.public_key())
    except (ValueError, TypeError):
        facts.key = "unsupported key"
    try:
        usage = cert.extensions.get_extension_for_class(x509.KeyUsage).value
        for attribute, label in (("digital_signature", "digital signature"),
                                 ("content_commitment", "non-repudiation"), ("key_cert_sign", "certificate signing"),
                                 ("crl_sign", "CRL signing"), ("key_encipherment", "key encipherment")):
            if getattr(usage, attribute):
                facts.key_usage.append(label)
    except (x509.ExtensionNotFound, ValueError):
        pass
    try:
        extended = cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
        facts.extended_key_usage = [EKU_NAMES.get(o.dotted_string, o.dotted_string) for o in extended]
    except (x509.ExtensionNotFound, ValueError):
        pass
    try:
        policies = cert.extensions.get_extension_for_class(x509.CertificatePolicies).value
        facts.policies = [POLICIES.get(p.policy_identifier.dotted_string, p.policy_identifier.dotted_string)
                          for p in policies]
    except (x509.ExtensionNotFound, ValueError):
        pass
    for statement_id, details in qc_statements(cert):
        label = QC_NAMES.get(statement_id, statement_id)
        facts.qc_statements.append(label + (f": {', '.join(details)}" if details else ""))
        facts.qualified |= statement_id == "0.4.0.1862.1.1"
        facts.qscd |= statement_id == "0.4.0.1862.1.4"
    return facts


def load_certificate(data: bytes) -> x509.Certificate | None:
    try:
        return x509.load_der_x509_certificate(data)
    except ValueError:
        return None


def subject_key_identifier(cert: x509.Certificate) -> bytes:
    try:
        return cert.extensions.get_extension_for_oid(ExtensionOID.SUBJECT_KEY_IDENTIFIER).value.digest
    except (x509.ExtensionNotFound, ValueError):
        return b""


def validity_check(cert: x509.Certificate, moment: datetime | None, source: str) -> Check:
    """The certificate was valid at the moment (source says where the moment comes from)."""
    moment = moment or datetime.now(timezone.utc)
    when_text = when(moment)
    if cert.not_valid_before_utc <= moment <= cert.not_valid_after_utc:
        return Check("certificate valid at signing time", OK, f"{when_text} ({source}) within "
                     f"{when(cert.not_valid_before_utc)} - {when(cert.not_valid_after_utc)}")
    side = "before the certificate was issued" if moment < cert.not_valid_before_utc else "after it expired"
    return Check("certificate valid at signing time", FAILED, f"{when_text} ({source}) is {side} "
                 f"({when(cert.not_valid_before_utc)} - {when(cert.not_valid_after_utc)})")


# ---------------------------------------------------------------------------
# Trust list
# ---------------------------------------------------------------------------

class TrustList:
    def __init__(self, source: str, certs: list[tuple[x509.Certificate, str]], note: str = ""):
        self.source = source
        self.certs = certs
        self.note = note
        self._keys = {_identity(cert): label for cert, label in certs}

    def label_of(self, cert: x509.Certificate) -> str | None:
        return self._keys.get(_identity(cert))

    def __len__(self) -> int:
        return len(self.certs)


def _identity(cert: x509.Certificate) -> tuple[bytes, bytes]:
    """Subject + public key: a re-issued CA certificate with the same key is the same trust anchor."""
    try:
        key = cert.public_key().public_bytes(serialization.Encoding.DER,
                                             serialization.PublicFormat.SubjectPublicKeyInfo)
    except (ValueError, TypeError):
        key = cert.fingerprint(hashes.SHA256())
    return cert.subject.public_bytes(), key


_TRUST_CACHE: dict[tuple[str, float], TrustList] = {}


def _certs_in_file(path: Path) -> tuple[list[tuple[x509.Certificate, str]], str]:
    data = path.read_bytes()
    if b"-----BEGIN CERTIFICATE-----" in data:
        return [(cert, path.name) for cert in x509.load_pem_x509_certificates(data)], ""
    head = data[:2048].lstrip()
    if head.startswith(b"<") or b"TrustServiceStatusList" in head:
        return _tsl_certs(data, path.name)
    cert = load_certificate(data)
    return ([(cert, path.name)] if cert else []), ""


def _tsl_certs(data: bytes, name: str) -> tuple[list[tuple[x509.Certificate, str]], str]:
    """The service certificates of an ETSI TS 119 612 trusted list (its own signature is not verified)."""
    import base64

    from lxml import etree

    from engine.formats.common.safety import check_xml

    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True)
    root = etree.fromstring(check_xml(data), parser)
    found = []
    for service in root.iter("{*}TSPService"):
        service_type = "".join(service.xpath(".//*[local-name()='ServiceTypeIdentifier']/text()")[:1])
        status = "".join(service.xpath(".//*[local-name()='ServiceStatus']/text()")[:1])
        names = service.xpath(".//*[local-name()='ServiceName']/*[local-name()='Name']/text()")
        kind = service_type.split("Svctype/")[-1] if service_type else "service"
        label = f"{names[0] if names else name} [{kind}, {status.rstrip('/').rsplit('/', 1)[-1] or 'status ?'}]"
        for text in service.xpath(".//*[local-name()='X509Certificate']/text()"):
            try:
                cert = x509.load_der_x509_certificate(base64.b64decode("".join(text.split())))
            except ValueError:
                continue
            found.append((cert, label))
    pointers = len(root.xpath("//*[local-name()='OtherTSLPointer']"))
    note = "the trusted list's own XML signature is not verified"
    if not found and pointers:
        note += f"; this is a list of lists ({pointers} pointers, e.g. the EU LOTL): use a national trusted list"
    return found, note


def load_trust_list(path_text: str) -> TrustList | None:
    """The local trust list of signatures.trust_list_file (None when not configured; ValueError when unreadable)."""
    if not path_text:
        return None
    path = Path(path_text).expanduser()
    if not path.exists():
        raise ValueError(f"trust list file not found: {path} (signatures.trust_list_file)")
    files = sorted(p for p in path.rglob("*") if p.is_file()) if path.is_dir() else [path]
    stamp = max((p.stat().st_mtime for p in files), default=0.0)
    key = (str(path.resolve()), stamp)
    if key in _TRUST_CACHE:
        return _TRUST_CACHE[key]
    certs, notes = [], []
    for file in files[:500]:
        try:
            found, note = _certs_in_file(file)
        except Exception as exc:                       # noqa: BLE001 - malformed XML / certificate: that file skipped
            logger.info("Trust list file %s not read: %s", file, exc)
            continue
        certs += found
        if note:
            notes.append(note)
    trust = TrustList(str(path), certs, "; ".join(dict.fromkeys(notes)))
    _TRUST_CACHE.clear()
    _TRUST_CACHE[key] = trust
    return trust


# ---------------------------------------------------------------------------
# Chain
# ---------------------------------------------------------------------------

def issued_by(cert: x509.Certificate, issuer: x509.Certificate) -> bool:
    if cert.issuer != issuer.subject:
        return False
    try:
        cert.verify_directly_issued_by(issuer)
    except Exception:                      # noqa: BLE001 - InvalidSignature, ValueError, TypeError (unsupported key)
        return False
    return True


def build_chain(cert: x509.Certificate, pool: list[x509.Certificate], trust: TrustList | None,
                moment: datetime | None) -> tuple[list[x509.Certificate], list[Check]]:
    """The chain from cert towards a root, and the checks: links, CA validity at the moment, trust anchoring."""
    candidates = list(pool) + ([c for c, _ in trust.certs] if trust else [])
    chain = [cert]
    checks: list[Check] = []
    complete = False
    while len(chain) < MAX_CHAIN:
        current = chain[-1]
        if current.subject == current.issuer and issued_by(current, current):
            complete = True
            break
        issuer = next((c for c in candidates if c not in chain and issued_by(current, c)), None)
        if issuer is None:
            same_name = [c for c in candidates if c.subject == current.issuer]
            if same_name:
                checks.append(Check("certificate chain", FAILED, f"the certificate of "
                                    f"{_attribute(current.issuer, NameOID.COMMON_NAME) or current.issuer.rfc4514_string()} "
                                    "is present but did not sign this certificate"))
            break
        chain.append(issuer)
    anchored = [(c, trust.label_of(c)) for c in chain if trust and trust.label_of(c)] if trust else []
    names = " -> ".join(_attribute(c.subject, NameOID.COMMON_NAME) or c.subject.rfc4514_string() for c in chain)
    broken = any(c.status == FAILED for c in checks)
    if broken:
        checks.append(Check("trust", NOT_CHECKED, f"chain {names} broken: trust not evaluated"))
    elif anchored:
        checks.append(Check("trust", OK, f"chain {names}; anchored in the local trust list ({anchored[0][1]}; "
                            f"{trust.source})" + (f"; {trust.note}" if trust.note else "")))
    elif trust is not None:
        checks.append(Check("trust", WARNING, f"chain {names}; NOT found in the local trust list {trust.source} "
                            f"({len(trust)} certificates)"))
    else:
        last = chain[-1]
        ending = ("ends at a self-signed root carried by the file itself (not a trust anchor)" if complete else
                  f"issuer '{_attribute(last.issuer, NameOID.COMMON_NAME) or last.issuer.rfc4514_string()}' not in "
                  "the file")
        checks.append(Check("trust", NOT_CHECKED, f"chain {names} {ending}; chain not checked against the EU trusted "
                            "lists (no local trust list configured: signatures.trust_list_file)"))
    moment_value = moment or datetime.now(timezone.utc)
    for ca in chain[1:]:
        if not ca.not_valid_before_utc <= moment_value <= ca.not_valid_after_utc:
            checks.append(Check("CA certificate valid at signing time", WARNING,
                                f"{_attribute(ca.subject, NameOID.COMMON_NAME)} valid "
                                f"{when(ca.not_valid_before_utc)} - {when(ca.not_valid_after_utc)}"))
    return chain, checks
