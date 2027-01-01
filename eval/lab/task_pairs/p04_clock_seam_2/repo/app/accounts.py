from datetime import datetime


def make_account(name: str, created: datetime) -> dict:
    return {"name": name, "created": created}
