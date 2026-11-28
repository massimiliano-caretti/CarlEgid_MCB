"""
Statistics of machine-learning results: several seeds per configuration, never one number.

  seeds        mean, standard deviation, standard error and the Student-t confidence interval of one metric over
               the seeds of a run group (and how many more seeds would halve the interval)
  paired       two methods run on the SAME seeds / folds: paired t test, Wilcoxon signed-rank (exact up to 50
               pairs, ties included, else the normal approximation with the tie correction, as scipy does), a sign-flip
               permutation test (exact up to 16 pairs, else Monte Carlo), the bootstrap confidence interval of the
               mean difference and the effect size (Cohen's d_z); the verdict says "NOT significant" plainly
  unpaired     two independent samples: Welch t test, a permutation test of the mean difference, the bootstrap
               interval, Cohen's d (pooled)
  compare      every method against a baseline (paired when the seeds match), p values corrected with Holm
  seeds_needed the number of seeds that detects a given difference with the wanted power (paired t, iterated)

The t / normal distributions are engine/domains/science/chemistry/stats.py's (regularised incomplete beta: no scipy in the engine);
resampling uses numpy's seeded generator, so a result is reproducible (the seed is reported).
"""

from __future__ import annotations

import itertools
import math
from typing import Sequence

import numpy as np

from engine.domains.science.chemistry.stats import StatsError, normal_cdf, normal_ppf, t_cdf, t_ppf

EXACT_WILCOXON_MAX = 50              # scipy's limit for the exact table (method "auto")
EXACT_PERMUTATION_MAX = 16           # 2^16 sign flips: exact; above that, Monte Carlo
DEFAULT_RESAMPLES = 10_000
DEFAULT_SEED = 12345


def _values(values: Sequence[float], name: str, minimum: int = 2) -> np.ndarray:
    try:
        data = np.asarray([float(v) for v in values], dtype=float)
    except (TypeError, ValueError) as exc:
        raise StatsError(f"{name}: numbers only ({exc})") from None
    if data.size < minimum:
        raise StatsError(f"{name}: at least {minimum} values are needed (one per seed)")
    if not np.all(np.isfinite(data)):
        raise StatsError(f"{name}: non-finite values (a diverged run? remove it and say so)")
    return data


def _verdict(p: float, alpha: float) -> str:
    if p < alpha:
        return f"significant at alpha = {alpha:g} (p = {p:.4g})"
    return f"NOT significant at alpha = {alpha:g} (p = {p:.4g}): the difference may be seed noise"


def seeds(values: Sequence[float], confidence: float = 0.95, name: str = "metric") -> dict:
    """Mean +- CI of one metric over the seeds."""
    data = _values(values, name)
    n = data.size
    mean, sd = float(data.mean()), float(data.std(ddof=1))
    sem = sd / math.sqrt(n)
    t = t_ppf(1 - (1 - confidence) / 2, n - 1)
    half = t * sem
    result = {"n_seeds": n, "mean": mean, "sd": sd, "sem": sem, "confidence": confidence,
              "ci": [mean - half, mean + half], "half_width": half, "median": float(np.median(data)),
              "min": float(data.min()), "max": float(data.max()),
              "report": f"{mean:.6g} +- {half:.3g} ({round(confidence * 100)}% CI, {n} seeds)"}
    if n < 3:
        result["warning"] = "fewer than 3 seeds: the interval is very wide and the sd unreliable"
    # seeds for half the interval (t shrinks too: iterate)
    if sd > 0:
        target = half / 2
        for m in range(n + 1, 10_000):
            if t_ppf(1 - (1 - confidence) / 2, m - 1) * sd / math.sqrt(m) <= target:
                result["seeds_for_half_width"] = m
                break
    return result


# --------------------------------------------------------------------------- #
# Wilcoxon signed-rank
# --------------------------------------------------------------------------- #

def _ranks(values: np.ndarray) -> np.ndarray:
    """Average ranks (1-based) with ties."""
    order = np.argsort(values, kind="mergesort")
    ranks = np.empty(values.size, dtype=float)
    sorted_values = values[order]
    i = 0
    while i < values.size:
        j = i
        while j + 1 < values.size and sorted_values[j + 1] == sorted_values[i]:
            j += 1
        ranks[order[i:j + 1]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def _signed_rank_counts(ranks: np.ndarray) -> np.ndarray:
    """
    Number of sign assignments giving each DOUBLED rank sum (exact null distribution, midranks of ties included:
    doubled midranks are integers), by dynamic programming over the ranks.
    """
    weights = np.rint(2 * ranks).astype(int)
    counts = np.zeros(int(weights.sum()) + 1, dtype=float)
    counts[0] = 1
    for w in weights:
        previous = counts.copy()
        counts[w:] += previous[:-w]                         # this rank with the + sign shifts the sum by w
    return counts


def wilcoxon(differences: np.ndarray) -> dict:
    d = differences[differences != 0]                      # zero_method "wilcox": zero differences dropped
    n = d.size
    if n == 0:
        return {"test": "Wilcoxon signed-rank", "statistic": 0.0, "p_value": 1.0, "method": "all differences zero"}
    ranks = _ranks(np.abs(d))
    plus = float(ranks[d > 0].sum())
    minus = float(ranks[d < 0].sum())
    statistic = min(plus, minus)
    ties = np.unique(np.abs(d)).size < n
    if n <= EXACT_WILCOXON_MAX:
        counts = _signed_rank_counts(ranks)
        total = counts.size - 1
        k = int(round(2 * statistic))
        tail = float(counts[:k + 1].sum()) + float(counts[max(total - k, k + 1):].sum())
        p = min(1.0, tail / 2.0 ** n)
        method = "exact (midranks of the ties included)" if ties else "exact"
    else:
        mean = n * (n + 1) / 4
        variance = n * (n + 1) * (2 * n + 1) / 24
        _, tie_counts = np.unique(np.abs(d), return_counts=True)
        variance -= float((tie_counts ** 3 - tie_counts).sum()) / 48
        z = (statistic - mean) / math.sqrt(variance) if variance > 0 else 0.0
        p = min(1.0, 2 * normal_cdf(-abs(z)))
        method = "normal approximation with the tie correction (more than 50 pairs)"
    return {"test": "Wilcoxon signed-rank", "statistic": statistic, "p_value": p, "method": method,
            "pairs_used": n}


# --------------------------------------------------------------------------- #
# Resampling
# --------------------------------------------------------------------------- #

def _bootstrap_mean_ci(samples: list[np.ndarray], statistic, confidence: float, resamples: int,
                       seed: int) -> list[float]:
    rng = np.random.default_rng(seed)
    values = np.empty(resamples)
    for i in range(resamples):
        values[i] = statistic(*[s[rng.integers(0, s.size, s.size)] for s in samples])
    low, high = np.quantile(values, [(1 - confidence) / 2, 1 - (1 - confidence) / 2])
    return [float(low), float(high)]


def sign_flip_test(differences: np.ndarray, resamples: int, seed: int) -> dict:
    observed = abs(float(differences.mean()))
    n = differences.size
    if n <= EXACT_PERMUTATION_MAX:
        means = [abs(float(np.mean(differences * np.array(signs))))
                 for signs in itertools.product((1.0, -1.0), repeat=n)]
        p = sum(1 for m in means if m >= observed - 1e-12) / len(means)
        return {"test": "sign-flip permutation", "p_value": p, "method": f"exact ({2 ** n} sign assignments)"}
    rng = np.random.default_rng(seed)
    signs = rng.choice((-1.0, 1.0), size=(resamples, n))
    means = np.abs((signs * differences).mean(axis=1))
    p = (1 + int((means >= observed - 1e-12).sum())) / (resamples + 1)
    return {"test": "sign-flip permutation", "p_value": float(p), "method": f"Monte Carlo ({resamples} draws)"}


def permutation_test(a: np.ndarray, b: np.ndarray, resamples: int, seed: int) -> dict:
    observed = abs(float(a.mean() - b.mean()))
    pooled = np.concatenate([a, b])
    rng = np.random.default_rng(seed)
    hits = 0
    for _ in range(resamples):
        shuffled = rng.permutation(pooled)
        if abs(float(shuffled[:a.size].mean() - shuffled[a.size:].mean())) >= observed - 1e-12:
            hits += 1
    return {"test": "permutation (difference of means)", "p_value": (hits + 1) / (resamples + 1),
            "method": f"Monte Carlo ({resamples} shuffles)"}


# --------------------------------------------------------------------------- #
# Two methods
# --------------------------------------------------------------------------- #

def paired(a: Sequence[float], b: Sequence[float], alpha: float = 0.05, confidence: float = 0.95,
           resamples: int = DEFAULT_RESAMPLES, seed: int = DEFAULT_SEED, names: tuple[str, str] = ("A", "B")) -> dict:
    """a[i] and b[i] come from the same seed / fold. The difference is a - b."""
    x, y = _values(a, names[0]), _values(b, names[1])
    if x.size != y.size:
        raise StatsError("paired results need the same seeds for both methods (same length)")
    d = x - y
    n = d.size
    mean_d, sd_d = float(d.mean()), float(d.std(ddof=1))
    result: dict = {"pairs": n, "difference": f"{names[0]} - {names[1]}", "mean_difference": mean_d,
                    "sd_difference": sd_d, "alpha": alpha}
    if sd_d > 0:
        t = mean_d / (sd_d / math.sqrt(n))
        p_t = 2 * (1 - t_cdf(abs(t), n - 1))
        half = t_ppf(1 - (1 - confidence) / 2, n - 1) * sd_d / math.sqrt(n)
        result["paired_t"] = {"t": t, "df": n - 1, "p_value": p_t, "ci_difference": [mean_d - half, mean_d + half]}
        result["cohens_dz"] = mean_d / sd_d
    else:
        result["paired_t"] = {"note": "every difference is identical: no t test (the difference is exact)"}
        p_t = 0.0 if mean_d != 0 else 1.0
    result["wilcoxon"] = wilcoxon(d)
    result["permutation"] = sign_flip_test(d, resamples, seed)
    result["bootstrap_ci_difference"] = _bootstrap_mean_ci([d], lambda s: float(s.mean()), confidence, resamples,
                                                           seed)
    result["bootstrap"] = {"resamples": resamples, "seed": seed, "confidence": confidence}
    result["verdict"] = _verdict(p_t, alpha)
    if n < 6:
        result["warning"] = (f"only {n} pairs: no test can reach p < 0.05 with the Wilcoxon / sign-flip tests below "
                             "6 pairs; run more seeds")
    return result


def unpaired(a: Sequence[float], b: Sequence[float], alpha: float = 0.05, confidence: float = 0.95,
             resamples: int = DEFAULT_RESAMPLES, seed: int = DEFAULT_SEED, names: tuple[str, str] = ("A", "B")) -> dict:
    x, y = _values(a, names[0]), _values(b, names[1])
    n1, n2 = x.size, y.size
    v1, v2 = float(x.var(ddof=1)), float(y.var(ddof=1))
    diff = float(x.mean() - y.mean())
    se = math.sqrt(v1 / n1 + v2 / n2)
    result: dict = {"n": [n1, n2], "difference": f"{names[0]} - {names[1]}", "mean_difference": diff, "alpha": alpha}
    if se > 0:
        t = diff / se
        df = (v1 / n1 + v2 / n2) ** 2 / ((v1 / n1) ** 2 / (n1 - 1) + (v2 / n2) ** 2 / (n2 - 1))
        p_t = 2 * (1 - t_cdf(abs(t), df))
        half = t_ppf(1 - (1 - confidence) / 2, df) * se
        result["welch_t"] = {"t": t, "df": df, "p_value": p_t, "ci_difference": [diff - half, diff + half]}
        pooled = math.sqrt(((n1 - 1) * v1 + (n2 - 1) * v2) / (n1 + n2 - 2))
        result["cohens_d"] = diff / pooled if pooled else None
    else:
        p_t = 0.0 if diff else 1.0
        result["welch_t"] = {"note": "no variance in either sample"}
    result["permutation"] = permutation_test(x, y, resamples, seed)
    result["bootstrap_ci_difference"] = _bootstrap_mean_ci([x, y], lambda s, r: float(s.mean() - r.mean()),
                                                           confidence, resamples, seed)
    result["bootstrap"] = {"resamples": resamples, "seed": seed, "confidence": confidence}
    result["verdict"] = _verdict(p_t, alpha)
    return result


def holm(p_values: dict[str, float]) -> dict[str, float]:
    """Holm-Bonferroni adjusted p values (step-down, monotone)."""
    ordered = sorted(p_values.items(), key=lambda item: item[1])
    m = len(ordered)
    adjusted: dict[str, float] = {}
    running = 0.0
    for i, (name, p) in enumerate(ordered):
        running = max(running, min(1.0, (m - i) * p))
        adjusted[name] = running
    return adjusted


def compare(methods: dict[str, Sequence[float]], baseline: str, paired_seeds: bool = True, alpha: float = 0.05,
            confidence: float = 0.95, resamples: int = DEFAULT_RESAMPLES, seed: int = DEFAULT_SEED) -> dict:
    """Every method against the baseline, Holm-corrected."""
    if baseline not in methods:
        raise StatsError(f"baseline {baseline!r} is not one of {', '.join(methods)}")
    summary = {name: seeds(values, confidence, name) for name, values in methods.items()}
    tests: dict[str, dict] = {}
    raw: dict[str, float] = {}
    for name, values in methods.items():
        if name == baseline:
            continue
        same = paired_seeds and len(values) == len(methods[baseline])
        test = (paired if same else unpaired)(values, methods[baseline], alpha, confidence, resamples, seed,
                                              (name, baseline))
        tests[name] = test
        key = "paired_t" if same else "welch_t"
        raw[name] = float(test[key].get("p_value", 0.0 if test["mean_difference"] else 1.0))
    adjusted = holm(raw) if raw else {}
    for name, test in tests.items():
        test["p_holm"] = adjusted[name]
        test["verdict"] = _verdict(adjusted[name], alpha) + (" (Holm-corrected)" if len(raw) > 1 else "")
    return {"baseline": baseline, "summary": summary, "tests": tests,
            "correction": "Holm-Bonferroni" if len(raw) > 1 else "none (one comparison)"}


def seeds_needed(sd_difference: float, delta: float, alpha: float = 0.05, power: float = 0.8) -> dict:
    """Seeds (pairs) for a paired t test to detect a mean difference delta with the given power."""
    if sd_difference <= 0 or delta == 0:
        raise StatsError("give a positive sd of the paired differences and a non-zero difference")
    z = (normal_ppf(1 - alpha / 2) + normal_ppf(power)) * sd_difference / abs(delta)
    n = max(2, math.ceil(z * z))
    for _ in range(200):                                    # t quantiles instead of z: iterate to a fixed point
        t = (t_ppf(1 - alpha / 2, n - 1) + t_ppf(power, n - 1)) * sd_difference / abs(delta)
        needed = max(2, math.ceil(t * t))
        if needed <= n:
            break
        n = needed
    return {"seeds": n, "alpha": alpha, "power": power, "delta": delta, "sd_difference": sd_difference,
            "method": "paired t test, Student-t quantiles iterated"}
