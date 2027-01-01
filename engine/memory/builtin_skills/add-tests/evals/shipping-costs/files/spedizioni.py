"""Shipping costs."""


def costo(peso_kg, zona, espresso=False):
    """
    The cost of a parcel in cents.

    Up to 2 kg: 500. Above 2 and up to 10 kg: 900. Above 10 kg: 900 plus 60 for each kg begun beyond 10.
    zona "isole": 300 more. espresso: the total is doubled. Weight zero, negative or above 50: ValueError.
    zona is "italia" or "isole", anything else: ValueError.
    """
    if peso_kg <= 0 or peso_kg > 50:
        raise ValueError("weight out of range")
    if zona not in ("italia", "isole"):
        raise ValueError("unknown zone")
    if peso_kg <= 2:
        totale = 500
    elif peso_kg <= 10:
        totale = 900
    else:
        extra = int(peso_kg - 10)
        if peso_kg - 10 > extra:
            extra += 1
        totale = 900 + 60 * extra
    if zona == "isole":
        totale += 300
    return totale * 2 if espresso else totale
