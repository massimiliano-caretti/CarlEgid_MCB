"""
TLS of every mail connection (IMAP and SMTP, password and OAuth2 logins alike). Owner decision 2026-10-29.

Why: on Python 3.12 imaplib.IMAP4_SSL, smtplib.SMTP_SSL and SMTP.starttls() without an explicit context use
ssl._create_stdlib_context(), which does NOT verify the server's certificate: the mail password (or the bearer token)
could be handed to any server that answers on the address. Every mail connection therefore gets the context of
mail_ssl_context(): ssl.create_default_context() (the system's certificate authorities, check_hostname on,
CERT_REQUIRED).

A mail server with a self-signed or private-CA certificate: `email.ca_file` names a PEM file (the server's
certificate or its CA) trusted IN ADDITION to the system's authorities (context.load_verify_locations). There is no
"accept every certificate" switch, by design.

A refused certificate becomes a MailCertificateError (an OSError, so every caller that already reports connection
failures reports it too) naming the host, the port, the reason and the fix; it never contains a password or a token:
the handshake happens before any login.

Plain text: no mail path of CarlEgid connects without TLS (IMAP is always TLS from the start; SMTP is TLS from the
start or STARTTLS, and smtplib refuses to go on when the server does not offer STARTTLS), so there is no plain-text
login to warn about. An unknown `smtp_security` value falls back to TLS from the start (the doctor says so).
"""

from __future__ import annotations

import contextlib
import imaplib
import smtplib
import ssl
from pathlib import Path
from typing import Any, Iterator

SMTP_SECURITY_VALUES = ("auto", "ssl", "starttls")
FIX_HINT = "set email.ca_file to trust a private certificate"


class MailCertificateError(ConnectionError):
    """The mail server's certificate was not verified (or the trusted certificate file could not be read)."""


def ca_file(settings: Any) -> str:
    """The account's extra trusted certificate file (`ca_file`), "" when none."""
    return str(getattr(settings, "ca_file", "") or "").strip()


def mail_ssl_context(settings: Any = None) -> ssl.SSLContext:
    """A verifying context: system CAs, check_hostname on, CERT_REQUIRED, plus the account's `ca_file` when set."""
    context = ssl.create_default_context()
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    extra = ca_file(settings)
    if extra:
        path = Path(extra).expanduser()
        if not path.is_file():
            raise MailCertificateError(f"email.ca_file {path} not found: name a PEM file with the mail server's "
                                       "certificate or its CA")
        try:
            context.load_verify_locations(cafile=str(path))
        except (ssl.SSLError, ValueError, OSError) as exc:
            raise MailCertificateError(f"email.ca_file {path} is not a readable PEM certificate: "
                                       f"{getattr(exc, 'reason', None) or exc}") from None
    return context


def _reason(exc: ssl.SSLError) -> str:
    return str(getattr(exc, "verify_message", "") or getattr(exc, "reason", "") or exc)


@contextlib.contextmanager
def explained(host: str, port: int, settings: Any = None) -> Iterator[None]:
    """Turns a certificate failure of the handshake inside it into a clear MailCertificateError."""
    try:
        yield
    except ssl.SSLCertVerificationError as exc:
        extra = ca_file(settings)
        trusted = f" (also trusting email.ca_file {extra})" if extra else ""
        raise MailCertificateError(
            f"mail server {host}:{port}: certificate not verified{trusted}: {_reason(exc)}. The connection was "
            f"closed before any login; if this server uses a self-signed or private certificate, {FIX_HINT} "
            "(a PEM file with its certificate or CA)") from None


def imap_ssl(host: str, port: int, settings: Any = None, timeout: float | None = None,
             context: ssl.SSLContext | None = None) -> imaplib.IMAP4_SSL:
    """An IMAP connection over verified TLS, not yet signed in."""
    context = context or mail_ssl_context(settings)
    with explained(host, port, settings):
        return imaplib.IMAP4_SSL(host, port, timeout=timeout, ssl_context=context)


def smtp_ssl(host: str, port: int, settings: Any = None, timeout: float | None = None,
             context: ssl.SSLContext | None = None) -> smtplib.SMTP_SSL:
    """An SMTP connection with verified TLS from the start, not yet signed in."""
    context = context or mail_ssl_context(settings)
    with explained(host, port, settings):
        return smtplib.SMTP_SSL(host, port, timeout=timeout, context=context)


def smtp_starttls(host: str, port: int, settings: Any = None, timeout: float | None = None,
                  context: ssl.SSLContext | None = None) -> smtplib.SMTP:
    """An SMTP connection upgraded with STARTTLS (verified), not yet signed in; closed on any failure."""
    context = context or mail_ssl_context(settings)
    smtp = smtplib.SMTP(host, port, timeout=timeout)
    try:
        with explained(host, port, settings):
            smtp.starttls(context=context)
    except BaseException:
        smtp.close()
        raise
    return smtp


def status(settings: Any) -> tuple[str, str]:
    """(state, detail) for the doctor: verified | custom_ca | ca_missing | ca_invalid, plus an smtp_security note."""
    extra = ca_file(settings)
    security = str(getattr(settings, "smtp_security", "auto") or "auto").lower()
    note = "" if security in SMTP_SECURITY_VALUES else \
        f"; unknown smtp_security '{security}': TLS from the start is used"
    if not extra:
        return "verified", "certificates verified (the system's authorities)" + note
    try:
        mail_ssl_context(settings)
    except MailCertificateError as exc:
        return ("ca_missing" if "not found" in str(exc) else "ca_invalid"), str(exc) + note
    return "custom_ca", f"certificates verified, also trusting email.ca_file {extra}" + note
