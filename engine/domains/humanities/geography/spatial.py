"""
Spatial statistics without PySAL: global Moran's I of values at points (or polygon centroids), with the analytical
z-score under the normality assumption (Cliff & Ord 1981) and a pseudo p-value from random permutations (seeded:
the same data give the same p-value).

Weights: k nearest neighbours (default 8) or a distance band (km), binary and row-standardised (each point's
neighbours weigh 1 in total), the usual GeoDa / PySAL defaults. Distances are great-circle (haversine) on WGS84
coordinates, Euclidean for projected data. Larger studies (local Moran / LISA, Getis-Ord, regressions) use PySAL in
run_python when it is installed.
"""

from __future__ import annotations

import math

import numpy as np

from engine.domains.humanities.geography import GeographyError

MAX_POINTS = 5000


def _distances(xs: np.ndarray, ys: np.ndarray, geographic: bool) -> np.ndarray:
    if not geographic:
        return np.hypot(xs[:, None] - xs[None, :], ys[:, None] - ys[None, :])
    lat, lon = np.radians(ys), np.radians(xs)
    dlat = lat[:, None] - lat[None, :]
    dlon = lon[:, None] - lon[None, :]
    a = np.sin(dlat / 2) ** 2 + np.cos(lat[:, None]) * np.cos(lat[None, :]) * np.sin(dlon / 2) ** 2
    return 2 * 6_371_008.8 * np.arcsin(np.minimum(1.0, np.sqrt(a)))


def weights(xs, ys, geographic: bool = True, k: int | None = 8, band_km: float | None = None) -> np.ndarray:
    xs, ys = np.asarray(xs, dtype=float), np.asarray(ys, dtype=float)
    n = len(xs)
    distance = _distances(xs, ys, geographic)
    np.fill_diagonal(distance, np.inf)
    if band_km:
        limit = float(band_km) * (1000 if geographic else 1)
        w = (distance <= limit).astype(float)
    else:
        k = max(1, min(int(k or 8), n - 1))
        w = np.zeros((n, n))
        nearest = np.argsort(distance, axis=1)[:, :k]
        w[np.arange(n)[:, None], nearest] = 1.0
    lonely = int(np.count_nonzero(w.sum(axis=1) == 0))
    if lonely == n:
        raise GeographyError("no point has a neighbour within the distance band: widen it")
    sums = w.sum(axis=1, keepdims=True)
    return np.divide(w, sums, out=np.zeros_like(w), where=sums > 0)


def morans_i(values, xs, ys, geographic: bool = True, k: int | None = 8, band_km: float | None = None,
             permutations: int = 999, seed: int = 12345) -> dict:
    z_values = np.asarray(values, dtype=float)
    n = len(z_values)
    if n < 4:
        raise GeographyError("Moran's I needs at least 4 points")
    if n > MAX_POINTS:
        raise GeographyError(f"{n} points: more than {MAX_POINTS} need PySAL (sparse weights) in run_python")
    if not np.all(np.isfinite(z_values)):
        raise GeographyError("every value must be a number")
    w = weights(xs, ys, geographic, None if band_km else k, band_km)
    z = z_values - z_values.mean()
    denominator = float(z @ z)
    if denominator == 0:
        raise GeographyError("all values are equal: no spatial pattern to measure")
    s0 = float(w.sum())
    observed = n / s0 * float(z @ w @ z) / denominator
    expected = -1 / (n - 1)
    s1 = 0.5 * float(((w + w.T) ** 2).sum())
    s2 = float(((w.sum(axis=1) + w.sum(axis=0)) ** 2).sum())
    variance = (n * n * s1 - n * s2 + 3 * s0 * s0) / ((n * n - 1) * s0 * s0) - expected ** 2
    z_score = (observed - expected) / math.sqrt(variance) if variance > 0 else float("nan")
    p_normal = math.erfc(abs(z_score) / math.sqrt(2)) if math.isfinite(z_score) else float("nan")
    result = {"morans_i": round(observed, 6), "expected_i": round(expected, 6), "variance_normal": round(variance, 8),
              "z_score": round(z_score, 4), "p_value_normal_two_sided": round(p_normal, 6), "n": n,
              "weights": f"distance band {band_km} km" if band_km else f"{min(int(k or 8), n - 1)} nearest neighbours",
              "row_standardised": True}
    permutations = max(0, min(9999, int(permutations)))
    if permutations:
        generator = np.random.default_rng(seed)
        simulated = np.empty(permutations)
        for i in range(permutations):
            shuffled = generator.permutation(z)
            simulated[i] = n / s0 * float(shuffled @ w @ shuffled) / denominator
        larger = int(np.count_nonzero(simulated >= observed)) if observed >= expected else \
            int(np.count_nonzero(simulated <= observed))
        result.update(permutations=permutations, p_value_permutation=round((larger + 1) / (permutations + 1), 6),
                      seed=seed)
    result["interpretation_rule"] = ("I above E[I] with a small p-value = similar values cluster; below = neighbours "
                                     "differ (dispersion); p >= 0.05 = no evidence against spatial randomness")
    return result
