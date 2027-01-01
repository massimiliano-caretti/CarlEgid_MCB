"""
Exact tests shared by the text and the factorial analyses (pure Python: no SciPy in CarlEgid's engine).

Hypergeometric law: a population of N units, K of them "marked" (a word's occurrences, the individuals of a
category); a part of n units is drawn (a group of texts, a class). X = marked units in the part.

  hypergeom_tails(x, N, K, n)   (P(X <= x), P(X >= x)), summed exactly in log space
  vtest(x, N, K, n)             the "valeur-test" (test value) of SPAD / FactoMineR catdes: the standard normal
                                quantile of the smaller tail, positive when x is above its expectation n K / N
  specificity(x, N, K, n)       Lafon's specificity score as IRaMuTeQ reports it: log10 of the smaller tail,
                                signed (+ over-represented, - under-represented)
  chi2_2x2(x, N, K, n)          the chi-square of the 2x2 table, signed the same way (IRaMuTeQ's chi2 of profiles)
"""

from __future__ import annotations

import math
from statistics import NormalDist

MAX_V = 40.0                      # |v| beyond this is reported as the bound (p below double precision)
_NORMAL = NormalDist()


def _log_comb(n: int, k: int) -> float:
    return math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)


def _log_pmf(x: int, N: int, K: int, n: int) -> float:
    return _log_comb(K, x) + _log_comb(N - K, n - x) - _log_comb(N, n)


def _log_sum(values: list[float]) -> float:
    top = max(values)
    return top + math.log(sum(math.exp(v - top) for v in values))


def _check(x: int, N: int, K: int, n: int) -> None:
    if not (0 <= K <= N and 0 <= n <= N and max(0, n + K - N) <= x <= min(n, K)):
        raise ValueError(f"impossible counts for a hypergeometric law: x={x}, N={N}, K={K}, n={n}")


def hypergeom_log_tails(x: int, N: int, K: int, n: int) -> tuple[float, float]:
    """(log P(X <= x), log P(X >= x))."""
    _check(x, N, K, n)
    low, high = max(0, n + K - N), min(n, K)
    lower = _log_sum([_log_pmf(i, N, K, n) for i in range(low, x + 1)])
    upper = _log_sum([_log_pmf(i, N, K, n) for i in range(x, high + 1)])
    return min(lower, 0.0), min(upper, 0.0)


def hypergeom_tails(x: int, N: int, K: int, n: int) -> tuple[float, float]:
    lower, upper = hypergeom_log_tails(x, N, K, n)
    return math.exp(lower), math.exp(upper)


def _side(x: int, N: int, K: int, n: int) -> int:
    expected = n * K / N if N else 0.0
    return 1 if x > expected else -1 if x < expected else 0


def vtest(x: int, N: int, K: int, n: int) -> tuple[float, float]:
    """(v-test, p-value of the two-sided test = 2 x the smaller tail, at most 1)."""
    lower, upper = hypergeom_log_tails(x, N, K, n)
    side = _side(x, N, K, n)
    tail = upper if side > 0 else lower
    p = min(1.0, 2.0 * math.exp(tail))
    if side == 0:
        return 0.0, p
    tail_p = math.exp(tail)
    # as FactoMineR's catdes: qnorm(P(X >= x), lower.tail = FALSE) above the expectation, qnorm(P(X <= x)) below
    value = MAX_V if tail_p <= 0 else min(-_NORMAL.inv_cdf(min(tail_p, 1 - 1e-16)), MAX_V)
    return side * value, p


def specificity(x: int, N: int, K: int, n: int) -> float:
    lower, upper = hypergeom_log_tails(x, N, K, n)
    side = _side(x, N, K, n)
    if side == 0:
        return 0.0
    return side * -((upper if side > 0 else lower) / math.log(10))


def chi2_2x2(x: int, N: int, K: int, n: int) -> float:
    """Signed chi-square of [[x, n - x], [K - x, N - n - K + x]] (no continuity correction)."""
    cells = [x, n - x, K - x, N - n - K + x]
    rows, cols = [n, N - n], [K, N - K]
    if 0 in rows or 0 in cols:
        return 0.0
    expected = [rows[0] * cols[0] / N, rows[0] * cols[1] / N, rows[1] * cols[0] / N, rows[1] * cols[1] / N]
    value = sum((o - e) ** 2 / e for o, e in zip(cells, expected))
    return _side(x, N, K, n) * value


def _gamma_q(a: float, x: float) -> float:
    """Regularised upper incomplete gamma Q(a, x) (series below a + 1, continued fraction above)."""
    if x <= 0:
        return 1.0
    log_front = -x + a * math.log(x) - math.lgamma(a)
    if x < a + 1:
        term = total = 1.0 / a
        ap = a
        for _ in range(10_000):
            ap += 1
            term *= x / ap
            total += term
            if abs(term) < abs(total) * 1e-15:
                break
        return max(0.0, 1.0 - total * math.exp(log_front))
    tiny = 1e-300
    b = x + 1 - a
    c, d = 1 / tiny, 1 / b
    h = d
    for i in range(1, 10_000):
        an = -i * (i - a)
        b += 2
        d = an * d + b
        d = tiny if abs(d) < tiny else d
        c = b + an / c
        c = tiny if abs(c) < tiny else c
        d = 1 / d
        delta = d * c
        h *= delta
        if abs(delta - 1) < 1e-15:
            break
    return min(1.0, math.exp(log_front) * h)


def chi2_sf(x: float, df: int) -> float:
    """P(Chi2(df) >= x)."""
    if df <= 0:
        raise ValueError("degrees of freedom must be positive")
    return _gamma_q(df / 2.0, x / 2.0)


def chi2_table(table: list[list[float]]) -> dict:
    """Pearson's chi-square of independence of a contingency table (empty rows / columns dropped)."""
    rows = [row for row in table if sum(row) > 0]
    keep = [j for j in range(len(rows[0]) if rows else 0) if sum(row[j] for row in rows) > 0]
    rows = [[row[j] for j in keep] for row in rows]
    if len(rows) < 2 or len(keep) < 2:
        return {"chi2": 0.0, "df": 0, "p_value": 1.0, "cramers_v": 0.0}
    total = sum(map(sum, rows))
    row_sums = [sum(row) for row in rows]
    col_sums = [sum(row[j] for row in rows) for j in range(len(keep))]
    value = sum((rows[i][j] - row_sums[i] * col_sums[j] / total) ** 2 / (row_sums[i] * col_sums[j] / total)
                for i in range(len(rows)) for j in range(len(keep)))
    df = (len(rows) - 1) * (len(keep) - 1)
    cramer = math.sqrt(value / (total * (min(len(rows), len(keep)) - 1)))
    return {"chi2": value, "df": df, "p_value": chi2_sf(value, df), "cramers_v": cramer}
