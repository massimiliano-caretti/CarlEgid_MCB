"""
Password hashing with scrypt (standard library, resistant to brute-force attacks). The plain-text password is never
stored.

Stored formats (SR26-03):
  scrypt$<salt hex>$<hash hex>                  the first format: fixed parameters N=2^14, r=8, p=1 (16 MiB). Every
                                                release reads it, and it is still what a new password gets while
                                                settings.auth.password_hash_upgrade is off, so the previous release can
                                                read every stored hash (rollback = the switch off)
  scrypt2$<N>$<r>$<p>$<salt hex>$<hash hex>     versioned: the parameters travel with the hash. Read always; written
                                                with OWASP's parameters N=2^17, r=8, p=1 (128 MiB, about 8x the work)
                                                only with the switch on, for a new password and as the re-hash after a
                                                successful sign-in (user_store.py). A hash of this format is never
                                                rewritten to the first one

Parameters read from a stored hash are bounded (BOUNDS): an absurd N / r / p, salt or length is a broken hash (a
failed sign-in), never a crash or a memory blow-up. scrypt's maxmem is set per derivation from its own parameters
(128 * r * (N + p + 2) bytes and a margin: about 16 MiB for the first format, 128 MiB for OWASP's).

Concurrent derivations share a memory budget (DERIVATION_BUDGET_BYTES): parallel sign-ins wait for a slot instead of
exhausting memory (16 derivations of the first format at once, 2 of OWASP's). A derivation takes 30-300 ms of CPU and
must never run on the event loop: the routes call it through asyncio.to_thread; a call on a running loop is logged.

The password is normalised with NFKC before hashing (NIST SP 800-63B-4, password_policy.normalize). A hash made before
the normalisation from a password that NFKC changes (rare: full-width letters, ligatures) still matches: the typed
form is tried as well, and only in that case.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import secrets
import threading
import unicodedata
from dataclasses import dataclass

logger = logging.getLogger(__name__)

LEGACY_SCHEME = "scrypt"
SCHEME = "scrypt2"
SCRYPT_N = 2 ** 14                 # the first format's fixed parameters
SCRYPT_R = 8
SCRYPT_P = 1
OWASP_N = 2 ** 17                  # OWASP Password Storage Cheat Sheet: scrypt N=2^17, r=8, p=1
OWASP_R = 8
OWASP_P = 1
SALT_BYTES = 16
KEY_BYTES = 32
MAXMEM_MARGIN = 1024 * 1024
DERIVATION_BUDGET_BYTES = 256 * 1024 * 1024      # the memory every derivation running at once may hold together


@dataclass(frozen=True)
class Bounds:
    """What a stored hash may ask for; anything outside is a broken hash, not a derivation."""

    min_log2_n: int = 10
    max_log2_n: int = 20
    max_r: int = 16
    max_p: int = 4
    max_memory: int = 256 * 1024 * 1024          # one derivation's scrypt memory, 128 * r * (N + p + 2)
    max_work: int = 2 * OWASP_N * OWASP_R * OWASP_P   # N * r * p: at most twice OWASP's time
    salt_bytes: tuple[int, int] = (8, 64)
    key_bytes: tuple[int, int] = (16, 64)


BOUNDS = Bounds()


@dataclass(frozen=True)
class Parsed:
    n: int
    r: int
    p: int
    salt: bytes
    digest: bytes
    legacy: bool


def memory_bytes(n: int, r: int, p: int) -> int:
    """scrypt's working memory for these parameters (OpenSSL's own estimate: V and B)."""
    return 128 * r * (n + p + 2)


class _MemoryBudget:
    """A counting gate on the memory of the derivations running at once (a weighted semaphore)."""

    def __init__(self, budget: int):
        self.budget = budget
        self.in_use = 0
        self.peak = 0
        self._condition = threading.Condition()

    def acquire(self, amount: int) -> int:
        amount = min(amount, self.budget)              # a derivation larger than the budget runs alone
        with self._condition:
            while self.in_use and self.in_use + amount > self.budget:
                self._condition.wait()
            self.in_use += amount
            self.peak = max(self.peak, self.in_use)
        return amount

    def release(self, amount: int) -> None:
        with self._condition:
            self.in_use -= amount
            self._condition.notify_all()


_budget = _MemoryBudget(DERIVATION_BUDGET_BYTES)


_warned_on_loop: list[bool] = []


def _warn_on_event_loop() -> None:
    """Logs (once per process, with the caller's stack) a derivation started on a running event loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    if not _warned_on_loop:
        _warned_on_loop.append(True)
        logger.warning("scrypt derivation on the event loop: call it through asyncio.to_thread", stack_info=True)


def _derive(password: str, salt: bytes, n: int = SCRYPT_N, r: int = SCRYPT_R, p: int = SCRYPT_P,
            length: int = KEY_BYTES) -> bytes:
    _warn_on_event_loop()
    need = memory_bytes(n, r, p)
    held = _budget.acquire(need)
    try:
        return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=length,
                              maxmem=need + MAXMEM_MARGIN)
    finally:
        _budget.release(held)


def normalize(password: str) -> str:
    return unicodedata.normalize("NFKC", password or "")


def hash_password(password: str, upgrade: bool = False) -> str:
    """The stored form of a new password: the first format, or OWASP's scrypt2 with `upgrade` (the setting)."""
    salt = secrets.token_bytes(SALT_BYTES)
    text = normalize(password)
    if not upgrade:
        return f"{LEGACY_SCHEME}${salt.hex()}${_derive(text, salt).hex()}"
    digest = _derive(text, salt, OWASP_N, OWASP_R, OWASP_P)
    return f"{SCHEME}${OWASP_N}${OWASP_R}${OWASP_P}${salt.hex()}${digest.hex()}"


def _hex(value: str, limits: tuple[int, int]) -> bytes | None:
    try:
        data = bytes.fromhex(value)
    except ValueError:                       # corrupted stored hash: a failed sign-in, not a server error
        return None
    return data if limits[0] <= len(data) <= limits[1] else None


def _number(value: str) -> int | None:
    return int(value) if value.isascii() and value.isdigit() and len(value) <= 9 else None


def parse(stored: str) -> Parsed | None:
    """The parameters of a stored hash, or None when it is broken or asks for more than BOUNDS allow."""
    parts = (stored or "").split("$")
    if len(parts) == 3 and parts[0] == LEGACY_SCHEME:
        salt, digest = _hex(parts[1], (1, BOUNDS.salt_bytes[1])), _hex(parts[2], (1, BOUNDS.key_bytes[1]))
        if salt is None or digest is None:
            return None
        return Parsed(SCRYPT_N, SCRYPT_R, SCRYPT_P, salt, digest, legacy=True)
    if len(parts) != 6 or parts[0] != SCHEME:
        return None
    n, r, p = (_number(part) for part in parts[1:4])
    if n is None or r is None or p is None or n & (n - 1) or not (
            2 ** BOUNDS.min_log2_n <= n <= 2 ** BOUNDS.max_log2_n and 1 <= r <= BOUNDS.max_r
            and 1 <= p <= BOUNDS.max_p):
        return None
    if memory_bytes(n, r, p) > BOUNDS.max_memory or n * r * p > BOUNDS.max_work:
        return None
    salt, digest = _hex(parts[4], BOUNDS.salt_bytes), _hex(parts[5], BOUNDS.key_bytes)
    if salt is None or digest is None:
        return None
    return Parsed(n, r, p, salt, digest, legacy=False)


def verify_password(password: str, stored: str) -> bool:
    """Constant-time comparison (does not reveal how 'close' the password is); a broken hash is False."""
    parsed = parse(stored)
    if parsed is None:
        return False
    typed = password or ""
    normalized = normalize(typed)
    for candidate in (normalized, typed) if normalized != typed else (typed,):
        if hmac.compare_digest(_derive(candidate, parsed.salt, parsed.n, parsed.r, parsed.p, len(parsed.digest)),
                               parsed.digest):
            return True
    return False


def needs_upgrade(stored: str) -> bool:
    """True when the stored hash is weaker than OWASP's parameters (the re-hash after a sign-in, switch on)."""
    parsed = parse(stored)
    if parsed is None:
        return False
    return parsed.legacy or parsed.n * parsed.r * parsed.p < OWASP_N * OWASP_R * OWASP_P or parsed.n < OWASP_N


def budget_peak() -> int:
    """The most derivation memory ever held at once in this process (tests, diagnostics)."""
    return _budget.peak


__all__ = ["BOUNDS", "DERIVATION_BUDGET_BYTES", "OWASP_N", "SCHEME", "budget_peak", "hash_password", "memory_bytes",
           "needs_upgrade", "normalize", "parse", "verify_password"]
