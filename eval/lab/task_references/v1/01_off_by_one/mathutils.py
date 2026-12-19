"""Piccole utilita' matematiche."""


def sum_range(start, end):
    """Somma degli interi da start a end COMPRESI."""
    total = 0
    for value in range(start, end + 1):
        total += value
    return total


def average(values):
    return sum(values) / len(values) if values else 0.0
