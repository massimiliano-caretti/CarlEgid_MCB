"""
Personal data redaction of the datasets (engine/security/privacy/pii.py): e-mails, phones, IBAN, fiscal codes and
known names become placeholder tokens and are counted; code, dates, ids and numbers of other shapes are left alone.
"""

from __future__ import annotations

import pytest

from engine.security.privacy.pii import EMAIL, PHONE, PiiRedactor, clean_names
from engine.security.privacy.sensitive import FISCAL_CODE, IBAN, NAME, mask_identifiers

IBAN_OK = "IT60 X054 2811 1010 0000 0123 456"
FISCAL = "RSSMRA85T10A562S"


@pytest.mark.parametrize("text, kind", [
    ("write to mario.rossi@gmail.com today", EMAIL),
    ("call +39 333 123 4567", PHONE),
    ("call 333 1234567", PHONE),
    ("call 3331234567", PHONE),
    ("office 06 1234 5678", PHONE),
    ("US (555) 123-4567", PHONE),
    (f"pay to {IBAN_OK}", IBAN),
    (f"codice fiscale {FISCAL}", FISCAL_CODE),
])
def test_each_kind_is_masked_and_counted(text, kind):
    redactor = PiiRedactor()
    clean = redactor.text(text)
    assert f"[{kind} masked]" in clean and redactor.counts == {kind: 1}


@pytest.mark.parametrize("text", [
    "dates 03-10-2026 and 2026-10-21 at 12:00", "ip 192.168.0.1, port 8780", "ts 1729500000, 000123456",
    "x = 3.14159; size 3000000 bytes; v3.12.4", "12 passed in 0.03s", "matrix 300 1000 2000",
    "bench@example.invalid and noreply@example.com", "def max(a): return Admin(a)",
])
def test_code_dates_and_other_numbers_are_left_alone(text):
    redactor = PiiRedactor(["Admin"])
    assert redactor.text(text) == text and redactor.total == 0


def test_known_names_full_any_case_and_parts_with_their_capital():
    redactor = PiiRedactor(["Mario Rossi", "Anna Bianchi", "Guest"])
    clean = redactor.text("Mario Rossi wrote to MARIO ROSSI; Rossi agreed; rossi_index stays; Bianchi too")
    assert "Rossi" not in clean and "MARIO" not in clean and "Bianchi" not in clean
    assert "rossi_index" in clean                                       # a lower-case code name is no person
    assert clean.count("[name masked]") == 4 and redactor.counts == {NAME: 4}


def test_clean_names_drops_generic_accounts_and_duplicates():
    assert clean_names(["Admin", " Mario  Rossi ", "mario rossi", "x", "", None, "1234"]) == ["Mario Rossi"]


def test_mask_identifiers_limited_to_some_kinds():
    text = f"Nome: Mario Rossi, IBAN {IBAN_OK}, CF {FISCAL}, born on 01/01/1980"
    limited = mask_identifiers(text, kinds=(IBAN, FISCAL_CODE))
    assert "Mario Rossi" in limited.text and "01/01/1980" in limited.text
    assert limited.counts == {IBAN: 1, FISCAL_CODE: 1}
    full = mask_identifiers(text)
    assert "Mario Rossi" not in full.text and "01/01/1980" not in full.text
