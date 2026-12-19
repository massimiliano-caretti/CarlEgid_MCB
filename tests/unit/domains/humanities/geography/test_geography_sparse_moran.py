"""
Moran's I beyond 5000 points (engine/domains/humanities/geography/spatial.py sparse_weights): the sparse path gives
the same statistic, variance and permutation p-value as the full n x n matrix on the same points (uniform,
clustered with far outliers, projected, k nearest and distance band), the same neighbours as a brute-force search,
a band too wide is refused, and the hand-computed line case holds on both paths.
"""

from __future__ import annotations

import numpy as np
import pytest

from engine.domains.humanities.geography import GeographyError, spatial


def _points(kind: str, n: int = 700):
    rng = np.random.default_rng(7)
    if kind == "clustered":
        xs = np.concatenate([rng.normal(10, 0.01, n - 6), rng.uniform(-170, 170, 6)])
        ys = np.concatenate([rng.normal(45, 0.01, n - 6), rng.uniform(-80, 80, 6)])
    else:
        xs, ys = rng.uniform(9, 12, n), rng.uniform(43, 46, n)
    return xs, ys, xs + rng.normal(0, 0.3, n)


@pytest.mark.parametrize("kind, geographic, options", [
    ("uniform", True, {"k": 8}), ("uniform", True, {"k": 1}), ("uniform", True, {"band_km": 30}),
    ("clustered", True, {"k": 8}), ("clustered", True, {"band_km": 0.5}),
    ("uniform", False, {"k": 6}), ("uniform", False, {"band_km": 0.2})])
def test_sparse_and_dense_agree(kind, geographic, options):
    xs, ys, values = _points(kind)
    dense = spatial.morans_i(values, xs, ys, geographic, permutations=199, **options)
    sparse = spatial.morans_i(values, xs, ys, geographic, permutations=199, dense_limit=0, **options)
    for key in ("morans_i", "variance_normal", "z_score", "p_value_permutation"):
        assert sparse[key] == pytest.approx(dense[key], rel=1e-9, abs=1e-12), key
    assert "weights_storage" in sparse and "weights_storage" not in dense


def test_sparse_neighbours_are_the_nearest():
    xs, ys, _ = _points("clustered", 600)
    rows, cols, values = spatial.sparse_weights(xs, ys, True, k=5)
    dense = spatial.weights(xs, ys, True, k=5)
    built = np.zeros_like(dense)
    built[rows, cols] = values
    assert np.array_equal(built > 0, dense > 0) and np.allclose(built.sum(axis=1), 1.0)


def test_line_case_and_limits(monkeypatch):
    line = spatial.morans_i([1, 2, 3, 4], [0, 1, 2, 3], [0, 0, 0, 0], band_km=120, permutations=0, dense_limit=0)
    assert line["morans_i"] == pytest.approx(0.4)            # the hand-computed value of the dense test
    monkeypatch.setattr(spatial, "MAX_PAIRS", 100)
    xs, ys, values = _points("uniform", 300)
    with pytest.raises(GeographyError, match="narrow it"):
        spatial.morans_i(values, xs, ys, True, band_km=500, dense_limit=0)
    monkeypatch.setattr(spatial, "MAX_POINTS", 50)
    with pytest.raises(GeographyError, match="PySAL"):
        spatial.morans_i(values, xs, ys)
