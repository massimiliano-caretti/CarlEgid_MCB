"""
Password hashing with scrypt (standard library, resistant to brute-force attacks).

Stored format: "scrypt$<hexadecimal salt>$<hexadecimal hash>".
The plain-text password is never stored.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

SCRYPT_N = 2 ** 14
SCRYPT_R = 8
SCRYPT_P = 1
SALT_BYTES = 16
KEY_BYTES = 32


def _derive(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=KEY_BYTES)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(SALT_BYTES)
    return f"scrypt${salt.hex()}${_derive(password, salt).hex()}"


def verify_password(password: str, stored: str) -> bool:
    """Constant-time comparison (does not reveal how 'close' the password is)."""
    try:
        scheme, salt_hex, hash_hex = stored.split("$")
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    try:
        salt = bytes.fromhex(salt_hex)
    except ValueError:                       # corrupted stored hash: a failed sign-in, not a server error
        return False
    # As bytes: compare_digest refuses str with non-ASCII characters (a corrupted hash would be a TypeError)
    return hmac.compare_digest(_derive(password, salt).hex().encode(), hash_hex.encode("utf-8", "replace"))
