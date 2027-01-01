from datetime import datetime


def make_token(user: str, expires: datetime) -> dict:
    return {"user": user, "expires": expires}
