import re


def register_user(name, email):
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", email or "", re.IGNORECASE):
        raise ValueError("email non valida")
    return {"name": name, "email": email.lower()}
