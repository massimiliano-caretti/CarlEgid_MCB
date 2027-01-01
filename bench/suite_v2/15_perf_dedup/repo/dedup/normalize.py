from __future__ import annotations

import re

GMAIL_DOMAINS = {"gmail.com", "googlemail.com"}


def normalize_email(email: str | None) -> str:
    """Lower case, no '+tag'; gmail ignores dots in the local part. '' when missing or malformed."""
    if not email or "@" not in email:
        return ""
    local, _, domain = email.strip().lower().rpartition("@")
    local = local.split("+", 1)[0]
    if domain in GMAIL_DOMAINS:
        local, domain = local.replace(".", ""), "gmail.com"
    return f"{local}@{domain}" if local and domain else ""


def normalize_phone(phone: str | None) -> str:
    """Digits only, last 10 digits (drops the country prefix); '' when shorter than 6 digits."""
    digits = re.sub(r"\D", "", phone or "")
    return digits[-10:] if len(digits) >= 6 else ""
