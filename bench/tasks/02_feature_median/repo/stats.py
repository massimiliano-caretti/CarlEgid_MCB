"""Statistiche di base."""


def mean(values):
    if not values:
        raise ValueError("lista vuota")
    return sum(values) / len(values)
