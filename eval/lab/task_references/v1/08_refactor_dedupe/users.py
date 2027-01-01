from validators import is_valid_email


def register_user(name, email):
    if not is_valid_email(email):
        raise ValueError("email non valida")
    return {"name": name, "email": email.lower()}
