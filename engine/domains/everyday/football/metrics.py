"""
How good probabilities are, on matches already played.

  rps        the ranked probability score of a 1X2 forecast (Epstein 1969; Constantinou & Fenton 2012: the outcomes
             are ordered, a home win forecast is less wrong on a draw than on an away win). Lower is better; the
             closing odds of the big leagues score about 0.19-0.20
  log_loss   -log of the probability given to what happened
  brier      the squared error over the three outcomes
  calibration  forecasts grouped by probability: the share that happened in each group
"""

from __future__ import annotations

import math


def rps(probabilities: list[float], outcome: int) -> float:
    cumulative_p = cumulative_o = total = 0.0
    for i in range(len(probabilities) - 1):
        cumulative_p += probabilities[i]
        cumulative_o += 1.0 if outcome == i else 0.0
        total += (cumulative_p - cumulative_o) ** 2
    return total / (len(probabilities) - 1)


def log_loss(probabilities: list[float], outcome: int) -> float:
    return -math.log(max(probabilities[outcome], 1e-12))


def brier(probabilities: list[float], outcome: int) -> float:
    return sum((p - (1.0 if i == outcome else 0.0)) ** 2 for i, p in enumerate(probabilities))


def binary_log_loss(probability: float, happened: bool) -> float:
    return -math.log(max(probability if happened else 1.0 - probability, 1e-12))


def calibration(pairs: list[tuple[float, bool]], bins: int = 10) -> list[tuple[float, float, int]]:
    """(mean forecast, observed share, count) per probability bin."""
    groups: list[list[tuple[float, bool]]] = [[] for _ in range(bins)]
    for p, happened in pairs:
        groups[min(bins - 1, int(p * bins))].append((p, happened))
    return [(sum(p for p, _ in g) / len(g), sum(1 for _, h in g if h) / len(g), len(g)) for g in groups if g]


__all__ = ["binary_log_loss", "brier", "calibration", "log_loss", "rps"]
