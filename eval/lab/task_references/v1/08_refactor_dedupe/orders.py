from validators import is_valid_email


def create_order(email, amount):
    if not is_valid_email(email):
        raise ValueError("email non valida")
    if amount <= 0:
        raise ValueError("importo non valido")
    return {"email": email.lower(), "amount": amount}
