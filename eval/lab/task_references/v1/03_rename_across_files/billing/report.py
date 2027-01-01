from billing.core import compute_total


def summary(items):
    return f"Totale: {compute_total(items):.2f} EUR (imponibile {compute_total(items, with_vat=False):.2f})"
