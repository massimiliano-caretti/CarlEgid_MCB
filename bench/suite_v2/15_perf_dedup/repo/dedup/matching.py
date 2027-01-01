"""Finds customers that are the same person (same e-mail or same phone)."""

from __future__ import annotations

from dedup.normalize import normalize_email, normalize_phone


def same_customer(a: dict, b: dict) -> bool:
    email_a, email_b = normalize_email(a.get("email")), normalize_email(b.get("email"))
    if email_a and email_a == email_b:
        return True
    phone_a, phone_b = normalize_phone(a.get("phone")), normalize_phone(b.get("phone"))
    return bool(phone_a) and phone_a == phone_b


def find_duplicates(records: list[dict]) -> list[tuple[int, int]]:
    """All pairs (i, j) with i < j of records that match, sorted."""
    pairs = []
    for i in range(len(records)):
        for j in range(i + 1, len(records)):
            if same_customer(records[i], records[j]):
                pairs.append((i, j))
    return pairs


def unique_records(records: list[dict]) -> list[dict]:
    """The records whose normalized e-mail was not seen before (records without e-mail are kept), in order."""
    seen: list[str] = []
    result = []
    for record in records:
        key = normalize_email(record.get("email"))
        if key and key in seen:
            continue
        if key:
            seen.append(key)
        result.append(record)
    return result
