"""Calcolo degli importi."""

VAT = 0.22


def compute_total(items, with_vat=True):
    """Totale di una lista di (prezzo, quantita')."""
    subtotal = sum(price * qty for price, qty in items)
    return round(subtotal * (1 + VAT), 2) if with_vat else round(subtotal, 2)
