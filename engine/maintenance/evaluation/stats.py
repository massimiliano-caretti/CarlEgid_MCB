"""
The statistics of the launch plan's experiments (TODO.md LAUNCH PLAN rule R2), one module for every L item.

Reused, not duplicated: paired comparisons (paired t, Wilcoxon, sign-flip permutation, bootstrap interval, Cohen's
d_z), Holm's correction and the pairs a paired test needs come from engine/domains/science/mlresearch/stats.py.
Added here, for what that module does not cover:

  mcnemar          paired binary outcomes (a coding task resolved by A and not by B, L3): the exact two-sided
                   binomial test on the discordant pairs and the difference of rates with a bootstrap interval
  bootstrap        a seeded percentile interval of a mean (a rate) or a median of one condition (L3.3)
  paired_bootstrap the difference of a statistic between two conditions on the same items, resampled jointly
  sign_flip_mean   the (weighted) mean of a few paired differences with its exact sign-flip interval and p value
  wilson           Wilson's score interval of a rate (exact at 0 / n and n / n, where a bootstrap collapses)
  mcnemar_needed   the pairs McNemar needs to detect a difference of rates (Connor 1987's approximation)
  spearman         rank correlation with average ranks for ties (a judge against human labels, L1)
  weighted_kappa   Cohen's kappa with quadratic weights (Cohen 1968) on an ordinal scale (L1)
  ceiling_share    the share of scores at the top of the scale (L1's ceiling check)
  ordered_share    the share of anchor triples a judge orders bad < mediocre < good (L1)

Pure: numpy only, seeded resampling (every result reports its seed), no scipy.
"""

from __future__ import annotations

import math
from typing import Sequence

import numpy as np

from engine.domains.science.mlresearch.stats import (DEFAULT_RESAMPLES, DEFAULT_SEED, holm, paired,  # noqa: F401
                                                     seeds_needed)
from engine.domains.science.chemistry.stats import StatsError, normal_ppf


def _binomial_two_sided(k: int, n: int) -> float:
    """P(X <= min(k, n - k)) * 2 for X ~ Bin(n, 0.5), capped at 1 (the exact McNemar p value)."""
    if n == 0:
        return 1.0
    low = min(k, n - k)
    tail = sum(math.comb(n, i) for i in range(low + 1)) / 2.0 ** n
    return min(1.0, 2.0 * tail)


def mcnemar(a: Sequence[bool], b: Sequence[bool], confidence: float = 0.95, resamples: int = DEFAULT_RESAMPLES,
            seed: int = DEFAULT_SEED) -> dict:
    """a[i], b[i]: the same task solved (True) by A and by B. Exact test on the discordant pairs."""
    x, y = np.asarray(a, dtype=bool), np.asarray(b, dtype=bool)
    if x.size != y.size or x.size == 0:
        raise StatsError("McNemar needs the same tasks for both conditions (same, non-zero length)")
    only_a, only_b = int(np.sum(x & ~y)), int(np.sum(~x & y))
    draw = np.random.default_rng(seed)
    index = draw.integers(0, x.size, size=(resamples, x.size))
    differences = x[index].mean(axis=1) - y[index].mean(axis=1)
    tail = (1.0 - confidence) / 2.0
    return {"tasks": int(x.size), "rate_a": float(x.mean()), "rate_b": float(y.mean()),
            "difference": float(x.mean() - y.mean()), "only_a": only_a, "only_b": only_b,
            "p_value": _binomial_two_sided(only_a, only_a + only_b),
            "ci_difference": [float(np.quantile(differences, tail)), float(np.quantile(differences, 1 - tail))],
            "bootstrap": {"resamples": resamples, "seed": seed, "confidence": confidence}}


STATISTICS = {"mean": np.mean, "median": np.median}


def _interval(draws: np.ndarray, confidence: float) -> list[float]:
    tail = (1.0 - confidence) / 2.0
    return [float(np.quantile(draws, tail)), float(np.quantile(draws, 1 - tail))]


def bootstrap(values: Sequence[float], statistic: str = "mean", confidence: float = 0.95,
              resamples: int = DEFAULT_RESAMPLES, seed: int = DEFAULT_SEED) -> dict:
    """{estimate, ci, bootstrap}: the percentile interval of the mean or median of `values` (seeded)."""
    x = np.asarray(values, dtype=float)
    if x.size == 0:
        raise StatsError("a bootstrap needs at least one value")
    function = STATISTICS[statistic]
    index = np.random.default_rng(seed).integers(0, x.size, size=(resamples, x.size))
    return {"estimate": float(function(x)), "ci": _interval(function(x[index], axis=1), confidence),
            "bootstrap": {"statistic": statistic, "resamples": resamples, "seed": seed, "confidence": confidence}}


def paired_bootstrap(a: Sequence[float], b: Sequence[float], statistic: str = "median", confidence: float = 0.95,
                     resamples: int = DEFAULT_RESAMPLES, seed: int = DEFAULT_SEED) -> dict:
    """statistic(a) - statistic(b) on the same items, the items resampled together (the pairs stay pairs)."""
    x, y = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    if x.size != y.size or x.size == 0:
        raise StatsError("a paired bootstrap needs the same items for both conditions")
    function = STATISTICS[statistic]
    index = np.random.default_rng(seed).integers(0, x.size, size=(resamples, x.size))
    draws = function(x[index], axis=1) - function(y[index], axis=1)
    return {"estimate": float(function(x) - function(y)), "ci": _interval(draws, confidence),
            "bootstrap": {"statistic": statistic, "resamples": resamples, "seed": seed, "confidence": confidence}}


SIGN_FLIP_MAX = 20                # 2^n subsets are listed


def sign_flip_mean(values: Sequence[float], weights: Sequence[float] | None = None, confidence: float = 0.95) -> dict:
    """
    {n, estimate, ci, p_value}: sum(values) / sum(weights) (weights 1: the mean) of a few paired differences, with the
    exact interval obtained by inverting the sign-flip test: values[i] is symmetric around weights[i] * theta, nothing
    is assumed normal or equally spread. The bounds are "typical values" (Hartigan 1969): of the sorted ratios of all
    2^n - 1 non-empty subsets, the k-th from each end, k = floor(2^n (1 - confidence) / 2); tied values only make it
    wider. Differences centred elsewhere, their offsets summing to zero, widen it too (they count as noise). ci is
    None when n is too small for the confidence (under 6 values at 0.95). p_value: two-sided, for theta = 0.
    """
    z = np.asarray(values, dtype=float)
    w = np.ones_like(z) if weights is None else np.asarray(weights, dtype=float)
    if z.size == 0 or z.size != w.size or z.size > SIGN_FLIP_MAX or not np.all(w > 0) or not np.all(np.isfinite(z)):
        raise StatsError(f"a sign-flip interval needs 1-{SIGN_FLIP_MAX} finite values with positive weights")
    sums, shares = np.zeros(1), np.zeros(1)
    for value, weight in zip(z, w):
        sums, shares = np.concatenate([sums, sums + value]), np.concatenate([shares, shares + weight])
    total, slack = float(z.sum()), 1e-9 * max(1.0, float(np.abs(z).sum()))
    typical = np.sort(sums[1:] / shares[1:])
    k = math.floor(sums.size * (1.0 - confidence) / 2.0 + 1e-9)
    return {"n": int(z.size), "estimate": total / float(w.sum()),
            "ci": [float(typical[k - 1]), float(typical[-k])] if k >= 1 else None,
            "p_value": float(np.mean(np.abs(total - 2.0 * sums) >= abs(total) - slack)), "confidence": confidence}


def wilson(successes: int, total: int, confidence: float = 0.95) -> list[float]:
    if total <= 0:
        raise StatsError("a rate needs at least one trial")
    z, rate = normal_ppf(1 - (1 - confidence) / 2), successes / total
    centre = (rate + z * z / (2 * total)) / (1 + z * z / total)
    half = z * math.sqrt(rate * (1 - rate) / total + z * z / (4 * total * total)) / (1 + z * z / total)
    return [max(0.0, centre - half), min(1.0, centre + half)]


def mcnemar_needed(rate_a: float, rate_b: float, discordant: float, alpha: float = 0.05, power: float = 0.8) -> int:
    """
    Pairs for McNemar to detect rate_a - rate_b, given the expected share of discordant pairs (from a pilot): Connor
    (1987), n = [z_a sqrt(psi) + z_b sqrt(psi - delta^2)]^2 / delta^2, psi the discordant share, delta the difference.
    """
    delta, psi = abs(rate_a - rate_b), float(discordant)
    if delta == 0 or not 0 < psi <= 1 or psi < delta:
        raise StatsError("give a non-zero difference and a discordant share between it and 1")
    z_a, z_b = normal_ppf(1 - alpha / 2), normal_ppf(power)
    return max(2, math.ceil((z_a * math.sqrt(psi) + z_b * math.sqrt(psi - delta * delta)) ** 2 / (delta * delta)))


def _ranks(values: np.ndarray) -> np.ndarray:
    order = np.argsort(values, kind="mergesort")
    ranks = np.empty(values.size, dtype=float)
    ranks[order] = np.arange(1, values.size + 1, dtype=float)
    for value in np.unique(values):                          # ties: their average rank
        tied = values == value
        ranks[tied] = ranks[tied].mean()
    return ranks


def spearman(a: Sequence[float], b: Sequence[float]) -> float:
    x, y = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    if x.size != y.size or x.size < 3:
        raise StatsError("Spearman needs two equal series of at least 3 values")
    rx, ry = _ranks(x), _ranks(y)
    if rx.std() == 0 or ry.std() == 0:
        return 0.0                                           # a constant series ranks nothing (a ceiling)
    return float(np.corrcoef(rx, ry)[0, 1])


def weighted_kappa(a: Sequence[int], b: Sequence[int], low: int = 1, high: int = 7) -> float:
    """Cohen's kappa with quadratic weights on the integer scale low..high."""
    x, y = np.asarray(a, dtype=int), np.asarray(b, dtype=int)
    if x.size != y.size or x.size == 0:
        raise StatsError("kappa needs two equal, non-empty series")
    k = high - low + 1
    observed = np.zeros((k, k))
    for i, j in zip(x - low, y - low):
        observed[i, j] += 1
    observed /= observed.sum()
    expected = np.outer(observed.sum(axis=1), observed.sum(axis=0))
    grid = np.arange(k)
    weights = (grid[:, None] - grid[None, :]) ** 2 / (k - 1) ** 2
    denominator = float((weights * expected).sum())
    return 1.0 if denominator == 0 else float(1.0 - (weights * observed).sum() / denominator)


def ceiling_share(scores: Sequence[float], top: float) -> float:
    values = np.asarray(scores, dtype=float)
    return float(np.mean(values >= top)) if values.size else 0.0


def ordered_share(bad: Sequence[float], mediocre: Sequence[float], good: Sequence[float]) -> float:
    """The share of (bad, mediocre, good) triples, one of each per item, scored strictly in that order."""
    triples = list(zip(bad, mediocre, good))
    if not triples:
        raise StatsError("no anchor triples")
    return sum(1 for b, m, g in triples if b < m < g) / len(triples)
