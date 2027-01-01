"""
Experimental-physics data analysis of the Physics agent, in CarlEgid's process with numpy (no lab hardware: the user
brings data, photos, videos and recordings):

  fit              weighted least squares with error bars: straight line, line through the origin, polynomial
                   (exact linear algebra), exponential, power law, sine, damped oscillation, Gaussian, or any
                   expression of x with named parameters (Levenberg-Marquardt). x uncertainties are folded in by the
                   effective-variance method. Returns parameters with standard uncertainties, covariance and
                   correlations, chi^2, degrees of freedom, reduced chi^2, the p-value, residuals and normalised
                   residuals, and a CHECK: the closed form / numpy.polyfit for linear models, a re-fit from a
                   different start for non-linear ones (scipy.optimize.curve_fit in the helper when installed).
  compatibility    |a - b| in standard deviations (theory vs measurement, two measurements) with the two-sided
                   p-value and the usual verdict
  weighted_mean    inverse-variance mean, its uncertainty and the Birge ratio (consistency of the inputs)
  chauvenet        outlier screening by Chauvenet's criterion (Grubbs / Dixon live in the chemistry statistics)
  design           how many points / repetitions for a target uncertainty, and over which range
  read_columns     the numeric columns of a CSV / TSV / Excel table (decimal comma recognised)

Uncertainty propagation (GUM + Monte Carlo) and the rounding of value and uncertainty are shared with the Chemistry
agent (engine/domains/science/chemistry/stats.py).
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Callable, Sequence

import numpy as np

from engine.domains.science.chemistry.stats import normal_cdf, round_to_uncertainty
from engine.domains.science.physics.expressions import compile_expression


class FitError(ValueError):
    """Data or a model that cannot be fitted (the message says why)."""


# --------------------------------------------------------------------------- #
# Distributions
# --------------------------------------------------------------------------- #

def _gammainc_upper_regularised(a: float, x: float) -> float:
    """Q(a, x) = Gamma(a, x) / Gamma(a): series for x < a + 1, continued fraction otherwise (Numerical Recipes)."""
    if x <= 0:
        return 1.0
    gln = math.lgamma(a)
    if x < a + 1:
        term = total = 1.0 / a
        ap = a
        for _ in range(10_000):
            ap += 1
            term *= x / ap
            total += term
            if abs(term) < abs(total) * 1e-15:
                break
        return max(0.0, 1.0 - total * math.exp(-x + a * math.log(x) - gln))
    b = x + 1 - a
    c = 1 / 1e-300
    d = 1 / b
    h = d
    for i in range(1, 10_000):
        an = -i * (i - a)
        b += 2
        d = an * d + b
        d = 1e-300 if abs(d) < 1e-300 else d
        c = b + an / c
        c = 1e-300 if abs(c) < 1e-300 else c
        d = 1 / d
        delta = d * c
        h *= delta
        if abs(delta - 1) < 1e-15:
            break
    return math.exp(-x + a * math.log(x) - gln) * h


def chi2_sf(chi2: float, dof: int) -> float:
    """P(chi^2_dof >= chi2): the p-value of a goodness-of-fit test."""
    if dof <= 0:
        return float("nan")
    return _gammainc_upper_regularised(dof / 2, chi2 / 2)


# --------------------------------------------------------------------------- #
# Reading tables
# --------------------------------------------------------------------------- #

def read_columns(path: Path, columns: Sequence[str | int] | None = None) -> dict:
    """{"header", "columns": {name: array}} of a CSV / TSV / space-separated / Excel table."""
    from engine.domains.science.chemistry.signals import _number, _table_rows

    header, body = _table_rows(Path(path))
    decimal_comma = sum(1 for row in body[:50] for c in row if re.fullmatch(r"\s*-?\d+,\d+\s*", c)) > \
        sum(1 for row in body[:50] for c in row if re.fullmatch(r"\s*-?\d+\.\d+\s*", c))
    width = max((len(row) for row in body), default=0)
    names = [header[i] if i < len(header) and header[i] else f"column {i}" for i in range(width)]

    def index(column) -> int:
        if isinstance(column, int) or str(column).isdigit():
            return int(column)
        lowered = [n.lower() for n in names]
        if str(column).lower() in lowered:
            return lowered.index(str(column).lower())
        raise FitError(f"column {column!r} not found; columns: {', '.join(names)}")

    wanted = [index(c) for c in columns] if columns else list(range(width))
    data = {names[i]: np.array([_number(row[i], decimal_comma) if i < len(row) else None for row in body],
                               dtype=float) for i in wanted}
    keep = np.all(np.isfinite(np.vstack(list(data.values()))), axis=0) if data else np.array([], bool)
    return {"header": [names[i] for i in wanted], "rows": int(keep.sum()),
            "columns": {name: values[keep] for name, values in data.items()}}


# --------------------------------------------------------------------------- #
# Models
# --------------------------------------------------------------------------- #

MODELS: dict[str, tuple[str, tuple[str, ...]]] = {
    "linear": ("a + b*x", ("a", "b")),
    "proportional": ("b*x", ("b",)),
    "exponential": ("A*exp(-x/tau) + c", ("A", "tau", "c")),
    "exponential_growth": ("A*exp(x/tau)", ("A", "tau")),
    "power": ("A*x**n", ("A", "n")),
    "sine": ("A*sin(omega*x + phi) + c", ("A", "omega", "phi", "c")),
    "damped": ("A*exp(-gamma*x)*cos(omega*x + phi) + c", ("A", "gamma", "omega", "phi", "c")),
    "gaussian": ("A*exp(-(x - mu)**2/(2*sigma**2)) + c", ("A", "mu", "sigma", "c")),
}


def _initial_guess(model: str, x: np.ndarray, y: np.ndarray) -> list[float]:
    span = float(np.ptp(x)) or 1.0
    if model == "exponential":
        c = float(y[np.argmax(x)])
        return [float(y[np.argmin(x)] - c) or 1.0, span / 3, c]
    if model == "exponential_growth":
        positive = y > 0
        if positive.sum() >= 2:
            slope, intercept = np.polyfit(x[positive], np.log(y[positive]), 1)
            return [float(np.exp(intercept)), float(1 / slope) if slope else span]
        return [1.0, span]
    if model == "power":
        good = (x > 0) & (y > 0)
        if good.sum() >= 2:
            n, logA = np.polyfit(np.log(x[good]), np.log(y[good]), 1)
            return [float(np.exp(logA)), float(n)]
        return [1.0, 1.0]
    if model in ("sine", "damped"):
        order = np.argsort(x)
        xs, ys = x[order], y[order]
        c = float(np.mean(ys))
        amplitude = float((np.max(ys) - np.min(ys)) / 2) or 1.0
        # frequency from the largest peak of a resampled FFT
        grid = np.linspace(xs[0], xs[-1], max(64, 4 * len(xs)))
        resampled = np.interp(grid, xs, ys) - c
        spectrum = np.abs(np.fft.rfft(resampled))
        freqs = np.fft.rfftfreq(grid.size, grid[1] - grid[0])
        k = int(np.argmax(spectrum[1:]) + 1) if spectrum.size > 1 else 1
        omega = 2 * math.pi * float(freqs[k]) if freqs.size > k else 2 * math.pi / span
        guess = [amplitude, omega, 0.0, c] if model == "sine" else [amplitude, 1.0 / span, omega, 0.0, c]
        return guess
    if model == "gaussian":
        c = float(np.min(y))
        k = int(np.argmax(y))
        weights = np.clip(y - c, 0, None)
        sigma = math.sqrt(float(np.sum(weights * (x - x[k]) ** 2) / np.sum(weights))) if weights.sum() else span / 6
        return [float(y[k] - c), float(x[k]), sigma or span / 6, c]
    return []


def _levenberg_marquardt(function: Callable[[np.ndarray], np.ndarray], start: np.ndarray, y: np.ndarray,
                         weights: np.ndarray, max_iterations: int = 500) -> tuple[np.ndarray, bool]:
    """Minimises sum(weights * (y - f(p))^2); numerical Jacobian; returns (p, converged)."""
    p = np.array(start, dtype=float)
    lam = 1e-3

    def cost(params):
        with np.errstate(all="ignore"):
            r = y - function(params)
        value = float(np.sum(weights * r ** 2))
        return value if math.isfinite(value) else math.inf, r

    current, residual = cost(p)
    if not math.isfinite(current):
        raise FitError("the model cannot be evaluated at the starting values: give better p0")
    for _ in range(max_iterations):
        jac = _jacobian(function, p)
        jw = jac * weights[:, None]
        a = jac.T @ jw
        g = jw.T @ residual
        improved = False
        for _ in range(30):
            try:
                step = np.linalg.solve(a + lam * np.diag(np.diag(a) + 1e-300), g)
            except np.linalg.LinAlgError:
                lam *= 10
                continue
            trial = p + step
            value, r = cost(trial)
            if value < current:
                converged = (current - value) <= 1e-14 * max(current, 1e-300) or np.all(
                    np.abs(step) <= 1e-12 * (np.abs(p) + 1e-12))
                p, current, residual = trial, value, r
                lam = max(lam / 10, 1e-12)
                improved = True
                if converged:
                    return p, True
                break
            lam *= 10
        if not improved:
            return p, True                      # no step lowers the cost: a minimum (within precision)
    return p, False


def _jacobian(function: Callable[[np.ndarray], np.ndarray], p: np.ndarray) -> np.ndarray:
    base = np.asarray(function(p), dtype=float)
    jac = np.empty((base.size, p.size))
    for i in range(p.size):
        h = 1e-7 * max(abs(p[i]), 1e-7)
        up, down = p.copy(), p.copy()
        up[i] += h
        down[i] -= h
        with np.errstate(all="ignore"):
            jac[:, i] = (np.asarray(function(up)) - np.asarray(function(down))) / (2 * h)
    return jac


def _model_function(model: str, expression: str | None, parameters: Sequence[str] | None,
                    x: np.ndarray, degree: int) -> tuple[Callable, list[str], str]:
    if model == "polynomial":
        names = [f"c{i}" for i in range(int(degree) + 1)]
        text = " + ".join(f"c{i}*x**{i}" if i else "c0" for i in range(int(degree) + 1))
        return (lambda p, xx=x: np.polynomial.polynomial.polyval(xx, p)), names, text
    if model == "expression":
        if not expression or not parameters:
            raise FitError("model expression needs expression (in x) and parameters (their names)")
        text, names = str(expression), [str(n) for n in parameters]
    elif model in MODELS:
        text, names = MODELS[model][0], list(MODELS[model][1])
    else:
        raise FitError(f"unknown model {model!r}: {', '.join(['polynomial', 'expression', *MODELS])}")
    evaluate = compile_expression(text)

    def function(p, xx=x):
        values = evaluate({"x": xx, **dict(zip(names, p))})
        return np.broadcast_to(np.asarray(values, dtype=float), np.shape(xx))

    return function, names, text


def fit(x: Sequence[float], y: Sequence[float], sigma_y: Sequence[float] | float | None = None,
        sigma_x: Sequence[float] | float | None = None, model: str = "linear", degree: int = 2,
        expression: str | None = None, parameters: Sequence[str] | None = None,
        p0: Sequence[float] | None = None, confidence: float = 0.95) -> dict:
    """
    Weighted least-squares fit of y(x). Without sigma_y the uncertainties are estimated from the scatter (the
    covariance is scaled by the reduced chi^2 and no goodness-of-fit test is possible: said in the result).
    """
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    if x.shape != y.shape or x.size < 2:
        raise FitError("x and y need the same length (at least 2 points)")
    n = x.size
    given_errors = sigma_y is not None
    sy = np.broadcast_to(np.asarray(sigma_y if given_errors else 1.0, dtype=float), (n,)).astype(float)
    if np.any(sy <= 0):
        raise FitError("every sigma_y must be > 0")
    sx = np.broadcast_to(np.asarray(sigma_x, dtype=float), (n,)).astype(float) if sigma_x is not None else None
    model = str(model or "linear").lower()
    function, names, text = _model_function(model, expression, parameters, x, degree)
    k = len(names)
    dof = n - k
    if dof < 0:
        raise FitError(f"{n} points cannot determine {k} parameters")
    linear = model in ("linear", "proportional", "polynomial")
    sigma_eff = sy.copy()
    start = None
    for _ in range(4 if sx is not None else 1):         # effective variance: sigma^2 = sy^2 + (f'(x) sx)^2
        w = 1 / sigma_eff ** 2
        if linear:
            if model == "proportional":
                design = x[:, None]
            else:
                design = np.vander(x, (1 if model == "linear" else int(degree)) + 1, increasing=True)
            aw = design * w[:, None]
            normal = design.T @ aw
            try:
                params = np.linalg.solve(normal, aw.T @ y)
            except np.linalg.LinAlgError:
                raise FitError("the x values do not determine the parameters (all equal?)") from None
            converged = True
        else:
            guess = np.asarray(p0 if p0 is not None else (start if start is not None else
                                                          _initial_guess(model, x, y)), dtype=float)
            if guess.size != k:
                raise FitError(f"p0 needs {k} values ({', '.join(names)})")
            params, converged = _levenberg_marquardt(function, guess, y, w)
            start = params
        if sx is None:
            break
        slope = np.gradient(function(params), x) if n > 2 else np.full(n, (y[1] - y[0]) / (x[1] - x[0]))
        sigma_eff = np.sqrt(sy ** 2 + (slope * sx) ** 2)
    w = 1 / sigma_eff ** 2
    jac = _jacobian(function, params) if not linear else (
        x[:, None] if model == "proportional" else np.vander(x, (1 if model == "linear" else int(degree)) + 1,
                                                             increasing=True))
    with np.errstate(all="ignore"):
        prediction = np.asarray(function(params), dtype=float)
    residuals = y - prediction
    chi2 = float(np.sum(w * residuals ** 2))
    try:
        covariance = np.linalg.inv(jac.T @ (jac * w[:, None]))
    except np.linalg.LinAlgError:
        raise FitError("the parameters are not determined by these data (singular matrix): fix one or change "
                       "the model") from None
    reduced = chi2 / dof if dof > 0 else float("nan")
    notes = []
    if not given_errors:
        if dof > 0:
            covariance = covariance * reduced
        notes.append("no sigma_y given: uncertainties estimated from the scatter (covariance scaled by the reduced "
                     "chi^2); no goodness-of-fit test is possible")
    errors = np.sqrt(np.clip(np.diag(covariance), 0, None))
    with np.errstate(all="ignore"):
        correlation = covariance / np.outer(errors, errors)
    p_value = chi2_sf(chi2, dof) if given_errors and dof > 0 else None
    rows = []
    for name, v, e in zip(names, params, errors):
        row = {"name": name, "value": float(v), "uncertainty": float(e)}
        if e > 0:
            row["rounded"] = round_to_uncertainty(float(v), float(e))
        rows.append(row)
    result = {
        "model": text, "points": n, "parameters": rows,
        "covariance": covariance.tolist(), "correlation": np.nan_to_num(correlation).tolist(),
        "chi2": chi2, "dof": dof, "reduced_chi2": reduced, "p_value": p_value,
        "residuals": residuals.tolist(), "normalised_residuals": (residuals / sigma_eff).tolist(),
        "converged": bool(converged), "x_uncertainties": "effective variance" if sx is not None else "none",
        "notes": notes,
    }
    if p_value is not None:
        result["verdict"] = ("chi^2 too large: the model or the error bars do not describe the data" if p_value < 0.01
                             else "chi^2 suspiciously small: error bars probably overestimated" if p_value > 0.99
                             else "good fit: chi^2 consistent with the error bars")
    result["check"] = _fit_check(model, x, y, sigma_eff, params, function, names, degree, linear)
    if not linear:
        notes.extend(_model_hints(model, x, y, names, params, errors, result["check"]["agrees"]))
    return result


def _log_trend(x: np.ndarray, y: np.ndarray) -> tuple[float, float] | None:
    """Slope and r^2 of log(y) against x, when every y is positive (an exponential is a line there)."""
    if x.size < 3 or np.any(y <= 0) or np.ptp(x) == 0:
        return None
    logs = np.log(y)
    slope, intercept = np.polyfit(x, logs, 1)
    spread = float(np.sum((logs - logs.mean()) ** 2))
    if spread == 0:
        return None
    r2 = 1 - float(np.sum((logs - (slope * x + intercept)) ** 2)) / spread
    return float(slope), r2


def _model_hints(model: str, x, y, names, params, errors, stable: bool) -> list[str]:
    """
    Plain-words warnings for a non-linear fit that 'converged' to parameters the data do not fix. Loose parameters
    are named only when the re-fit from a perturbed start also moved them (a parameter whose true value is 0 has an
    uncertainty larger than its value and is still fine).
    """
    hints = []
    loose = [] if stable else [name for name, v, e in zip(names, params, errors)
                               if not np.isfinite(e) or (e > abs(v) and e > 0)]
    if loose:
        hints.append(f"{', '.join(loose)} not determined by these data (uncertainty larger than the value): the "
                     "model probably does not describe them")
    trend = _log_trend(x, y) if model in ("exponential", "exponential_growth") else None
    if trend is not None and trend[1] >= 0.9:
        if model == "exponential" and trend[0] > 0:
            hints.append("the data grow exponentially: use the model exponential_growth (A*exp(x/tau))")
        elif model == "exponential_growth" and trend[0] < 0:
            hints.append("the data decay exponentially: use the model exponential (A*exp(-x/tau) + c)")
    return hints


def _fit_check(model: str, x, y, sigma, params, function, names, degree, linear) -> dict:
    w = 1 / sigma ** 2
    if model == "linear":
        s, sx_, sy_, sxx, sxy = w.sum(), (w * x).sum(), (w * y).sum(), (w * x * x).sum(), (w * x * y).sum()
        delta = s * sxx - sx_ ** 2
        b = (s * sxy - sx_ * sy_) / delta
        a = (sxx * sy_ - sx_ * sxy) / delta
        other = np.array([a, b])
        method = "closed-form weighted sums"
    elif model == "proportional":
        other = np.array([(w * x * y).sum() / (w * x * x).sum()])
        method = "closed form sum(w x y) / sum(w x^2)"
    elif model == "polynomial":
        other = np.polynomial.polynomial.polyfit(x, y, int(degree), w=1 / sigma)
        method = "numpy polyfit"
    else:
        start = np.asarray(params) * (1 + 0.15 * np.cos(np.arange(len(params)) + 1.0))
        try:
            other, _ = _levenberg_marquardt(function, start, y, w)
        except FitError:
            return {"method": "re-fit from a perturbed start", "agrees": False}
        method = "re-fit from a perturbed start (local minimum test)"
    scale = np.maximum(np.abs(params), 1e-12)
    agrees = bool(np.all(np.abs(other - params) <= 1e-6 * scale + 1e-9) if linear else
                  np.all(np.abs(other - params) <= 1e-3 * scale + 1e-9))
    return {"method": method, "parameters": dict(zip(names, map(float, other))), "agrees": agrees}


# --------------------------------------------------------------------------- #
# Comparisons
# --------------------------------------------------------------------------- #

def compatibility(a: float, ua: float, b: float, ub: float = 0.0) -> dict:
    """Distance of two values in combined standard deviations (b may be a theory value with ub = 0)."""
    combined = math.hypot(float(ua), float(ub))
    if combined <= 0:
        raise FitError("at least one uncertainty must be > 0")
    z = abs(float(a) - float(b)) / combined
    p = 2 * (1 - normal_cdf(z))
    verdict = ("compatible (< 1 sigma)" if z < 1 else "compatible within 2 sigma" if z < 2 else
               "marginal (2-3 sigma): check systematics" if z < 3 else "INCOMPATIBLE (> 3 sigma)")
    return {"difference": float(a) - float(b), "combined_uncertainty": combined, "sigmas": z,
            "p_value_two_sided": p, "verdict": verdict, "assumption": "independent, Gaussian uncertainties"}


def weighted_mean(values: Sequence[float], uncertainties: Sequence[float]) -> dict:
    v = np.asarray(values, dtype=float)
    u = np.asarray(uncertainties, dtype=float)
    if v.size < 2 or v.shape != u.shape or np.any(u <= 0):
        raise FitError("give at least 2 values and as many uncertainties > 0")
    w = 1 / u ** 2
    mean = float(np.sum(w * v) / np.sum(w))
    error = float(1 / math.sqrt(np.sum(w)))
    chi2 = float(np.sum(w * (v - mean) ** 2))
    birge = math.sqrt(chi2 / (v.size - 1))
    return {"mean": mean, "uncertainty": error, "rounded": round_to_uncertainty(mean, error), "chi2": chi2,
            "dof": v.size - 1, "birge_ratio": birge, "p_value": chi2_sf(chi2, v.size - 1),
            "note": "Birge ratio >> 1: the values scatter more than their uncertainties allow (inflate the "
                    "uncertainty by it, or look for a systematic error)",
            "check": {"unweighted_mean": float(v.mean())}}


def chauvenet(values: Sequence[float]) -> dict:
    """Chauvenet's criterion: a value is suspect when N * P(|z| >= z_i) < 0.5 (investigate before removing it)."""
    v = np.asarray(values, dtype=float)
    if v.size < 3:
        raise FitError("at least 3 values")
    mean, sd = float(v.mean()), float(v.std(ddof=1))
    rows = []
    for value in v:
        z = abs(value - mean) / sd if sd else 0.0
        expected = v.size * 2 * (1 - normal_cdf(z))
        rows.append({"value": float(value), "z": z, "expected_count": expected, "suspect": expected < 0.5})
    return {"mean": mean, "sd": sd, "n": int(v.size), "values": rows,
            "suspects": [r["value"] for r in rows if r["suspect"]],
            "note": "never remove a point only because of a test: look for its cause, and report it"}


def design(kind: str = "slope", sigma_y: float = 1.0, x_min: float = 0.0, x_max: float = 1.0, points: int = 10,
           target_uncertainty: float | None = None, sd: float | None = None) -> dict:
    """
    slope: the uncertainty of a straight-line slope with N equally spaced points over [x_min, x_max] (and with the
    points split between the two ends), the N needed for a target; mean: the repetitions needed so that sd / sqrt(N)
    reaches the target.
    """
    if kind == "mean":
        if sd is None or not target_uncertainty:
            raise FitError("mean: give sd (of one measurement) and target_uncertainty")
        needed = math.ceil((float(sd) / float(target_uncertainty)) ** 2)
        return {"kind": "mean", "repetitions_needed": max(needed, 2), "uncertainty_with_10": float(sd) / math.sqrt(10)}
    n, span = int(points), float(x_max) - float(x_min)
    if n < 3 or span <= 0:
        raise FitError("slope: give points >= 3 and x_max > x_min")
    spread = span ** 2 * n * (n + 1) / (12 * (n - 1))             # sum (x - mean)^2 for N equally spaced points
    sigma_b = float(sigma_y) / math.sqrt(spread)
    x = np.linspace(float(x_min), float(x_max), n)
    check = float(sigma_y) / math.sqrt(float(np.sum((x - x.mean()) ** 2)))
    data = {"kind": "slope", "points": n, "slope_uncertainty_equal_spacing": sigma_b,
            "slope_uncertainty_ends_only": float(sigma_y) * 2 / (span * math.sqrt(n)),
            "advice": "equal spacing over the widest safe range checks linearity; putting the points at the two ends "
                      "gives the smallest slope uncertainty but cannot show a curvature",
            "check": {"direct_sum": check, "agrees": abs(check - sigma_b) <= 1e-9 * sigma_b}}
    if target_uncertainty:
        m = 3
        while m < 100_000 and float(sigma_y) / math.sqrt(span ** 2 * m * (m + 1) / (12 * (m - 1))) > float(
                target_uncertainty):
            m += 1
        data["points_needed_for_target"] = m
    return data
