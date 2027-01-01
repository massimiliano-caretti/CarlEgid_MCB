"""
Revocation of the signers' certificates: OCSP first (the responder named in the certificate's Authority
Information Access), the CRL of its distribution points as a fallback. It needs the internet, so it runs ONLY when
the user asks for it (the digital_signature tool's check_revocation, confirmed in the permission dialog); otherwise
every report says "revocation not checked".

The answers are verified: the OCSP response signature (by the issuing CA or by a responder it delegated, with the
OCSP-signing purpose), the serial it speaks about; the CRL signature by the issuing CA. A revocation is compared with
the signing moment: revoked after a trusted time-stamp of the signature = the signature was made while the
certificate was good (a warning); revoked before it, or without a trusted moment = FAILED.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Callable

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from cryptography.x509 import ocsp
from cryptography.x509.oid import AuthorityInformationAccessOID, ExtendedKeyUsageOID

from engine.formats.signatures import asn1
from engine.formats.signatures.certs import issued_by
from engine.formats.signatures.model import FAILED, NOT_CHECKED, OK, WARNING, Check, Report, Signature, when

logger = logging.getLogger(__name__)

MAX_ANSWER_BYTES = 20 * 1024 * 1024
Fetch = Callable[[str, bytes | None, str], bytes]


def public_address_problem(url: str) -> str | None:
    """Why url may not be contacted (None: a public http(s) address). The OCSP / CRL addresses come from the
    certificates of the file, so a hostile file must not make CarlEgid call the local network or this computer."""
    import asyncio

    from engine.security.guards.url_guard import url_problem

    return asyncio.run(url_problem(url, allow_private=False))


def _guard_request(request) -> None:
    problem = public_address_problem(str(request.url))
    if problem:
        raise ValueError(f"address refused ({request.url}): {problem}")


def http_fetch(timeout_s: float) -> Fetch:
    """The fetcher of the OCSP / CRL answers (runs in a worker thread: no event loop there)."""
    def fetch(url: str, body: bytes | None, content_type: str) -> bytes:
        import httpx

        from engine.core.platform.bounded_download import DownloadTooLarge, read_limited_sync

        if not url.lower().startswith(("http://", "https://")):
            raise ValueError(f"only http(s) addresses are contacted ({url})")
        headers = {"Content-Type": content_type} if body is not None else {}
        with httpx.Client(timeout=timeout_s, follow_redirects=True,
                          event_hooks={"request": [_guard_request]}) as client:   # redirects checked too
            with client.stream("POST" if body is not None else "GET", url, content=body, headers=headers) as answer:
                answer.raise_for_status()
                try:
                    return read_limited_sync(answer, MAX_ANSWER_BYTES)
                except DownloadTooLarge:
                    raise ValueError(f"answer of {url} larger than {MAX_ANSWER_BYTES // 1024 // 1024} MB") from None
    return fetch


def _ocsp_urls(cert: x509.Certificate) -> list[str]:
    try:
        access = cert.extensions.get_extension_for_class(x509.AuthorityInformationAccess).value
    except x509.ExtensionNotFound:
        return []
    return [d.access_location.value for d in access
            if d.access_method == AuthorityInformationAccessOID.OCSP and
            isinstance(d.access_location, x509.UniformResourceIdentifier)]


def _crl_urls(cert: x509.Certificate) -> list[str]:
    try:
        points = cert.extensions.get_extension_for_class(x509.CRLDistributionPoints).value
    except x509.ExtensionNotFound:
        return []
    return [name.value for point in points for name in (point.full_name or [])
            if isinstance(name, x509.UniformResourceIdentifier) and name.value.lower().startswith("http")]


def _verify_with(public_key, signature: bytes, data: bytes, hash_algorithm) -> None:
    if isinstance(public_key, rsa.RSAPublicKey):
        public_key.verify(signature, data, padding.PKCS1v15(), hash_algorithm)
    elif isinstance(public_key, ec.EllipticCurvePublicKey):
        public_key.verify(signature, data, ec.ECDSA(hash_algorithm))
    else:
        public_key.verify(signature, data)


def _responder(response: ocsp.OCSPResponse, issuer: x509.Certificate) -> x509.Certificate | None:
    candidates = [issuer] + list(response.certificates)
    for cert in candidates:
        if response.responder_name is not None and cert.subject != response.responder_name:
            continue
        if response.responder_key_hash is not None:
            spki = asn1.parse(cert.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo))
            if _sha1(spki[1].bits()) != response.responder_key_hash:      # SHA-1 of the subjectPublicKey bits
                continue
        if cert is issuer:
            return cert
        try:
            purposes = cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
        except x509.ExtensionNotFound:
            continue
        if ExtendedKeyUsageOID.OCSP_SIGNING in purposes and issued_by(cert, issuer):
            return cert
    return None


def _sha1(data: bytes) -> bytes:
    digest = hashes.Hash(hashes.SHA1())
    digest.update(data)
    return digest.finalize()


def _judge(revoked_at: datetime, signature: Signature, source: str) -> Check:
    moment = signature.moment
    if moment and signature.moment_trusted and revoked_at > moment:
        return Check("revocation", WARNING, f"certificate REVOKED on {when(revoked_at)}, after the trusted signing "
                     f"time {when(moment)}: the signature was made while the certificate was valid ({source})")
    return Check("revocation", FAILED, f"certificate REVOKED on {when(revoked_at)}" +
                 (f", signing time {when(moment)} (not a trusted time)" if moment and not signature.moment_trusted
                  else f", before the signing time {when(moment)}" if moment else "") + f" ({source})")


def check_ocsp(cert: x509.Certificate, issuer: x509.Certificate, signature: Signature, fetch: Fetch) -> Check | None:
    urls = _ocsp_urls(cert)
    if not urls:
        return None
    request = ocsp.OCSPRequestBuilder().add_certificate(cert, issuer, hashes.SHA1()).build()
    body = request.public_bytes(Encoding.DER)
    errors = []
    for url in urls[:2]:
        try:
            response = ocsp.load_der_ocsp_response(fetch(url, body, "application/ocsp-request"))
        except Exception as exc:                       # noqa: BLE001 - network, HTTP or parse error: next source
            errors.append(f"{url}: {exc}")
            continue
        if response.response_status != ocsp.OCSPResponseStatus.SUCCESSFUL:
            errors.append(f"{url}: {response.response_status.name}")
            continue
        responder = _responder(response, issuer)
        if responder is None:
            errors.append(f"{url}: the responder is not the CA nor a responder it authorised")
            continue
        try:
            _verify_with(responder.public_key(), response.signature, response.tbs_response_bytes,
                         response.signature_hash_algorithm)
        except Exception:                              # noqa: BLE001 - InvalidSignature, unsupported key
            errors.append(f"{url}: the OCSP answer's signature does not verify")
            continue
        if response.serial_number != cert.serial_number:
            errors.append(f"{url}: the answer is about another certificate")
            continue
        status = response.certificate_status
        source = f"OCSP {url}, answer of {when(response.this_update_utc)}"
        if status == ocsp.OCSPCertStatus.GOOD:
            return Check("revocation", OK, f"not revoked ({source})")
        if status == ocsp.OCSPCertStatus.REVOKED:
            return _judge(response.revocation_time_utc, signature, source)
        return Check("revocation", NOT_CHECKED, f"the responder does not know the certificate ({source})")
    return Check("revocation", NOT_CHECKED, "OCSP failed: " + "; ".join(errors)) if errors else None


def check_crl(cert: x509.Certificate, issuer: x509.Certificate, signature: Signature, fetch: Fetch) -> Check | None:
    urls = _crl_urls(cert)
    errors = []
    for url in urls[:3]:
        try:
            data = fetch(url, None, "")
            crl = (x509.load_pem_x509_crl(data) if data.lstrip().startswith(b"-----BEGIN")
                   else x509.load_der_x509_crl(data))
        except Exception as exc:                       # noqa: BLE001 - network, HTTP or parse error: next source
            errors.append(f"{url}: {exc}")
            continue
        if crl.issuer != issuer.subject or not crl.is_signature_valid(issuer.public_key()):
            errors.append(f"{url}: the CRL is not signed by the certificate's CA")
            continue
        entry = crl.get_revoked_certificate_by_serial_number(cert.serial_number)
        source = f"CRL {url} of {when(crl.last_update_utc)}"
        if entry is None:
            return Check("revocation", OK, f"not revoked ({source})")
        return _judge(entry.revocation_date_utc, signature, source)
    if errors:
        return Check("revocation", NOT_CHECKED, "CRL failed: " + "; ".join(errors))
    return None


def check_signature(signature: Signature, fetch: Fetch) -> Check:
    chain = signature.certificates
    if not chain:
        return Check("revocation", NOT_CHECKED, "no signer certificate")
    if len(chain) < 2:
        return Check("revocation", NOT_CHECKED, "the issuer's certificate is not in the file: OCSP / CRL answers "
                     "cannot be verified")
    cert, issuer = chain[0], chain[1]
    found = check_ocsp(cert, issuer, signature, fetch)
    if found is None or found.status == NOT_CHECKED:
        crl = check_crl(cert, issuer, signature, fetch)
        if crl is not None and (found is None or crl.status != NOT_CHECKED):
            found = crl
    return found or Check("revocation", NOT_CHECKED, "the certificate names no OCSP responder and no CRL")


def check_report(report: Report, fetch: Fetch) -> None:
    """Adds a revocation check to every signature of the report (network: only when the user asked)."""
    for signature in report.signatures:
        signature.checks.append(check_signature(signature, fetch))
    report.revocation_checked = True
    report.notes.append("Revocation checked online for the signers' certificates (not for the time-stamp "
                        "authorities' certificates).")
