"""Prices."""


def con_iva(netto, aliquota=22):
    return round(netto * (100 + aliquota) / 100, 2)
