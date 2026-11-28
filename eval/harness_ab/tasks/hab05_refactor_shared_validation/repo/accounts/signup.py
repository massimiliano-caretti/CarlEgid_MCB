import re

_EMAIL = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$")


def _email_ok(address: str) -> bool:
    return bool(_EMAIL.match(address.strip()))


def register(users: dict, name: str, email: str) -> dict:
    """Adds a user; the e-mail must be valid and not used yet (case-insensitive)."""
    if not _email_ok(email):
        raise ValueError("invalid e-mail address")
    key = email.strip().lower()
    if key in users:
        raise ValueError("e-mail already registered")
    users[key] = {"name": name.strip(), "email": key}
    return users[key]
