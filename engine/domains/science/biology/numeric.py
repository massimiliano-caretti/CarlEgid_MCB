"""
Numerical core of the Biology agent, in plain Python + numpy (the engine's environment has no SciPy): every number
the agent reports is computed here or in the other engine/domains/science/biology modules, never by the model.

  chi2_sf(x, df)                 upper tail of the chi-square distribution (regularised incomplete gamma)
  t_sf2(t, df) / t_ppf(q, df)    two-sided p-value / quantile of Student's t (regularised incomplete beta)
  fit_curve(model, x, y, p0)     non-linear least squares (Levenberg-Marquardt, numerical Jacobian): parameters,
                                 standard errors and 95 % confidence intervals from the covariance, R^2, AICc
  linear_fit(x, y)               ordinary least squares line with standard errors
  integrate(f, y0, t_end, dt)    fixed-step 4th-order Runge-Kutta for the ODE models (logistic, Lotka-Volterra,
                                 SIR / SEIR, SBML mass-action networks)

The algorithms are the textbook ones (Numerical Recipes for the special functions, Marquardt 1963 for the fit); the
tests check them against values computed independently.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable, Sequence

import numpy as np


class BiologyError(ValueError):
    """A computation that cannot be made with the data given (the text says why, for the user)."""


# --------------------------------------------------------------------------- #
# Special functions
# --------------------------------------------------------------------------- #

def _gamma_series(a: float, x: float) -> float:
    total = term = 1.0 / a
    n = a
    for _ in range(1000):
        n += 1.0
        term *= x / n
        total += term
        if abs(term) < abs(total) * 1e-15:
            break
    return total * math.exp(-x + a * math.log(x) - math.lgamma(a))


def _gamma_fraction(a: float, x: float) -> float:
    tiny = 1e-300
    b = x + 1.0 - a
    c = 1.0 / tiny
    d = 1.0 / b
    h = d
    for i in range(1, 1000):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        d = tiny if abs(d) < tiny else d
        c = b + an / c
        c = tiny if abs(c) < tiny else c
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-15:
            break
    return math.exp(-x + a * math.log(x) - math.lgamma(a)) * h


def gamma_q(a: float, x: float) -> float:
    """Regularised upper incomplete gamma Q(a, x)."""
    if x <= 0:
        return 1.0
    if x < a + 1.0:
        return max(0.0, 1.0 - _gamma_series(a, x))
    return min(1.0, _gamma_fraction(a, x))


def chi2_sf(x: float, df: int) -> float:
    """P(X >= x) for a chi-square with df degrees of freedom."""
    if df <= 0:
        raise BiologyError("the chi-square test needs at least 1 degree of freedom")
    return gamma_q(df / 2.0, max(0.0, x) / 2.0)


def _beta_fraction(a: float, b: float, x: float) -> float:
    tiny = 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = tiny if abs(d) < tiny else d
    d = 1.0 / d
    h = d
    for m in range(1, 1000):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = tiny if abs(d) < tiny else d
        c = 1.0 + aa / c
        c = tiny if abs(c) < tiny else c
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = tiny if abs(d) < tiny else d
        c = 1.0 + aa / c
        c = tiny if abs(c) < tiny else c
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-15:
            break
    return h


def beta_inc(a: float, b: float, x: float) -> float:
    """Regularised incomplete beta I_x(a, b)."""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x))
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _beta_fraction(a, b, x) / a
    return 1.0 - front * _beta_fraction(b, a, 1.0 - x) / b


def t_sf2(t: float, df: float) -> float:
    """Two-sided p-value of Student's t."""
    if df <= 0:
        raise BiologyError("Student's t needs positive degrees of freedom")
    return beta_inc(df / 2.0, 0.5, df / (df + t * t))


def t_ppf(q: float, df: float) -> float:
    """The t such that P(T <= t) = q (bisection on the exact CDF)."""
    if not 0.0 < q < 1.0:
        raise BiologyError("the quantile must be between 0 and 1")
    if q == 0.5:
        return 0.0
    upper_tail = 1.0 - q if q > 0.5 else q              # one-sided tail beyond |t|
    low, high = 0.0, 1.0
    while t_sf2(high, df) / 2.0 > upper_tail:
        high *= 2.0
        if high > 1e8:
            break
    for _ in range(200):
        mid = (low + high) / 2.0
        if t_sf2(mid, df) / 2.0 > upper_tail:
            low = mid
        else:
            high = mid
    value = (low + high) / 2.0
    return value if q > 0.5 else -value


def norm_sf(z: float) -> float:
    """P(Z >= z) of the standard normal."""
    return 0.5 * math.erfc(z / math.sqrt(2.0))


def wilson_interval(successes: float, total: float, z: float = 1.959963984540054) -> tuple[float, float]:
    """95 % Wilson score interval of a proportion."""
    if total <= 0:
        raise BiologyError("a proportion needs a positive total")
    p = successes / total
    centre = (p + z * z / (2 * total)) / (1 + z * z / total)
    half = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / (1 + z * z / total)
    return max(0.0, centre - half), min(1.0, centre + half)


# --------------------------------------------------------------------------- #
# Fits
# --------------------------------------------------------------------------- #

@dataclass
class Fit:
    """Result of a least-squares fit."""
    names: list[str]
    values: list[float]
    errors: list[float]                     # standard errors (nan when the covariance cannot be estimated)
    ci95: list[tuple[float, float]]
    n: int
    rss: float
    r2: float
    aicc: float
    converged: bool
    notes: list[str] = field(default_factory=list)

    def params(self) -> dict[str, float]:
        return dict(zip(self.names, self.values))

    def lines(self, digits: int = 4) -> list[str]:
        out = []
        for name, value, error, (low, high) in zip(self.names, self.values, self.errors, self.ci95):
            if math.isfinite(error):
                out.append(f"{name} = {value:.{digits}g} ± {error:.2g} (SE; 95% CI {low:.{digits}g} to "
                           f"{high:.{digits}g})")
            else:
                out.append(f"{name} = {value:.{digits}g} (standard error not estimable)")
        return out

    def quality(self) -> str:
        aicc = f"{self.aicc:.4g}" if math.isfinite(self.aicc) else "not defined (too few points)"
        return f"n = {self.n}, R² = {self.r2:.4f}, residual SS = {self.rss:.4g}, AICc = {aicc}"


def as_array(values: Sequence, name: str) -> np.ndarray:
    try:
        array = np.asarray([float(v) for v in values], dtype=float)
    except (TypeError, ValueError) as exc:
        raise BiologyError(f"{name}: numbers expected ({exc})") from exc
    if not np.all(np.isfinite(array)):
        raise BiologyError(f"{name}: every value must be a finite number")
    return array


def _aicc(rss: float, n: int, k: int) -> float:
    if rss <= 0:
        rss = 1e-300
    aic = n * math.log(rss / n) + 2 * k
    return aic + (2 * k * (k + 1)) / (n - k - 1) if n - k - 1 > 0 else float("nan")


def fit_curve(model: Callable[[object, np.ndarray], np.ndarray], x, y: np.ndarray, p0: Sequence[float],
              names: Sequence[str], max_iter: int = 500) -> Fit:
    """Levenberg-Marquardt least squares of y = model(x, p); x may be an array or a tuple of arrays."""
    y = np.asarray(y, dtype=float)
    p = np.asarray(p0, dtype=float)
    n, k = y.size, p.size
    if n <= k:
        raise BiologyError(f"{n} points cannot fit {k} parameters: give more data points")

    def residuals(params):
        with np.errstate(all="ignore"):
            return y - np.asarray(model(x, params), dtype=float)

    def jacobian(params):
        columns = []
        for i in range(k):
            step = 1e-6 * max(abs(params[i]), 1e-6)
            up, down = params.copy(), params.copy()
            up[i] += step
            down[i] -= step
            with np.errstate(all="ignore"):
                columns.append((np.asarray(model(x, up)) - np.asarray(model(x, down))) / (2 * step))
        return np.column_stack(columns)

    r = residuals(p)
    if not np.all(np.isfinite(r)):
        raise BiologyError("the model cannot be evaluated at the starting values: give other initial guesses")
    cost, damping, converged = float(r @ r), 1e-3, False
    for _ in range(max_iter):
        jac = jacobian(p)
        normal, gradient = jac.T @ jac, jac.T @ r
        improved = False
        while damping < 1e15:
            try:
                step = np.linalg.solve(normal + damping * np.diag(np.diag(normal) + 1e-12), gradient)
            except np.linalg.LinAlgError:
                damping *= 10
                continue
            trial = p + step
            trial_r = residuals(trial)
            trial_cost = float(trial_r @ trial_r) if np.all(np.isfinite(trial_r)) else math.inf
            if trial_cost < cost:
                small = abs(cost - trial_cost) <= 1e-14 * max(cost, 1e-300) or \
                    np.linalg.norm(step) <= 1e-12 * (np.linalg.norm(p) + 1e-12)
                p, r, cost = trial, trial_r, trial_cost
                damping = max(damping / 10, 1e-12)
                improved = True
                converged = converged or small
                break
            damping *= 10
        if not improved:                        # no step lowers the residuals any more: a minimum
            converged = True
        if converged:
            break
    dof = n - k
    jac = jacobian(p)
    notes = []
    try:
        covariance = np.linalg.inv(jac.T @ jac) * (cost / dof)
        errors = [float(math.sqrt(v)) if v >= 0 else float("nan") for v in np.diag(covariance)]
    except np.linalg.LinAlgError:
        errors = [float("nan")] * k
        notes.append("the parameters are not identifiable from these data (singular covariance)")
    quantile = t_ppf(0.975, dof)
    ci = [(float(v - quantile * e), float(v + quantile * e)) if math.isfinite(e) else (float("nan"), float("nan"))
          for v, e in zip(p, errors)]
    total = float(((y - y.mean()) ** 2).sum())
    r2 = 1.0 - cost / total if total > 0 else float("nan")
    return Fit(list(names), [float(v) for v in p], errors, ci, n, cost, r2, _aicc(cost, n, k), converged, notes)


def linear_fit(x: np.ndarray, y: np.ndarray) -> Fit:
    """y = intercept + slope * x by ordinary least squares."""
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    n = x.size
    if n < 3:
        raise BiologyError("a line with standard errors needs at least 3 points")
    mean_x = x.mean()
    sxx = float(((x - mean_x) ** 2).sum())
    if sxx == 0:
        raise BiologyError("all x values are equal: no line can be fitted")
    slope = float(((x - mean_x) * (y - y.mean())).sum() / sxx)
    intercept = float(y.mean() - slope * mean_x)
    residual = y - (intercept + slope * x)
    rss = float(residual @ residual)
    s2 = rss / (n - 2)
    se_slope = math.sqrt(s2 / sxx)
    se_intercept = math.sqrt(s2 * (1.0 / n + mean_x ** 2 / sxx))
    quantile = t_ppf(0.975, n - 2)
    total = float(((y - y.mean()) ** 2).sum())
    return Fit(["intercept", "slope"], [intercept, slope], [se_intercept, se_slope],
               [(intercept - quantile * se_intercept, intercept + quantile * se_intercept),
                (slope - quantile * se_slope, slope + quantile * se_slope)],
               n, rss, 1.0 - rss / total if total > 0 else float("nan"), _aicc(rss, n, 2), True)


# --------------------------------------------------------------------------- #
# ODEs
# --------------------------------------------------------------------------- #

MAX_STEPS = 2_000_000


def integrate(rhs: Callable[[float, np.ndarray], np.ndarray], y0: Sequence[float], t_end: float, dt: float,
              points: int = 201, nonnegative: bool = True) -> tuple[np.ndarray, np.ndarray]:
    """Fixed-step RK4 from t = 0 to t_end; returns (times, states) sampled at `points` evenly spaced times."""
    if t_end <= 0 or dt <= 0:
        raise BiologyError("the simulated time and the step must be positive")
    steps = int(math.ceil(t_end / dt))
    if steps > MAX_STEPS:
        raise BiologyError(f"{steps} steps are too many: use a larger step (dt) or a shorter time")
    dt = t_end / steps
    points = max(2, min(points, steps + 1))
    sample_at = set(np.round(np.linspace(0, steps, points)).astype(int).tolist())
    y = np.asarray(y0, dtype=float)
    times, states = [], []
    t = 0.0
    for i in range(steps + 1):
        if i in sample_at:
            times.append(t)
            states.append(y.copy())
        if i == steps:
            break
        k1 = rhs(t, y)
        k2 = rhs(t + dt / 2, y + dt / 2 * k1)
        k3 = rhs(t + dt / 2, y + dt / 2 * k2)
        k4 = rhs(t + dt, y + dt * k3)
        y = y + dt / 6 * (k1 + 2 * k2 + 2 * k3 + k4)
        if nonnegative:
            y = np.maximum(y, 0.0)
        if not np.all(np.isfinite(y)):
            raise BiologyError(f"the simulation diverged at t = {t:.4g}: use a smaller step (dt)")
        t = (i + 1) * dt
    return np.asarray(times), np.asarray(states)


# --------------------------------------------------------------------------- #
# What a computation returns to its tool
# --------------------------------------------------------------------------- #

@dataclass
class Series:
    """One line / point set of a chart."""
    label: str
    x: list[float]
    y: list[float]
    points: bool = False                    # markers only (data) instead of a line (model)


@dataclass
class Report:
    """The text of the result, the rows of its table (CSV) and the series of its chart."""
    lines: list[str] = field(default_factory=list)
    rows: list[dict] = field(default_factory=list)
    series: list[Series] = field(default_factory=list)
    x_label: str = ""
    y_label: str = ""
    title: str = ""
    log_y: bool = False

    def text(self) -> str:
        return "\n".join(self.lines)
