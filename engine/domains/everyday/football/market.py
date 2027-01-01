"""
Bookmaker odds as probabilities. The prices of a market sum to more than 1 in implied probability (the margin, the
"overround"); three ways to take it out:

  proportional  divide each 1/odds by their sum (simple; leaves the favourite-longshot bias in)
  power         p_i = (1/odds_i)^k with k chosen so they sum to 1 (Vovk-Zhdanov; corrects part of the bias)
  shin          Shin's (1993) model of a market with a share z of insiders, solved for z (Jullien-Salanie,
                Strumbelj 2014: the most accurate of the three on football 1X2)
"""

from __future__ import annotations

import math

METHODS = ("shin", "power", "proportional")


def margin(prices: list[float]) -> float:
    """The bookmaker's overround: sum(1/odds) - 1 (0.05 = 5%)."""
    return sum(1.0 / p for p in prices) - 1.0


def proportional(prices: list[float]) -> list[float]:
    raw = [1.0 / p for p in prices]
    total = sum(raw)
    return [r / total for r in raw]


def power(prices: list[float]) -> list[float]:
    raw = [1.0 / p for p in prices]
    low, high = 0.5, 3.0
    for _ in range(60):
        k = (low + high) / 2
        if sum(r ** k for r in raw) > 1.0:
            low = k
        else:
            high = k
    k = (low + high) / 2
    values = [r ** k for r in raw]
    total = sum(values)
    return [v / total for v in values]


def shin(prices: list[float]) -> list[float]:
    raw = [1.0 / p for p in prices]
    booksum = sum(raw)
    if booksum <= 1.0:
        return proportional(prices)

    def probabilities(z: float) -> list[float]:
        return [(math.sqrt(z * z + 4 * (1 - z) * r * r / booksum) - z) / (2 * (1 - z)) for r in raw]

    low, high = 0.0, 0.4
    for _ in range(80):
        z = (low + high) / 2
        if sum(probabilities(z)) > 1.0:
            low = z
        else:
            high = z
    values = probabilities((low + high) / 2)
    total = sum(values)
    return [v / total for v in values]


def implied(prices: list[float], method: str = "shin") -> list[float]:
    if any(p <= 1.0 for p in prices):
        raise ValueError("odds must be decimal prices above 1.0")
    return {"shin": shin, "power": power, "proportional": proportional}[method](prices)


def fair_odds(probability: float) -> float:
    return math.inf if probability <= 0 else 1.0 / probability


def edge(probability: float, price: float) -> float:
    """The expected return of 1 unit at this price if the probability is right (0.05 = +5%)."""
    return probability * price - 1.0


__all__ = ["METHODS", "edge", "fair_odds", "implied", "margin", "power", "proportional", "shin"]
