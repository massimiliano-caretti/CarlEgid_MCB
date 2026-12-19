from datetime import datetime

from app import clock


def make_token(user: str, expires: datetime) -> dict:
    return {"user": user, "expires": expires}


def is_expired(token: dict) -> bool:
    return token["expires"] <= clock.now()
