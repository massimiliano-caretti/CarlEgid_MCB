from datetime import date

from report.serialize import dumps


def export_invoice(number: int, issued: date, due: date) -> str:
    return dumps({"number": number, "issued": issued, "due": due})
