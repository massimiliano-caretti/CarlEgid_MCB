"""
Personal data redaction of text that leaves the conversation store as a dataset (the trajectory export of the
fine-tuning, scripts/training/export_trajectories.py, decision D110): e-mail addresses, phone numbers, IBAN, Italian
fiscal codes and the names of known people become placeholder tokens.

    redactor = PiiRedactor(names=["Mario Rossi"])
    clean = redactor.text("write to mario@mail.it or +39 333 123 4567, Mario Rossi")
    redactor.counts        # {"e-mail": 1, "phone": 1, "name": 1}: everything masked so far, by kind

Placeholders are the confidential-data tokens of sensitive.py (mask_token: "[e-mail masked]", "[IBAN masked]"...).
IBAN (checksum verified) and fiscal codes reuse sensitive.mask_identifiers; its name-after-a-label and birth-date
guesses are not applied, since source code is full of "name: Value" that is no person. Names: a known full name
anywhere (any case); a single part of it (first name, surname) of MIN_NAME_PART letters or more only with its capital
letter, so "Rossi" goes and "rossi_index" stays. Phones: an international number (+ and 8-15 digits), an Italian
mobile (3xx, 9-10 digits) or landline (0x, 9-11 digits) with or without separators, a (555) 123-4567 form; digit
runs of other shapes (ids, timestamps, dates, sizes) are left alone.
"""

from __future__ import annotations

import re
from typing import Iterable

from engine.security.privacy.sensitive import FISCAL_CODE, IBAN, NAME, mask_identifiers, mask_token

EMAIL, PHONE = "e-mail", "phone"
PII_KINDS = (EMAIL, PHONE, IBAN, FISCAL_CODE, NAME)
MIN_NAME_PART = 4
# Placeholder accounts that are no person's name
GENERIC_NAMES = frozenset({"admin", "administrator", "guest", "user", "owner", "root", "test", "me", "you"})
RESERVED_MAIL_DOMAINS = re.compile(r"(?:^|\.)(?:example\.(?:com|org|net)|example|invalid|test|localhost)$", re.I)

_EMAIL = re.compile(r"(?<![\w.%+-])[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})(?![\w-])")
_INTERNATIONAL = re.compile(r"(?<![\w+])\+[1-9]\d{0,2}(?:[ .-]?\(?\d{1,5}\)?){1,5}(?![\w]|[.-]\d)")
_NATIONAL = re.compile(r"(?<![\w.+-])(?:\(\d{3}\)[ -]?\d{3}-\d{4}"                      # (555) 123-4567
                       r"|3\d{2}(?:[ .-]?\d{3}[ .-]?\d{3,4}|[ .-]?\d{6,7})"               # Italian mobile
                       r"|0[1-9]\d{0,3}[ .-]?\d{2,4}(?:[ .-]?\d{2,4}){0,2})"              # Italian landline
                       r"(?![\w]|[.-]\d)")
PHONE_DIGITS = {"+": (8, 15), "(": (10, 10), "3": (9, 10), "0": (9, 11)}


# --------------------------------------------------------------------------- #
# Redactor
# --------------------------------------------------------------------------- #

class PiiRedactor:
    """Masks the personal data of every text it is given and counts what it masked, by kind."""

    def __init__(self, names: Iterable[str] = ()):
        self.counts: dict[str, int] = {}
        self._full, self._parts = _name_patterns(names)

    def text(self, value: str) -> str:
        if not value:
            return value
        value = _EMAIL.sub(self._email, value)
        identifiers = mask_identifiers(value, kinds=(IBAN, FISCAL_CODE))
        for kind, count in identifiers.counts.items():
            self._count(kind, count)
        value = _NATIONAL.sub(self._phone, _INTERNATIONAL.sub(self._phone, identifiers.text))
        for pattern in (self._full, self._parts):
            if pattern is not None:
                value, hits = pattern.subn(mask_token(NAME), value)
                self._count(NAME, hits)
        return value

    @property
    def total(self) -> int:
        return sum(self.counts.values())

    def _count(self, kind: str, hits: int) -> None:
        if hits:
            self.counts[kind] = self.counts.get(kind, 0) + hits

    def _email(self, match: re.Match) -> str:
        if RESERVED_MAIL_DOMAINS.search(match.group(1)):
            return match.group(0)
        self._count(EMAIL, 1)
        return mask_token(EMAIL)

    def _phone(self, match: re.Match) -> str:
        found = match.group(0)
        low, high = PHONE_DIGITS[found[0]]
        if not low <= sum(ch.isdigit() for ch in found) <= high:
            return found
        self._count(PHONE, 1)
        return mask_token(PHONE)


# --------------------------------------------------------------------------- #
# Names
# --------------------------------------------------------------------------- #

def clean_names(names: Iterable[str]) -> list[str]:
    """The distinct person names of a list: trimmed, generic account words and one-letter tokens left out."""
    out: dict[str, str] = {}
    for raw in names:
        name = " ".join(str(raw or "").split())
        if len(name) >= 3 and name.lower() not in GENERIC_NAMES and not name.isdigit():
            out.setdefault(name.lower(), name)
    return list(out.values())


def _name_patterns(names: Iterable[str]) -> tuple[re.Pattern | None, re.Pattern | None]:
    """(full names, any case; single parts with their capital) as two alternations, longest first."""
    full = sorted(clean_names(names), key=len, reverse=True)
    parts = sorted({part for name in full for part in name.split() if len(part) >= MIN_NAME_PART
                    and part[0].isupper() and part.lower() not in GENERIC_NAMES}, key=len, reverse=True)

    def alternation(items: list[str], flags: int) -> re.Pattern | None:
        if not items:
            return None
        return re.compile(r"(?<![\w])(?:" + "|".join(re.escape(item) for item in items) + r")(?![\w])", flags)

    return alternation(full, re.IGNORECASE), alternation(parts, 0)
