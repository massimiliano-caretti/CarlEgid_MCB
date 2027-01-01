from datetime import datetime

from app import clock


def make_account(name: str, created: datetime) -> dict:
    return {"name": name, "created": created}


def age_days(account: dict) -> int:
    return (clock.now() - account["created"]).days
