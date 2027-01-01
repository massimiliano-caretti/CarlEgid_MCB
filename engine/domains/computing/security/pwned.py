"""
Password exposure check through the Have I Been Pwned "Pwned Passwords" range API (k-anonymity).

The password is hashed here (SHA-1, upper-case hex); ONLY the first 5 characters of the hash are sent
(GET https://api.pwnedpasswords.com/range/<5 chars>, with the Add-Padding header so the answer size reveals nothing);
the API returns every hash suffix of that range with its count, and the match is done HERE. The password, its full
hash and the suffix never leave the computer and are never written to a log or a result.
"""

from __future__ import annotations

import hashlib
import re

RANGE_URL = "https://api.pwnedpasswords.com/range/{prefix}"
HASH = re.compile(r"^[0-9A-Fa-f]{40}$")


def sha1_hex(password: str) -> str:
    return hashlib.sha1(password.encode("utf-8")).hexdigest().upper()


def split_hash(full_hash: str) -> tuple[str, str]:
    """(prefix of 5 characters sent, suffix of 35 kept here)."""
    value = full_hash.strip().upper()
    if not HASH.match(value):
        raise ValueError("not a SHA-1 hash (40 hexadecimal characters)")
    return value[:5], value[5:]


def count_in_range(body: str, suffix: str) -> int:
    """The number of breaches of the suffix in the range answer ('SUFFIX:COUNT' lines; padding lines count 0)."""
    wanted = suffix.strip().upper()
    for line in (body or "").splitlines():
        found, _, count = line.strip().partition(":")
        if found.upper() == wanted:
            try:
                return int(count.strip())
            except ValueError:
                return 0
    return 0
