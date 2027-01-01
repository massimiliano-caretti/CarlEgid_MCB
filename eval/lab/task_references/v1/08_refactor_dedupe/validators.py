import re


def is_valid_email(email):
    return bool(re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", email or "", re.IGNORECASE))
