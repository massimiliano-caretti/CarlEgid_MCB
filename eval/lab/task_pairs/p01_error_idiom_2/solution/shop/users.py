from shop.errors import AppError


def make_user(name: str, email: str) -> dict:
    if "@" not in email:
        raise AppError("bad_email", "the e-mail needs an @")
    return {"name": name, "email": email}
