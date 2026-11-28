import re


def create_order(email, amount):
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", email or "", re.IGNORECASE):
        raise ValueError("email non valida")
    if amount <= 0:
        raise ValueError("importo non valido")
    return {"email": email.lower(), "amount": amount}
