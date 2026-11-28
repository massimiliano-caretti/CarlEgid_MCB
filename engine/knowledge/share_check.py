"""
Sensitive-data check before a document collection is shared with other users.

When the owner of a collection is about to share it, the indexed text of its files is scanned for:
  secret     what the secret scanner finds (keys, tokens, passwords) plus the places the indexer already redacted
             ("[REDACTED secret]": the ORIGINAL file still holds the secret, and a member can open the file)
  email      e-mail addresses
  phone      international numbers (+39 ..., 0039 ...) and Italian mobile numbers (3xx xxx xxxx)
  iban       IBANs whose check digits are valid (mod 97)
  tax_code   Italian tax codes (codice fiscale) whose check letter is valid

The result lists the files with matches (kind, count, a masked sample), so the owner can exclude them from the
collection before sharing. It is computed on request, at share time only: nothing is classified at indexing time
(rejected before: cost and false alarms on every document).
"""

from __future__ import annotations

import re
from typing import Any, Iterable

from engine.coding.verification.security.secret_scan import REDACTED, scan_secrets

KIND_SECRET, KIND_EMAIL, KIND_PHONE, KIND_IBAN, KIND_TAX_CODE = "secret", "email", "phone", "iban", "tax_code"
KINDS = (KIND_SECRET, KIND_EMAIL, KIND_PHONE, KIND_IBAN, KIND_TAX_CODE)
MAX_FILES = 300                     # files listed (the total is reported anyway)

EMAIL = re.compile(r"(?<![\w.+-])[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63})*\.[A-Za-z]{2,24}(?![\w-])")
PHONE = re.compile(r"(?<![\w+])(?:(?:\+|00)[1-9]\d{0,2}[ .-]?(?:\(\d{1,4}\)[ .-]?)?\d{2,4}(?:[ .-]?\d{2,4}){1,4}"
                   r"|3\d{2}[ .-]?\d{3}[ .-]?\d{3,4})(?![\w])")
IBAN = re.compile(r"(?<![A-Z0-9])[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?(?![A-Z0-9])")
TAX_CODE = re.compile(r"(?<![A-Z0-9])[A-Z]{6}[0-9LMNPQRSTUV]{2}[ABCDEHLMPRST][0-9LMNPQRSTUV]{2}[A-Z][0-9LMNPQRSTUV]{3}[A-Z]"
                      r"(?![A-Z0-9])", re.IGNORECASE)

# Check letter of the Italian tax code: values of the characters in odd (1st, 3rd...) and even positions
_ODD = dict(zip("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                [1, 0, 5, 7, 9, 13, 15, 17, 19, 21, 1, 0, 5, 7, 9, 13, 15, 17, 19, 21, 2, 4, 18, 20, 11, 3, 6, 8, 12, 14,
                 16, 10, 22, 25, 24, 23]))
_EVEN = {**{str(d): d for d in range(10)}, **{chr(ord("A") + i): i for i in range(26)}}


def tax_code_valid(code: str) -> bool:
    code = code.upper()
    if len(code) != 16:
        return False
    total = sum(_ODD[c] if i % 2 == 0 else _EVEN[c] for i, c in enumerate(code[:15]))
    return chr(ord("A") + total % 26) == code[15]


def iban_valid(text: str) -> bool:
    compact = text.replace(" ", "").upper()
    if not 15 <= len(compact) <= 34:
        return False
    rearranged = compact[4:] + compact[:4]
    try:
        return int("".join(str(int(char, 36)) for char in rearranged)) % 97 == 1
    except ValueError:
        return False


def _phone_ok(value: str) -> bool:
    digits = re.sub(r"\D", "", value)
    return 9 <= len(digits) <= 15


def _mask(value: str) -> str:
    value = value.strip()
    if len(value) <= 6:
        return "*" * len(value)
    return f"{value[:2]}{'*' * min(len(value) - 4, 8)}{value[-2:]}"


def find_sensitive(text: str) -> dict[str, list[str]]:
    """{kind: [masked samples]} of the sensitive data in a text (empty dict when there is none)."""
    found: dict[str, list[str]] = {}
    if not text:
        return found

    def add(kind: str, sample: str) -> None:
        found.setdefault(kind, []).append(sample)

    for _ in range(text.count(REDACTED)):
        add(KIND_SECRET, REDACTED)
    for hit in scan_secrets(text, "", allow_fixtures=False):
        add(KIND_SECRET, hit.masked)
    for match in EMAIL.finditer(text):
        add(KIND_EMAIL, _mask(match.group(0)))
    taken: list[tuple[int, int]] = []            # IBANs and tax codes: their digits are not phone numbers
    for match in IBAN.finditer(text.upper()):
        if iban_valid(match.group(0)):
            add(KIND_IBAN, _mask(match.group(0).replace(" ", "")))
            taken.append(match.span())
    for match in TAX_CODE.finditer(text):
        if tax_code_valid(match.group(0)):
            add(KIND_TAX_CODE, _mask(match.group(0).upper()))
            taken.append(match.span())
    for match in PHONE.finditer(text):
        start, end = match.span()
        if _phone_ok(match.group(0)) and not any(a < end and start < b for a, b in taken):
            add(KIND_PHONE, _mask(match.group(0)))
    return found


def scan_files(rows: Iterable[tuple[str, str]], excluded: set[str] | None = None) -> dict[str, Any]:
    """
    rows: (file path, chunk text) of a collection. Returns {"files": [{"path", "kinds": {kind: count},
    "samples": [...], "excluded"}], "files_with_matches", "scanned_files"}; files with the most matches first.
    """
    per_file: dict[str, dict[str, Any]] = {}
    scanned: set[str] = set()
    for path, text in rows:
        scanned.add(path)
        found = find_sensitive(text or "")
        if not found:
            continue
        entry = per_file.setdefault(path, {"path": path, "kinds": {}, "samples": []})
        for kind, samples in found.items():
            entry["kinds"][kind] = entry["kinds"].get(kind, 0) + len(samples)
            for sample in samples:
                if len(entry["samples"]) < 3 and sample not in entry["samples"]:
                    entry["samples"].append(sample)
    files = sorted(per_file.values(), key=lambda f: (-sum(f["kinds"].values()), f["path"]))
    for entry in files:
        entry["excluded"] = entry["path"] in (excluded or set())
    return {"files": files[:MAX_FILES], "files_with_matches": len(files), "scanned_files": len(scanned)}
