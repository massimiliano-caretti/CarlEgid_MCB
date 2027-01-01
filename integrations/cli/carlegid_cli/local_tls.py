"""
Reaching CarlEgid's engine over HTTPS with its own local certificate authority (engine/core/platform/tls.py), from a
client that may run without the engine's code (standard library only; the same file lives in the CLI and in the
Python client, each package stands alone).

    context(base_url, config_dir, engine_dir) -> ssl.SSLContext | None
        http: None. https on this computer (loopback): verified against the local authority, read from the engine
        folder (data/tls/authority/authority.pem) or pinned on first use from GET /api/tls/authority.crt over the
        loopback (trust on first use: the connection never leaves this computer) and kept 0600 in config_dir; an
        engine of before (a self-signed certificate, no authority) is still accepted on loopback only. Another host:
        the system's authorities plus the pinned local one, always verified.
    repin(base_url, config_dir)   the authority downloaded again (it was made anew): once, after a verify failure
    detect(candidates, ...)       the first address whose /api/health answers (https before http on loopback)
"""

from __future__ import annotations

import ipaddress
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

AUTHORITY_ROUTE = "/api/tls/authority.crt"
PINNED_NAME = "authority.pem"
ENGINE_AUTHORITY = Path("data") / "tls" / "authority" / "authority.pem"
PROBE_TIMEOUT_S = 1.5


def is_loopback(host: str) -> bool:
    if host in ("localhost", ""):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def authority_file(config_dir: Path | None, engine_dir: Path | None) -> Path | None:
    """The engine's own authority when its folder is here, else the one pinned in config_dir; None when neither."""
    for candidate in ((Path(engine_dir) / ENGINE_AUTHORITY) if engine_dir else None,
                      (Path(config_dir) / PINNED_NAME) if config_dir else None):
        if candidate is not None and candidate.is_file():
            return candidate
    return None


def _unverified() -> ssl.SSLContext:
    found = ssl.create_default_context()
    found.check_hostname = False
    found.verify_mode = ssl.CERT_NONE
    return found


def repin(base_url: str, config_dir: Path | None) -> Path | None:
    """Download the PUBLIC certificate of the authority over the loopback and keep it 0600 (None when impossible)."""
    parsed = urllib.parse.urlparse(base_url)
    if parsed.scheme != "https" or not is_loopback(parsed.hostname or "") or config_dir is None:
        return None
    try:
        with urllib.request.urlopen(base_url.rstrip("/") + AUTHORITY_ROUTE, timeout=PROBE_TIMEOUT_S,  # noqa: S310
                                    context=_unverified()) as answer:
            pem = answer.read(65536).decode("ascii", "replace")
    except (urllib.error.URLError, OSError, ValueError):
        return None
    if "-----BEGIN CERTIFICATE-----" not in pem or "PRIVATE" in pem:       # only a public certificate is kept
        return None
    target = Path(config_dir) / PINNED_NAME
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="ascii") as handle:
            handle.write(pem)
        target.chmod(0o600)
    except OSError:
        return None
    return target


def context(base_url: str, config_dir: Path | None = None, engine_dir: Path | None = None,
            ca_file: str | Path | None = None) -> ssl.SSLContext | None:
    parsed = urllib.parse.urlparse(base_url)
    if parsed.scheme != "https":
        return None
    loopback = is_loopback(parsed.hostname or "")
    authority = Path(ca_file) if ca_file else authority_file(config_dir, engine_dir)
    if authority is None and loopback:
        authority = repin(base_url, config_dir)
    if loopback:
        if authority is None:                        # an engine of before: its self-signed certificate, here only
            return _unverified()
        return ssl.create_default_context(cafile=str(authority))
    verified = ssl.create_default_context()
    if authority is not None:
        verified.load_verify_locations(cafile=str(authority))
    return verified


def is_certificate_error(exc: BaseException) -> bool:
    reason = getattr(exc, "reason", exc)
    return isinstance(reason, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(reason)


def detect(candidates: list[str], config_dir: Path | None = None, engine_dir: Path | None = None) -> str | None:
    """The first candidate address whose /api/health answers (any HTTP status counts: the engine runs)."""
    for url in dict.fromkeys(candidate.rstrip("/") for candidate in candidates if candidate):
        try:
            with urllib.request.urlopen(url + "/api/health", timeout=PROBE_TIMEOUT_S,       # noqa: S310
                                        context=context(url, config_dir, engine_dir)):
                return url
        except urllib.error.HTTPError:
            return url
        except (urllib.error.URLError, OSError, ValueError):
            continue
    return None


def alternatives(url: str) -> list[str]:
    """The address as given, then the other scheme on the same loopback host and port (https first)."""
    parsed = urllib.parse.urlparse(url)
    if not is_loopback(parsed.hostname or "") or parsed.scheme not in ("http", "https"):
        return [url]
    other = parsed._replace(scheme="http" if parsed.scheme == "https" else "https").geturl()
    return [url, other] if parsed.scheme == "https" else [other, url]


__all__ = ["AUTHORITY_ROUTE", "alternatives", "authority_file", "context", "detect", "is_certificate_error",
           "is_loopback", "repin"]
