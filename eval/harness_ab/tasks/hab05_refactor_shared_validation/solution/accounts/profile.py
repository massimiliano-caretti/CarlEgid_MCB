from accounts.validation import is_valid_email


def change_email(user: dict, new_email: str) -> dict:
    """Changes a user's e-mail address after checking it."""
    if not is_valid_email(new_email):
        raise ValueError("invalid e-mail address")
    user["email"] = new_email.strip().lower()
    return user
