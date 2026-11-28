"""
HTTPS for the local network, signed by CarlEgid's own local certificate authority.

Browsers grant the microphone only to secure pages (HTTPS or localhost): using the voice from the other devices
therefore needs HTTPS. With server.tls_local_authority (the default) CarlEgid makes, once, a certificate authority of
its own in data/tls/authority/ (never downloaded, never leaving this computer except its PUBLIC certificate) and signs
with it the server certificate of this computer's addresses. The owner installs the authority's public certificate
once on each device (docs/LOCAL_CERTIFICATE.md; served at /api/tls/authority.crt): the warning is gone for good, and
when the addresses change only the server certificate is signed again, the devices keep trusting it.

    data/tls/certificate.pem   the server certificate followed by the authority's (the chain the servers present)
    data/tls/private_key.pem   the server key (0600)
    data/tls/hosts.txt         the names and addresses it was made for
    data/tls/authority/authority.pem      the authority's public certificate (the one to install)
    data/tls/authority/authority_key.pem  its private key (0600): it never leaves data/tls/authority/

The server certificate lasts SERVER_DAYS (825: the most Apple devices accept for a trusted certificate) and is made
again RENEW_DAYS before it ends. Without the setting: a self-signed certificate as before.

Command-line use (scripts/launch/start_carlegid.sh does it):
    python -m engine.core.platform.tls
"""

from __future__ import annotations

import logging
import shutil
import socket
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from engine.core.platform.os_support import protect_secret_file
from engine.core.platform.network import lan_ipv4_addresses

logger = logging.getLogger(__name__)

CERTIFICATE_DAYS = 3650          # the self-signed certificate (no local authority) and the authority itself
SERVER_DAYS = 825                # a server certificate signed by the authority: Apple's limit for trusted ones
RENEW_DAYS = 30
OPENSSL_TIMEOUT_S = 120          # creating an RSA key takes seconds even on slow machines: a hung openssl is an error
AUTHORITY_NAME = "CarlEgid local authority"


def tls_dir(data_dir: Path) -> Path:
    return data_dir / "tls"


def authority_dir(data_dir: Path) -> Path:
    return tls_dir(data_dir) / "authority"


def certificate_files(data_dir: Path) -> tuple[Path, Path]:
    folder = tls_dir(data_dir)
    return folder / "certificate.pem", folder / "private_key.pem"


def authority_files(data_dir: Path) -> tuple[Path, Path]:
    folder = authority_dir(data_dir)
    return folder / "authority.pem", folder / "authority_key.pem"


def _openssl() -> str:
    found = shutil.which("openssl")
    if not found:
        raise RuntimeError("openssl not found: cannot create the HTTPS certificate")
    return found


def _run(command: list[str]) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(command, check=True, capture_output=True, timeout=OPENSSL_TIMEOUT_S)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"openssl did not finish in {OPENSSL_TIMEOUT_S} s: cannot create the HTTPS certificate") \
            from exc


def _expires(certificate: Path) -> datetime | None:
    """When the first certificate of the file ends (None when unreadable)."""
    try:
        found = subprocess.run([_openssl(), "x509", "-noout", "-enddate", "-in", str(certificate)], check=True,
                               capture_output=True, text=True, timeout=OPENSSL_TIMEOUT_S).stdout.strip()
        return datetime.strptime(found.split("=", 1)[1], "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
    except (OSError, subprocess.SubprocessError, ValueError, IndexError, RuntimeError):
        return None


def _signature(names: list[str], addresses: list[str], local_authority: bool) -> str:
    return ",".join(names + addresses) + ("|authority" if local_authority else "")


def ensure_authority(data_dir: Path) -> tuple[Path, Path]:
    """The local authority (made once; kept when the addresses change: the devices that trust it keep trusting)."""
    certificate, key = authority_files(data_dir)
    if certificate.exists() and key.exists():
        return certificate, key
    authority_dir(data_dir).mkdir(parents=True, exist_ok=True)
    _run([_openssl(), "req", "-x509", "-newkey", "rsa:3072", "-nodes", "-days", str(CERTIFICATE_DAYS),
          "-keyout", str(key), "-out", str(certificate), "-subj", f"/CN={AUTHORITY_NAME} ({socket.gethostname()})",
          "-addext", "basicConstraints=critical,CA:TRUE,pathlen:0",
          "-addext", "keyUsage=critical,keyCertSign,cRLSign",
          "-addext", "subjectKeyIdentifier=hash"])
    protect_secret_file(key)
    logger.info("Local certificate authority created: %s (install it once on each device)", certificate)
    return certificate, key


def _signed(data_dir: Path, certificate: Path, key: Path, names: list[str], addresses: list[str]) -> None:
    """A server certificate for these names and addresses, signed by the local authority; the chain written."""
    authority, authority_key = ensure_authority(data_dir)
    alt_names = ",".join([f"DNS:{n}" for n in names] + [f"IP:{a}" for a in addresses])
    with tempfile.TemporaryDirectory(dir=tls_dir(data_dir)) as scratch:
        request, extensions, leaf = (Path(scratch) / name for name in ("server.csr", "server.ext", "server.pem"))
        _run([_openssl(), "req", "-new", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(request),
              "-subj", "/CN=CarlEgid"])
        extensions.write_text(f"subjectAltName={alt_names}\nbasicConstraints=critical,CA:FALSE\n"
                              "keyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\n"
                              "authorityKeyIdentifier=keyid\nsubjectKeyIdentifier=hash\n")
        _run([_openssl(), "x509", "-req", "-in", str(request), "-CA", str(authority), "-CAkey", str(authority_key),
              "-CAcreateserial", "-CAserial", str(Path(scratch) / "serial"), "-days", str(SERVER_DAYS), "-sha256",
              "-extfile", str(extensions), "-out", str(leaf)])
        certificate.write_text(leaf.read_text() + authority.read_text())    # the chain: server, then authority


def ensure_certificate(data_dir: Path, local_authority: bool = True) -> tuple[Path, Path]:
    """Returns (certificate, key), creating them when missing, when the addresses have changed, when the kind changed
    (self-signed <-> signed by the local authority) or when the signed one is near its end."""
    certificate, key = certificate_files(data_dir)
    names = ["localhost", socket.gethostname()]
    addresses = ["127.0.0.1", *lan_ipv4_addresses()]
    signature = _signature(names, addresses, local_authority)
    marker = tls_dir(data_dir) / "hosts.txt"
    if certificate.exists() and key.exists() and marker.exists() and marker.read_text() == signature:
        ends = _expires(certificate) if local_authority else None
        if not local_authority or ends is None or ends - datetime.now(timezone.utc) > timedelta(days=RENEW_DAYS):
            return certificate, key
    openssl = _openssl()
    tls_dir(data_dir).mkdir(parents=True, exist_ok=True)
    if local_authority:
        _signed(data_dir, certificate, key, names, addresses)
    else:
        alt_names = ",".join([f"DNS:{n}" for n in names] + [f"IP:{a}" for a in addresses])
        _run([openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", str(CERTIFICATE_DAYS),
              "-keyout", str(key), "-out", str(certificate), "-subj", "/CN=CarlEgid",
              "-addext", f"subjectAltName={alt_names}"])
    protect_secret_file(key)                 # chmod 0o600; an owner-only ACL on Windows
    marker.write_text(signature)
    logger.info("HTTPS certificate created for: %s", signature)
    return certificate, key


def authority_certificate(data_dir: Path) -> bytes | None:
    """The PUBLIC certificate of the local authority, to install on a device (None when there is none)."""
    certificate, _ = authority_files(data_dir)
    return certificate.read_bytes() if certificate.exists() else None


def _first_certificate_fingerprint(path: Path) -> str | None:
    """SHA-256 of the first certificate of a PEM file, as browsers show it (AB:CD:...); None without a readable one."""
    import hashlib
    import ssl

    try:
        text = path.read_text(encoding="ascii")
        end = text.index("-----END CERTIFICATE-----") + len("-----END CERTIFICATE-----")
        der = ssl.PEM_cert_to_DER_cert(text[text.index("-----BEGIN CERTIFICATE-----"):end])
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    digest = hashlib.sha256(der).hexdigest().upper()
    return ":".join(digest[i:i + 2] for i in range(0, len(digest), 2))


def certificate_fingerprints(data_dir: Path) -> dict[str, str | None]:
    """The SHA-256 fingerprints a phone can compare before trusting CarlEgid (UNS-22): the server certificate it is
    shown at the LAN address, and the local authority that signed it (None when there is none). Read from the files,
    nothing made or run."""
    return {"server": _first_certificate_fingerprint(certificate_files(data_dir)[0]),
            "authority": _first_certificate_fingerprint(authority_files(data_dir)[0])}


if __name__ == "__main__":
    from engine.core.settings import get_settings

    settings = get_settings()
    if settings.server.tls_enabled:
        ensure_certificate(settings.paths.data_dir, bool(getattr(settings.server, "tls_local_authority", True)))
