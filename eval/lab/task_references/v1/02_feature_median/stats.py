"""Statistiche di base."""


def mean(values):
    if not values:
        raise ValueError("lista vuota")
    return sum(values) / len(values)


def median(values):
    if not values:
        raise ValueError("lista vuota")
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2
