"""
Spatial statistics without PySAL: global Moran's I of values at points (or polygon centroids), with the analytical
z-score under the normality assumption (Cliff & Ord 1981) and a pseudo p-value from random permutations (seeded:
the same data give the same p-value).

Weights: k nearest neighbours (default 8) or a distance band (km), binary and row-standardised (each point's
neighbours weigh 1 in total), the usual GeoDa / PySAL defaults. Distances are great-circle (haversine) on WGS84
coordinates, Euclidean for projected data. Up to MAX_DENSE points the weights are a full n x n matrix; above, up to
MAX_POINTS, each block of nearby points is compared only with the points of its widened bounding box
(sparse_weights) and the weights are kept as (row, column, weight) lists: memory grows with n x k, not n x n, and
every statistic is the same sum (100,000 points, k = 8, 999 permutations: about 8 s and 105 MB).
Other studies (local Moran / LISA, Getis-Ord, regressions) use PySAL in run_python when it is installed.
"""

from __future__ import annotations

import math

import numpy as np

from engine.domains.humanities.geography import GeographyError

MAX_DENSE = 5000                    # full n x n weights up to here (200 MB of distances at 5000)
MAX_POINTS = 100_000                # sparse neighbour lists up to here (about 7 s with 999 permutations)
MAX_PAIRS = 5_000_000               # neighbour pairs kept by a distance band (a band too wide is refused)
BLOCK = 256                         # points whose neighbours are looked for together
BLOCK_CELLS = 2_000_000             # distances worked out at a time (16 MB, the differences 3 times that)
EARTH_RADIUS_M = 6_371_008.8


def _distances(xs: np.ndarray, ys: np.ndarray, geographic: bool) -> np.ndarray:
    if not geographic:
        return np.hypot(xs[:, None] - xs[None, :], ys[:, None] - ys[None, :])
    lat, lon = np.radians(ys), np.radians(xs)
    dlat = lat[:, None] - lat[None, :]
    dlon = lon[:, None] - lon[None, :]
    a = np.sin(dlat / 2) ** 2 + np.cos(lat[:, None]) * np.cos(lat[None, :]) * np.sin(dlon / 2) ** 2
    return 2 * EARTH_RADIUS_M * np.arcsin(np.minimum(1.0, np.sqrt(a)))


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


def sparse_weights(xs, ys, geographic: bool = True, k: int | None = 8,
                   band_km: float | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Row-standardised weights as (rows, columns, weights): the same neighbours as weights() (ties at the k-th
    distance aside). Points are taken BLOCK points at a time in a strip order (nearby points together); each block
    is compared only with the points inside its bounding box widened by a radius that provably holds every
    neighbour (the band, or the largest k-th distance among a first set of candidates). Geographic points use the
    chord between unit vectors, which orders points exactly as the great-circle distance does.
    """
    xs, ys = np.asarray(xs, dtype=float), np.asarray(ys, dtype=float)
    n = len(xs)
    if geographic:
        lat, lon = np.radians(ys), np.radians(xs)
        points = np.column_stack([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)])
    else:
        points = np.column_stack([xs, ys])
    limit2 = None
    if band_km:
        limit = float(band_km) * (1000 if geographic else 1)
        limit2 = (2 * math.sin(min(math.pi, limit / EARTH_RADIUS_M) / 2)) ** 2 if geographic else limit ** 2
    else:
        k = max(1, min(int(k or 8), n - 1))
    strips = max(1, int(math.sqrt(n / BLOCK)))
    strip = np.empty(n, dtype=int)
    strip[np.argsort(ys, kind="stable")] = np.arange(n) * strips // n     # strips of equal counts (clusters too)
    order = np.lexsort((xs, strip))
    bounds = np.searchsorted(strip[order], np.arange(strips + 1))       # a block never spans two strips
    blocks = [order[at:min(at + BLOCK, end)] for begin, end in zip(bounds[:-1], bounds[1:])
              for at in range(begin, end, BLOCK)]
    extent = float(np.ptp(points, axis=0).max()) or 1.0
    found_rows, found_cols, pairs = [], [], 0
    for queries in blocks:
        low, high = points[queries].min(axis=0), points[queries].max(axis=0)

        def inside(margin: float) -> np.ndarray:
            return np.nonzero(np.all((points >= low - margin) & (points <= high + margin), axis=1))[0]

        if limit2 is not None:
            candidates = inside(math.sqrt(limit2))
        else:
            margin, step = 0.0, extent * math.sqrt(k / n)
            candidates = inside(margin)                  # the block itself first: enough when it has k + 1 points
            while len(candidates) <= k and margin < 4 * extent:
                margin, step = margin + step, step * 2
                candidates = inside(margin)
            radius = math.sqrt(float(np.partition(_squared(points, queries, candidates), k - 1, axis=1)[:, k - 1].max()))
            if radius > margin:
                candidates = inside(radius)
        for chunk in range(0, len(queries), max(1, BLOCK_CELLS // len(candidates))):
            part = queries[chunk:chunk + max(1, BLOCK_CELLS // len(candidates))]
            d2 = _squared(points, part, candidates)
            if limit2 is not None:
                rows, cols = np.nonzero(d2 <= limit2)
            else:
                nearest = np.argpartition(d2, k - 1, axis=1)[:, :k]
                rows, cols = np.repeat(np.arange(len(part)), k), nearest.ravel()
            pairs += len(rows)
            if pairs > MAX_PAIRS:
                raise GeographyError(f"the distance band joins more than {MAX_PAIRS:,} pairs of points: narrow it or "
                                     "use k nearest neighbours")
            found_rows.append(part[rows])
            found_cols.append(candidates[cols])
    rows, cols = np.concatenate(found_rows), np.concatenate(found_cols)
    counts = np.bincount(rows, minlength=n)
    if not np.count_nonzero(counts):
        raise GeographyError("no point has a neighbour within the distance band: widen it")
    return rows, cols, 1.0 / counts[rows]


def _squared(points: np.ndarray, queries: np.ndarray, candidates: np.ndarray) -> np.ndarray:
    """Squared distances from each query to each candidate, a point to itself infinite."""
    difference = points[queries][:, None, :] - points[candidates][None, :, :]
    d2 = np.einsum("ijk,ijk->ij", difference, difference)
    d2[queries[:, None] == candidates[None, :]] = np.inf
    return d2


class _Sparse:
    """The sums Moran's I needs, on (rows, columns, weights) lists."""

    def __init__(self, n: int, rows: np.ndarray, cols: np.ndarray, values: np.ndarray):
        self.rows, self.cols, self.values = rows, cols, values
        self.s0 = float(values.sum())
        keys = np.concatenate([rows * n + cols, cols * n + rows])      # w_ij + w_ji summed per ordered pair
        _, inverse = np.unique(keys, return_inverse=True)
        symmetric = np.bincount(inverse, weights=np.concatenate([values, values]))
        self.s1 = 0.5 * float((symmetric ** 2).sum())
        self.s2 = float(((np.bincount(rows, values, n) + np.bincount(cols, values, n)) ** 2).sum())

    def quadratic(self, z: np.ndarray) -> float:
        return float((self.values * z[self.rows] * z[self.cols]).sum())


class _Dense:
    def __init__(self, w: np.ndarray):
        self.w, self.s0 = w, float(w.sum())
        self.s1 = 0.5 * float(((w + w.T) ** 2).sum())
        self.s2 = float(((w.sum(axis=1) + w.sum(axis=0)) ** 2).sum())

    def quadratic(self, z: np.ndarray) -> float:
        return float(z @ self.w @ z)


def morans_i(values, xs, ys, geographic: bool = True, k: int | None = 8, band_km: float | None = None,
             permutations: int = 999, seed: int = 12345, dense_limit: int = MAX_DENSE) -> dict:
    z_values = np.asarray(values, dtype=float)
    n = len(z_values)
    if n < 4:
        raise GeographyError("Moran's I needs at least 4 points")
    if n > MAX_POINTS:
        raise GeographyError(f"{n} points: more than {MAX_POINTS:,} need PySAL in run_python")
    if not np.all(np.isfinite(z_values)):
        raise GeographyError("every value must be a number")
    k_used = None if band_km else k
    sums = _Dense(weights(xs, ys, geographic, k_used, band_km)) if n <= dense_limit else \
        _Sparse(n, *sparse_weights(xs, ys, geographic, k_used, band_km))
    z = z_values - z_values.mean()
    denominator = float(z @ z)
    if denominator == 0:
        raise GeographyError("all values are equal: no spatial pattern to measure")
    s0, s1, s2 = sums.s0, sums.s1, sums.s2
    observed = n / s0 * sums.quadratic(z) / denominator
    expected = -1 / (n - 1)
    variance = (n * n * s1 - n * s2 + 3 * s0 * s0) / ((n * n - 1) * s0 * s0) - expected ** 2
    z_score = (observed - expected) / math.sqrt(variance) if variance > 0 else float("nan")
    p_normal = math.erfc(abs(z_score) / math.sqrt(2)) if math.isfinite(z_score) else float("nan")
    result = {"morans_i": round(observed, 6), "expected_i": round(expected, 6), "variance_normal": round(variance, 8),
              "z_score": round(z_score, 4), "p_value_normal_two_sided": round(p_normal, 6), "n": n,
              "weights": f"distance band {band_km} km" if band_km else f"{min(int(k or 8), n - 1)} nearest neighbours",
              "row_standardised": True}
    if isinstance(sums, _Sparse):
        result["weights_storage"] = f"sparse: {len(sums.values):,} neighbour pairs (more than {dense_limit:,} points)"
    permutations = max(0, min(9999, int(permutations)))
    if permutations:
        generator = np.random.default_rng(seed)
        simulated = np.empty(permutations)
        for i in range(permutations):
            shuffled = generator.permutation(z)
            simulated[i] = n / s0 * sums.quadratic(shuffled) / denominator
        larger = int(np.count_nonzero(simulated >= observed)) if observed >= expected else \
            int(np.count_nonzero(simulated <= observed))
        result.update(permutations=permutations, p_value_permutation=round((larger + 1) / (permutations + 1), 6),
                      seed=seed)
    result["interpretation_rule"] = ("I above E[I] with a small p-value = similar values cluster; below = neighbours "
                                     "differ (dispersion); p >= 0.05 = no evidence against spatial randomness")
    return result
