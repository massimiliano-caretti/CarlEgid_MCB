import re

EMAIL_PATTERN = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$")


def change_email(user: dict, new_email: str) -> dict:
    """Changes a user's e-mail address after checking it."""
    if not EMAIL_PATTERN.match(new_email.strip()):
        raise ValueError("invalid e-mail address")
    user["email"] = new_email.strip().lower()
    return user
