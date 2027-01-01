"""
Enzyme kinetics: Michaelis-Menten (and Hill) fitted by non-linear least squares, the Lineweaver-Burk double
reciprocal given for comparison (it distorts the errors: the non-linear fit is the reference), kcat and kcat / Km when
the enzyme concentration is known, and the inhibition models compared by AICc on data at several inhibitor
concentrations:

  competitive      v = Vmax S / (Km (1 + I/Ki) + S)
  uncompetitive    v = Vmax S / (Km + S (1 + I/Ki))
  noncompetitive   v = Vmax S / ((Km + S) (1 + I/Ki))                 (pure: Ki = Ki')
  mixed            v = Vmax S / (Km (1 + I/Ki) + S (1 + I/Ki'))
"""

from __future__ import annotations

import math

import numpy as np

from engine.domains.science.biology.numeric import BiologyError, Report, Series, as_array, fit_curve, linear_fit

INHIBITION_MODELS = ("competitive", "uncompetitive", "noncompetitive", "mixed")


def _mm(x, p):
    return p[0] * x / (p[1] + x)


def _hill(x, p):
    return p[0] * np.power(x, p[2]) / (np.power(p[1], p[2]) + np.power(x, p[2]))


def _guess(s: np.ndarray, v: np.ndarray) -> tuple[float, float]:
    """Vmax and Km to start from: the double reciprocal when it is sensible, else the data's range."""
    positive = (s > 0) & (v > 0)
    if positive.sum() >= 3:
        try:
            line = linear_fit(1.0 / s[positive], 1.0 / v[positive])
            intercept, slope = line.values
            if intercept > 0 and slope > 0:
                return 1.0 / intercept, slope / intercept
        except BiologyError:
            pass
    return float(v.max()) * 1.2, float(np.median(s[s > 0])) if (s > 0).any() else 1.0


def _curve(model, params, s: np.ndarray, extra=None) -> tuple[list[float], list[float]]:
    grid = np.linspace(0, float(s.max()) * 1.1, 120)
    values = model(grid if extra is None else (grid, np.full_like(grid, extra)), params)
    return grid.tolist(), np.asarray(values).tolist()


def michaelis_menten(substrate, rate, enzyme_conc: float | None = None, hill: bool = False,
                     units: tuple[str, str] = ("", "")) -> Report:
    s, v = as_array(substrate, "substrate"), as_array(rate, "rate")
    if s.size != v.size:
        raise BiologyError("substrate and rate must have the same number of values")
    if (s < 0).any():
        raise BiologyError("substrate concentrations cannot be negative")
    s_unit, v_unit = units
    vmax0, km0 = _guess(s, v)
    report = Report(x_label=f"[S] {s_unit}".strip(), y_label=f"v {v_unit}".strip(), title="Michaelis-Menten fit")
    fit = fit_curve(_mm, s, v, [vmax0, km0], ["Vmax", "Km"])
    report.lines += ["Michaelis-Menten v = Vmax·[S] / (Km + [S]), non-linear least squares (Levenberg-Marquardt):"]
    report.lines += [f"  {line}" for line in fit.lines()] + [f"  {fit.quality()}"] + [f"  note: {n}" for n in fit.notes]
    vmax, km = fit.values
    if km <= 0 or vmax <= 0:
        report.lines.append("  WARNING: a non-positive Vmax or Km: the data do not follow Michaelis-Menten kinetics "
                            "(substrate inhibition, too narrow a [S] range, or errors in the data).")
    if s.max() < 2 * km:
        report.lines.append(f"  WARNING: the highest [S] ({s.max():g}) is below 2·Km: Vmax is extrapolated and "
                            "uncertain; measure at higher substrate concentrations (ideally up to 5-10·Km).")
    if enzyme_conc:
        kcat = vmax / float(enzyme_conc)
        report.lines.append(f"  kcat = Vmax / [E] = {kcat:.4g} (rate units / enzyme units); kcat/Km = {kcat / km:.4g}")
    report.series.append(Series("data", s.tolist(), v.tolist(), points=True))
    report.series.append(Series("Michaelis-Menten fit", *_curve(_mm, fit.values, s)))
    best = fit
    if hill:
        try:
            hill_fit = fit_curve(_hill, s, v, [vmax, max(km, 1e-9), 1.0], ["Vmax", "K_half", "n_Hill"])
            report.lines += ["Hill v = Vmax·[S]^n / (K^n + [S]^n):"] + [f"  {line}" for line in hill_fit.lines()]
            report.lines.append(f"  {hill_fit.quality()}")
            if math.isfinite(hill_fit.aicc) and math.isfinite(fit.aicc):
                better = "Hill" if hill_fit.aicc < fit.aicc else "Michaelis-Menten"
                report.lines.append(f"  AICc: Michaelis-Menten {fit.aicc:.4g}, Hill {hill_fit.aicc:.4g} -> {better} "
                                    f"fits better (ΔAICc = {abs(hill_fit.aicc - fit.aicc):.3g}; below 2 = no real "
                                    "difference)")
            report.series.append(Series("Hill fit", *_curve(_hill, hill_fit.values, s)))
            best = hill_fit
        except BiologyError as exc:
            report.lines.append(f"Hill: not fitted ({exc})")
    positive = (s > 0) & (v > 0)
    if positive.sum() >= 3:
        line = linear_fit(1.0 / s[positive], 1.0 / v[positive])
        intercept, slope = line.values
        if intercept > 0:
            report.lines.append(f"Lineweaver-Burk (1/v vs 1/[S], for comparison only: it weights the low-[S] points "
                                f"too much): Vmax = {1 / intercept:.4g}, Km = {slope / intercept:.4g}, R² = "
                                f"{line.r2:.4f}")
        else:
            report.lines.append("Lineweaver-Burk: the intercept is not positive, no Vmax from the double reciprocal")
    model = _hill if best is not fit else _mm
    for value_s, value_v in zip(s, v):
        report.rows.append({"substrate": value_s, "rate": value_v,
                            "fitted": float(model(np.array([value_s]), best.values)[0])})
    return report


def _inhibition(kind: str):
    def model(x, p):
        s, i = x
        vmax, km, ki = p[0], p[1], p[2]
        if kind == "competitive":
            return vmax * s / (km * (1 + i / ki) + s)
        if kind == "uncompetitive":
            return vmax * s / (km + s * (1 + i / ki))
        if kind == "noncompetitive":
            return vmax * s / ((km + s) * (1 + i / ki))
        return vmax * s / (km * (1 + i / ki) + s * (1 + i / p[3]))
    return model


def inhibition(substrate, inhibitor, rate, models: list[str] | None = None) -> Report:
    s, i, v = as_array(substrate, "substrate"), as_array(inhibitor, "inhibitor"), as_array(rate, "rate")
    if not s.size == i.size == v.size:
        raise BiologyError("substrate, inhibitor and rate must have the same number of values")
    if len(set(i.tolist())) < 2:
        raise BiologyError("inhibition models need data at two or more inhibitor concentrations (including 0)")
    chosen = [m for m in (models or INHIBITION_MODELS) if m in INHIBITION_MODELS] or list(INHIBITION_MODELS)
    zero = i == 0
    vmax0, km0 = _guess(s[zero], v[zero]) if zero.sum() >= 3 else _guess(s, v)
    ki0 = float(np.median(i[i > 0]))
    report = Report(x_label="[S]", y_label="v", title="Enzyme inhibition")
    fits = {}
    for kind in chosen:
        start = [vmax0, km0, ki0] + ([ki0] if kind == "mixed" else [])
        names = ["Vmax", "Km", "Ki"] + (["Ki'"] if kind == "mixed" else [])
        try:
            fits[kind] = fit_curve(_inhibition(kind), (s, i), v, start, names)
        except BiologyError as exc:
            report.lines.append(f"{kind}: not fitted ({exc})")
    if not fits:
        raise BiologyError("no inhibition model could be fitted to these data")
    ranked = sorted(fits.items(), key=lambda item: item[1].aicc if math.isfinite(item[1].aicc) else item[1].rss)
    best_name, best = ranked[0]
    for kind, fit in ranked:
        delta = fit.aicc - best.aicc if math.isfinite(fit.aicc) and math.isfinite(best.aicc) else float("nan")
        report.lines.append(f"{kind}: " + "; ".join(fit.lines()) + f" | {fit.quality()}"
                            + (f" | ΔAICc = {delta:.3g}" if math.isfinite(delta) else ""))
    report.lines.append(f"Best model by AICc: {best_name} (models within ΔAICc < 2 are equally supported: say so; "
                        "the mechanism is a hypothesis to confirm with other experiments).")
    for level in sorted(set(i.tolist())):
        mask = i == level
        report.series.append(Series(f"data [I] = {level:g}", s[mask].tolist(), v[mask].tolist(), points=True))
        report.series.append(Series(f"{best_name} fit [I] = {level:g}",
                                    *_curve(_inhibition(best_name), best.values, s, extra=level)))
    model = _inhibition(best_name)
    for a, b, c in zip(s, i, v):
        report.rows.append({"substrate": a, "inhibitor": b, "rate": c,
                            "fitted": float(model((np.array([a]), np.array([b])), best.values)[0])})
    return report
