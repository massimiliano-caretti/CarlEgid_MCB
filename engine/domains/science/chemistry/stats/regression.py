"""Regression and calibration: weighted least squares, LOD / LOQ, Mandel's linearity test, standard addition."""

from __future__ import annotations

import math
from typing import Sequence

import numpy as np

from engine.domains.science.chemistry.stats.distributions import StatsError, _array, f_cdf, f_ppf, t_ppf


# --------------------------------------------------------------------------- #
# Regression and calibration
# --------------------------------------------------------------------------- #

def linear_fit(x: Sequence[float], y: Sequence[float], weights: Sequence[float] | None = None,
               confidence: float = 0.95) -> dict:
    xs, ys = _array(x, "x", 3), _array(y, "y", 3)
    if xs.size != ys.size:
        raise StatsError("x and y must have the same length")
    if np.ptp(xs) == 0:
        raise StatsError("all x values are equal: no slope")
    n = xs.size
    w = np.ones(n) if weights is None else _array(weights, "weights", n)
    if w.size != n or np.any(w <= 0):
        raise StatsError("one positive weight per point")
    w = w * n / w.sum()                                    # normalised: mean weight 1 (Miller & Miller)
    xw, yw = float((w * xs).sum() / n), float((w * ys).sum() / n)
    sxx = float((w * (xs - xw) ** 2).sum())
    b = float((w * (xs - xw) * (ys - yw)).sum() / sxx)
    a = yw - b * xw
    residuals = ys - (a + b * xs)
    s = math.sqrt(float((w * residuals ** 2).sum()) / (n - 2)) if n > 2 else 0.0
    sb = s / math.sqrt(sxx)
    sa = s * math.sqrt(float((w * xs ** 2).sum()) / (n * sxx))
    t = t_ppf(1 - (1 - confidence) / 2, n - 2)
    r = float(np.corrcoef(xs, ys)[0, 1]) if weights is None else None
    ss_tot = float((w * (ys - yw) ** 2).sum())
    r2 = 1 - float((w * residuals ** 2).sum()) / ss_tot if ss_tot else 1.0
    # check: the same fit by numpy least squares on the sqrt(w)-scaled design matrix
    design = np.column_stack([np.ones(n), xs]) * np.sqrt(w)[:, None]
    (a2, b2), *_ = np.linalg.lstsq(design, ys * np.sqrt(w), rcond=None)
    standardised = (residuals * np.sqrt(w) / s).tolist() if s else [0.0] * n
    level = round(confidence * 100)
    return {"n": n, "weighted": weights is not None, "slope": b, "intercept": a, "sd_slope": sb, "sd_intercept": sa,
            f"slope_ci{level}": [b - t * sb, b + t * sb], f"intercept_ci{level}": [a - t * sa, a + t * sa],
            "s_y_x": s, "r": r, "r2": r2, "residuals": residuals.tolist(), "standardised_residuals": standardised,
            "large_residuals": [i for i, v in enumerate(standardised) if abs(v) > 2.5],
            "_x_mean": xw, "_y_mean": yw, "_sxx": sxx, "_t": t,
            "check": {"lstsq_slope": float(b2), "lstsq_intercept": float(a2),
                      "agrees": math.isclose(b, b2, rel_tol=1e-9, abs_tol=1e-12) and
                      math.isclose(a, a2, rel_tol=1e-9, abs_tol=1e-9 * max(1.0, abs(a)))}}


def _public(fit: dict) -> dict:
    return {k: v for k, v in fit.items() if not k.startswith("_")}


def mandel_test(x: Sequence[float], y: Sequence[float], alpha: float = 0.01) -> dict:
    """Mandel's fitting test: is a quadratic fit significantly better than the line? (DIN 38402 / ISO 8466-1)"""
    xs, ys = _array(x, "x", 4), _array(y, "y", 4)
    n = xs.size
    if n < 5:
        raise StatsError("Mandel's test needs at least 5 calibration levels")
    s1 = math.sqrt(float(((ys - np.polyval(np.polyfit(xs, ys, 1), xs)) ** 2).sum()) / (n - 2))
    s2 = math.sqrt(float(((ys - np.polyval(np.polyfit(xs, ys, 2), xs)) ** 2).sum()) / (n - 3))
    ds2 = (n - 2) * s1 ** 2 - (n - 3) * s2 ** 2
    f = ds2 / s2 ** 2 if s2 else math.inf
    critical = f_ppf(1 - alpha, 1, n - 3)
    return {"test": "Mandel", "s_linear": s1, "s_quadratic": s2, "F": f, "F_critical": critical, "alpha": alpha,
            "p_value": 1 - f_cdf(f, 1, n - 3) if math.isfinite(f) else 0.0,
            "conclusion": "the quadratic fit is significantly better: the response is NOT linear over this range"
            if f > critical else "no significant departure from linearity"}


def calibration(x: Sequence[float], y: Sequence[float], weights: Sequence[float] | None = None,
                unknowns: Sequence[Sequence[float] | float] | None = None, confidence: float = 0.95,
                internal_standard: Sequence[float] | None = None, unknown_internal_standard: Sequence[float] | None
                = None) -> dict:
    """External calibration (optionally on the analyte / internal standard ratio) with LOD, LOQ and unknowns."""
    ys = _array(y, "y", 3)
    notes = []
    if internal_standard is not None:
        ratio_base = _array(internal_standard, "internal standard signals", ys.size)
        ys = ys / ratio_base
        notes.append("internal standard: the analyte / internal standard signal ratio was calibrated")
    fit = linear_fit(x, ys, weights, confidence)
    b, s = fit["slope"], fit["s_y_x"]
    result = _public(fit)
    if b == 0:
        raise StatsError("zero slope: no calibration")
    result["lod"] = 3.3 * s / abs(b)
    result["loq"] = 10 * s / abs(b)
    notes.append("LOD = 3.3 s(y/x)/b and LOQ = 10 s(y/x)/b (ICH Q2, from the residual standard deviation); confirm "
                 "them with blanks or low-level samples")
    xs = _array(x, "x", 3)
    if xs.size >= 5:
        result["linearity"] = mandel_test(xs, ys)
    found = []
    for index, raw in enumerate(unknowns or []):
        replicates = _array(raw if isinstance(raw, (list, tuple)) else [raw], f"unknown {index + 1}", 1)
        if unknown_internal_standard is not None:
            replicates = replicates / float(unknown_internal_standard[index])
        m, y0 = replicates.size, float(replicates.mean())
        x0 = (y0 - fit["intercept"]) / b
        if weights is None:
            s_x0 = (s / abs(b)) * math.sqrt(1 / m + 1 / fit["n"] + (y0 - fit["_y_mean"]) ** 2 / (b ** 2 * fit["_sxx"]))
        else:
            s_x0 = (s / abs(b)) * math.sqrt(1 / m + 1 / fit["n"] + (y0 - fit["_y_mean"]) ** 2 / (b ** 2 * fit["_sxx"]))
            notes.append("weighted x0 uncertainty uses unit weight for the unknown (Miller & Miller approximation)")
        level = round(confidence * 100)
        entry = {"signal_mean": y0, "replicates": m, "x0": x0, "sd_x0": s_x0,
                 f"x0_ci{level}": [x0 - fit["_t"] * s_x0, x0 + fit["_t"] * s_x0]}
        lo, hi = float(xs.min()), float(xs.max())
        if not lo <= x0 <= hi:
            entry["warning"] = f"outside the calibrated range ({lo:g} - {hi:g}): extrapolated, dilute or re-calibrate"
        elif x0 < result["loq"]:
            entry["warning"] = "below the LOQ: report as < LOQ (detected only if above the LOD)"
        found.append(entry)
    if found:
        result["unknowns"] = found
    result["notes"] = notes
    return result


def standard_addition(added: Sequence[float], signal: Sequence[float], confidence: float = 0.95,
                      dilution_factor: float = 1.0) -> dict:
    """Standard additions: the analyte in the measured solution = intercept / slope (the x-intercept magnitude)."""
    fit = linear_fit(added, signal, None, confidence)
    b, a, s, n = fit["slope"], fit["intercept"], fit["s_y_x"], fit["n"]
    if b <= 0 or a <= 0:
        raise StatsError("standard addition needs a positive slope and intercept (signal grows with the additions)")
    x_e = a / b
    s_xe = (s / b) * math.sqrt(1 / n + fit["_y_mean"] ** 2 / (b ** 2 * fit["_sxx"]))
    level = round(confidence * 100)
    return {**_public(fit), "concentration_in_measured_solution": x_e, "sd": s_xe,
            f"ci{level}": [x_e - fit["_t"] * s_xe, x_e + fit["_t"] * s_xe],
            "concentration_in_sample": x_e * dilution_factor,
            "notes": ["x-intercept extrapolation (Miller & Miller): the additions must stay in the linear range and "
                      "the blank must be subtracted beforehand"]}
