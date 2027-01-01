"""
Time-based one-time passwords (RFC 6238), the second step of two-step sign-in.

Standard parameters (SHA-1, 6 digits, 30 seconds), compatible with Google
Authenticator, Aegis, Authy, 1Password and similar apps. No external dependency.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

DIGITS = 6
PERIOD_S = 30
ISSUER = "CarlEgid"
ASCII_DIGITS = frozenset("0123456789")


def new_secret() -> str:
    """Random 160-bit secret in Base32 (the form authenticator apps expect)."""
    return base64.b32encode(secrets.token_bytes(20)).decode()


def code_at(secret: str, counter: int) -> str:
    key = base64.b32decode(secret.upper() + "=" * (-len(secret) % 8))
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(number % 10 ** DIGITS).zfill(DIGITS)


def matching_counter(secret: str, code: str, window: int = 1, now: float | None = None) -> int | None:
    """
    Time step of the code when it is valid now or within `window` periods (clock drift between phone and computer),
    None otherwise. Callers that sign in remember it, so the same code cannot be used twice.
    """
    # ASCII digits only: str.isdigit() accepts other scripts' digits ("١٢٣"), which compare_digest refuses (TypeError)
    digits = "".join(ch for ch in (code or "") if ch in ASCII_DIGITS)
    if len(digits) != DIGITS or not secret:
        return None
    counter = int((now if now is not None else time.time()) // PERIOD_S)
    for shift in range(-window, window + 1):
        if hmac.compare_digest(code_at(secret, counter + shift), digits):
            return counter + shift
    return None


def verify(secret: str, code: str, window: int = 1, now: float | None = None) -> bool:
    """True when the code is valid now or within `window` periods (clock drift between phone and computer)."""
    return matching_counter(secret, code, window, now) is not None


def provisioning_uri(secret: str, username: str) -> str:
    """otpauth:// address encoded in the QR code shown during setup."""
    label = quote(f"{ISSUER}:{username}")
    return f"otpauth://totp/{label}?secret={secret}&issuer={ISSUER}&digits={DIGITS}&period={PERIOD_S}"
