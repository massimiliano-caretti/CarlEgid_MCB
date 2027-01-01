"""Finds customers that are the same person (same e-mail or same phone)."""

from __future__ import annotations

from collections import defaultdict

from dedup.normalize import normalize_email, normalize_phone


def same_customer(a: dict, b: dict) -> bool:
    email_a, email_b = normalize_email(a.get("email")), normalize_email(b.get("email"))
    if email_a and email_a == email_b:
        return True
    phone_a, phone_b = normalize_phone(a.get("phone")), normalize_phone(b.get("phone"))
    return bool(phone_a) and phone_a == phone_b


def find_duplicates(records: list[dict]) -> list[tuple[int, int]]:
    """All pairs (i, j) with i < j of records that match, sorted."""
    groups: dict[tuple[str, str], list[int]] = defaultdict(list)
    for index, record in enumerate(records):
        email = normalize_email(record.get("email"))
        phone = normalize_phone(record.get("phone"))
        if email:
            groups[("e", email)].append(index)
        if phone:
            groups[("p", phone)].append(index)
    pairs = set()
    for members in groups.values():
        for a in range(len(members)):
            for b in range(a + 1, len(members)):
                pairs.add((members[a], members[b]))
    return sorted(pairs)


def unique_records(records: list[dict]) -> list[dict]:
    """The records whose normalized e-mail was not seen before (records without e-mail are kept), in order."""
    seen: set[str] = set()
    result = []
    for record in records:
        key = normalize_email(record.get("email"))
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        result.append(record)
    return result
