from accounts.validation import is_valid_email


def register(users: dict, name: str, email: str) -> dict:
    """Adds a user; the e-mail must be valid and not used yet (case-insensitive)."""
    if not is_valid_email(email):
        raise ValueError("invalid e-mail address")
    key = email.strip().lower()
    if key in users:
        raise ValueError("e-mail already registered")
    users[key] = {"name": name.strip(), "email": key}
    return users[key]
