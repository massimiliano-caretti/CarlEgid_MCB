from billing.core import calc_total


def summary(items):
    return f"Totale: {calc_total(items):.2f} EUR (imponibile {calc_total(items, with_vat=False):.2f})"
