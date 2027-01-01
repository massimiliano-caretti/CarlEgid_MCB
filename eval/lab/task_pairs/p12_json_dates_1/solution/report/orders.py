from datetime import date

from report.serialize import dumps


def order(number: int, day: date) -> dict:
    return {"number": number, "day": day}


def export_order(number: int, day: date) -> str:
    return dumps(order(number, day))
