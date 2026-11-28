"""Student t, F and normal distributions (incomplete beta, bisection quantiles) and descriptive statistics."""

from __future__ import annotations

import math
from typing import Callable, Sequence

import numpy as np


class StatsError(ValueError):
    """Data that cannot give the requested statistic (the message says why)."""


# --------------------------------------------------------------------------- #
# Distributions
# --------------------------------------------------------------------------- #

def _betacf(a: float, b: float, x: float) -> float:
    tiny = 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 400):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-15:
            break
    return h


def betainc(a: float, b: float, x: float) -> float:
    """Regularised incomplete beta I_x(a, b)."""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x))
    if x < (a + 1) / (a + b + 2):
        return front * _betacf(a, b, x) / a
    return 1.0 - front * _betacf(b, a, 1 - x) / b


def t_cdf(t: float, df: float) -> float:
    x = df / (df + t * t)
    tail = 0.5 * betainc(df / 2, 0.5, x)
    return 1 - tail if t > 0 else tail


def f_cdf(f: float, d1: float, d2: float) -> float:
    if f <= 0:
        return 0.0
    return betainc(d1 / 2, d2 / 2, d1 * f / (d1 * f + d2))


def normal_cdf(z: float) -> float:
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def _quantile(cdf: Callable[[float], float], p: float, low: float, high: float) -> float:
    if not 0 < p < 1:
        raise StatsError("probability must be between 0 and 1")
    while cdf(high) < p:
        high *= 2
    while cdf(low) > p:
        low = low * 2 if low < 0 else low - 1
    for _ in range(300):
        middle = (low + high) / 2
        if cdf(middle) < p:
            low = middle
        else:
            high = middle
        if high - low < 1e-12 * max(1.0, abs(middle)):
            break
    return (low + high) / 2


def t_ppf(p: float, df: float) -> float:
    return _quantile(lambda t: t_cdf(t, df), p, -10.0, 10.0)


def f_ppf(p: float, d1: float, d2: float) -> float:
    return _quantile(lambda f: f_cdf(f, d1, d2), p, 0.0, 10.0)


def normal_ppf(p: float) -> float:
    return _quantile(normal_cdf, p, -10.0, 10.0)


def _array(values: Sequence[float], name: str = "data", minimum: int = 2) -> np.ndarray:
    try:
        data = np.asarray([float(v) for v in values], dtype=float)
    except (TypeError, ValueError) as exc:
        raise StatsError(f"{name}: numbers only ({exc})") from None
    if data.size < minimum:
        raise StatsError(f"{name}: at least {minimum} values are needed")
    if not np.all(np.isfinite(data)):
        raise StatsError(f"{name}: non-finite values")
    return data


def describe(values: Sequence[float], confidence: float = 0.95) -> dict:
    data = _array(values)
    n, mean, sd = data.size, float(data.mean()), float(data.std(ddof=1))
    t = t_ppf(1 - (1 - confidence) / 2, n - 1)
    return {"n": n, "mean": mean, "sd": sd, "rsd_percent": 100 * sd / mean if mean else None,
            "sem": sd / math.sqrt(n), f"ci{round(confidence * 100)}": [mean - t * sd / math.sqrt(n),
                                                                       mean + t * sd / math.sqrt(n)],
            "median": float(np.median(data)), "min": float(data.min()), "max": float(data.max())}
