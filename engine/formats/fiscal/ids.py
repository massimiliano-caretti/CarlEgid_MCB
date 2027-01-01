"""
Italian tax identifiers: check characters of the Partita IVA and of the Codice Fiscale (DM 23/12/1976, DPR 605/1973).

A correct check character proves only that the code is well formed, not that it exists or belongs to the named
subject (that needs the Agenzia delle Entrate services, which CarlEgid does not call).
"""

from __future__ import annotations

import re

_CF_ODD = {
    **dict(zip("0123456789", (1, 0, 5, 7, 9, 13, 15, 17, 19, 21))),
    **dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ",
               (1, 0, 5, 7, 9, 13, 15, 17, 19, 21, 2, 4, 18, 20, 11, 3, 6, 8, 12, 14, 16, 10, 22, 25, 24, 23))),
}
_CF_EVEN = {**{d: int(d) for d in "0123456789"}, **{c: i for i, c in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ")}}
# 16-character code of a person: letters / digits in their places (omocodia letters LMNPQRSTUV replace digits)
CF_PERSON = re.compile(r"^[A-Z]{6}[0-9LMNPQRSTUV]{2}[ABCDEHLMPRST][0-9LMNPQRSTUV]{2}[A-Z][0-9LMNPQRSTUV]{3}[A-Z]$")


def partita_iva_ok(code: str) -> bool:
    """11 digits whose last one is the Luhn-style check digit of the Partita IVA (also an entity's codice fiscale)."""
    code = (code or "").strip()
    if not re.fullmatch(r"\d{11}", code):
        return False
    digits = [int(c) for c in code]
    odd = sum(digits[0:10:2])
    even = sum(d * 2 - 9 if d * 2 > 9 else d * 2 for d in digits[1:10:2])
    return (10 - (odd + even) % 10) % 10 == digits[10]


def codice_fiscale_ok(code: str) -> bool:
    """A person's 16-character codice fiscale with a correct check letter, or an entity's 11-digit one."""
    code = (code or "").strip().upper()
    if len(code) == 11:
        return partita_iva_ok(code)
    if not CF_PERSON.match(code):
        return False
    total = sum(_CF_ODD[c] for c in code[0:15:2]) + sum(_CF_EVEN[c] for c in code[1:15:2])
    return chr(ord("A") + total % 26) == code[15]


def identifier_problem(code: str, kind: str) -> str:
    """'' when the code is well formed, else a short reason; kind = 'piva' or 'cf'."""
    code = (code or "").strip()
    if not code:
        return ""
    if kind == "piva":
        return "" if partita_iva_ok(code) else f"Partita IVA {code}: wrong length or check digit"
    return "" if codice_fiscale_ok(code) else f"codice fiscale {code}: wrong format or check character"


# --------------------------------------------------------------------------- #
# Privacy: the codes that identify a person are masked in what the model is shown
# --------------------------------------------------------------------------- #

# A person's codice fiscale anywhere in a text (an entity's 11-digit code is public: never masked)
_CF_IN_TEXT = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{6}[0-9LMNPQRSTUVlmnpqrstuv]{2}[ABCDEHLMPRSTabcdehlmprst]"
                         r"[0-9LMNPQRSTUVlmnpqrstuv]{2}[A-Za-z][0-9LMNPQRSTUVlmnpqrstuv]{3}[A-Za-z](?![A-Za-z0-9])")
# An IBAN (2 letters, 2 check digits, 11-30 characters): at least 15 characters, so a VAT number with its country
# prefix (IT + 11 digits) is not one. Written in groups of 4 it is masked only when its check digits are right (the
# groups could otherwise run into the next words).
_IBAN_COMPACT = re.compile(r"(?<![A-Za-z0-9])[A-Z]{2}\d{2}[A-Z0-9]{11,30}(?![A-Za-z0-9])")
_IBAN_GROUPED = re.compile(r"(?<![A-Za-z0-9])[A-Z]{2}\d{2}(?: [A-Z0-9]{4}){2,7}(?: [A-Z0-9]{1,4})?(?![A-Za-z0-9])")


def _mask_middle(value: str, head: int, tail: int) -> str:
    return value[:head] + "*" * (len(value) - head - tail) + value[-tail:]


def _iban_checks(value: str) -> bool:
    digits = "".join(str(int(c, 36)) for c in value[4:] + value[:4])
    return 15 <= len(value) <= 34 and int(digits) % 97 == 1


def _mask_grouped(match: re.Match) -> str:
    text = match.group(0)
    chunks = text.split(" ")
    for cut in (len(chunks), len(chunks) - 1):              # the last chunk may be the next word
        compact = "".join(chunks[:cut])
        if _iban_checks(compact):
            rest = " ".join(chunks[cut:])
            return _mask_middle(compact, 4, 4) + (f" {rest}" if rest else "")
    return text


def mask_personal_ids(text: str) -> str:
    """
    The text with every person's codice fiscale (first 2 and last 3 characters kept) and every IBAN (country,
    check digits and the last 4 characters kept) masked: enough to tell two codes apart, not to use them.
    """
    text = _IBAN_GROUPED.sub(_mask_grouped, text)
    text = _IBAN_COMPACT.sub(lambda m: _mask_middle(m.group(0), 4, 4), text)
    return _CF_IN_TEXT.sub(lambda m: _mask_middle(m.group(0), 2, 3), text)
