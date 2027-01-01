"""
The score matrix of one match and every market read from it. P(home x, away y) = Poisson(x; lambda) * Poisson(y; mu)
* tau(x, y) (Dixon-Coles), up to MAX_GOALS each side, renormalised (the mass beyond is below 1e-6 for real lambdas).

  markets(lambda, mu, rho) -> {"1", "X", "2", "1X", "X2", "12", "over_1.5", "under_1.5", "over_2.5", ..., "goal",
                               "no_goal", "scores": [("1-0", p), ...] (the most likely), "expected": (lambda, mu)}
"""

from __future__ import annotations

import math

import numpy as np

from engine.domains.everyday.football.model import tau

MAX_GOALS = 10
LINES = (0.5, 1.5, 2.5, 3.5, 4.5)
TOP_SCORES = 6


def matrix(lam: float, mu: float, rho: float = 0.0) -> np.ndarray:
    goals = np.arange(MAX_GOALS + 1)
    poisson_h = np.array([math.exp(-lam) * lam ** k / math.factorial(k) for k in goals])
    poisson_a = np.array([math.exp(-mu) * mu ** k / math.factorial(k) for k in goals])
    grid = np.outer(poisson_h, poisson_a)
    x, y = np.meshgrid(goals, goals, indexing="ij")
    grid *= np.clip(tau(x, y, np.full(grid.shape, lam), np.full(grid.shape, mu), rho), 0.0, None)
    return grid / grid.sum()


def markets(lam: float, mu: float, rho: float = 0.0) -> dict:
    grid = matrix(lam, mu, rho)
    goals = np.arange(MAX_GOALS + 1)
    x, y = np.meshgrid(goals, goals, indexing="ij")
    home, draw, away = float(grid[x > y].sum()), float(grid[x == y].sum()), float(grid[x < y].sum())
    out = {"1": home, "X": draw, "2": away, "1X": home + draw, "X2": draw + away, "12": home + away}
    total = x + y
    for line in LINES:
        over = float(grid[total > line].sum())
        out[f"over_{line}"], out[f"under_{line}"] = over, 1.0 - over
    no_goal = float(grid[(x == 0) | (y == 0)].sum())
    out["goal"], out["no_goal"] = 1.0 - no_goal, no_goal
    flat = sorted(((float(grid[i, j]), f"{i}-{j}") for i in goals for j in goals), reverse=True)[:TOP_SCORES]
    out["scores"] = [(score, p) for p, score in flat]
    out["expected"] = (lam, mu)
    return out


def _three(lam: float, mu: float, rho: float) -> np.ndarray:
    grid = matrix(lam, mu, rho)
    goals = np.arange(MAX_GOALS + 1)
    x, y = np.meshgrid(goals, goals, indexing="ij")
    return np.array([grid[x > y].sum(), grid[x < y].sum(), grid[(x + y) > 2.5].sum()])


def goals_from_market(home: float, away: float, over25: float | None = None, rho: float = 0.0,
                      start: tuple[float, float] = (1.4, 1.1)) -> tuple[float, float]:
    """The expected goals (lambda, mu) whose score matrix gives these probabilities of 1, 2 and Over 2.5 (least
    squares by Gauss-Newton on the logs; without Over 2.5, the 1X2 alone fixes both)."""
    target = np.array([home, away, over25 if over25 is not None else 0.0])
    use = np.array([1.0, 1.0, 1.0 if over25 is not None else 0.0])
    theta = np.log(np.array(start, float))
    for _ in range(30):
        base = _three(*np.exp(theta), rho)
        residual = (base - target) * use
        jacobian = np.zeros((3, 2))
        for k in range(2):
            moved = theta.copy()
            moved[k] += 1e-4
            jacobian[:, k] = (_three(*np.exp(moved), rho) - base) * use / 1e-4
        step, *_ = np.linalg.lstsq(jacobian, -residual, rcond=None)
        theta = np.clip(theta + np.clip(step, -0.5, 0.5), math.log(0.05), math.log(6.0))
        if float(np.max(np.abs(step))) < 1e-6:
            break
    lam, mu = np.exp(theta)
    return float(lam), float(mu)


__all__ = ["LINES", "MAX_GOALS", "goals_from_market", "markets", "matrix"]
