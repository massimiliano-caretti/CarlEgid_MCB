"""
Laboratory assays: standard curves and densitometry.

  standard_curve   standards (concentration, signal) fitted with a line (Bradford / BCA / Lowry in their linear
                   range) or the four-parameter logistic (ELISA, dose-response: y = d + (a - d) / (1 + (x / c)^b),
                   c = EC50 / IC50); unknown signals read back on the curve (x = c ((a - d) / (y - d) - 1)^(1/b)),
                   multiplied by their dilution factor, flagged when outside the standards (extrapolated: not valid)
  densitometry     Western blot bands: target / loading control in every lane, then relative to the control lane
"""

from __future__ import annotations

import math

import numpy as np

from engine.domains.science.biology.numeric import BiologyError, Report, Series, as_array, fit_curve, linear_fit


def _four_pl(x, p):
    a, b, c, d = p
    return d + (a - d) / (1.0 + np.power(np.abs(x / c), b))


def standard_curve(concentrations, signals, unknowns=None, model: str = "linear", dilution: float = 1.0,
                   blank: float = 0.0, unit: str = "") -> Report:
    x, y = as_array(concentrations, "concentrations"), as_array(signals, "signals") - float(blank or 0)
    if x.size != y.size:
        raise BiologyError("concentrations and signals must have the same number of values")
    report = Report(x_label=f"concentration {unit}".strip(), y_label="signal", title="Standard curve")
    unknown_signals = [float(v) - float(blank or 0) for v in (unknowns or [])]
    if model == "4pl":
        positive = x > 0
        if positive.sum() < 5:
            raise BiologyError("a 4PL curve needs at least 5 standards with concentration > 0")
        xs, ys = x[positive], y[positive]
        start = [float(ys[np.argmin(xs)]), 1.0, float(np.median(xs)), float(ys[np.argmax(xs)])]
        fit = fit_curve(_four_pl, xs, ys, start, ["a (zero-dose asymptote)", "b (slope)", "c (EC50)",
                                                  "d (infinite-dose asymptote)"])
        a, b, c, d = fit.values
        report.lines.append("Four-parameter logistic y = d + (a - d) / (1 + (x/c)^b):")
        report.lines += [f"  {line}" for line in fit.lines()] + [f"  {fit.quality()}"]

        def inverse(signal):
            ratio = (a - d) / (signal - d) - 1.0 if signal != d else -1
            return c * ratio ** (1.0 / b) if ratio > 0 else float("nan")
        grid = np.geomspace(float(xs.min()) / 2, float(xs.max()) * 2, 150)
        report.series = [Series("standards", xs.tolist(), ys.tolist(), points=True),
                         Series("4PL fit", grid.tolist(), _four_pl(grid, fit.values).tolist())]
    else:
        fit = linear_fit(x, y)
        intercept, slope = fit.values
        if slope == 0:
            raise BiologyError("the standard curve is flat")
        report.lines.append(f"Linear standard curve signal = {intercept:.4g} + {slope:.4g} x concentration "
                            f"(R² = {fit.r2:.4f}, SE slope {fit.errors[1]:.2g})")
        if fit.r2 < 0.98:
            report.lines.append("WARNING: R² < 0.98: check the standards or use the linear range only (or 4PL).")

        def inverse(signal):
            return (signal - intercept) / slope
        grid = np.linspace(float(x.min()), float(x.max()), 50)
        report.series = [Series("standards", x.tolist(), y.tolist(), points=True),
                         Series("linear fit", grid.tolist(), (intercept + slope * grid).tolist())]
    low, high = float(x[x > 0].min() if model == "4pl" else x.min()), float(x.max())
    for number, signal in enumerate(unknown_signals, 1):
        value = inverse(signal)
        if not math.isfinite(value):
            note, shown = "outside the curve's asymptotes: not measurable", "n/a"
        else:
            note = "" if low <= value <= high else "OUTSIDE the standards: extrapolated, not valid (dilute / repeat)"
            shown = f"{value:.4g} -> x dilution {dilution:g} = {value * float(dilution):.4g} {unit}".strip()
        report.lines.append(f"unknown {number}: signal {signal + float(blank or 0):g} -> {shown}"
                            + (f" ({note})" if note else ""))
        report.rows.append({"unknown": number, "signal": signal + float(blank or 0),
                            "on_curve": value, "with_dilution": value * float(dilution) if math.isfinite(value) else "",
                            "note": note})
    if blank:
        report.lines.append(f"blank {blank:g} subtracted from every signal.")
    return report


def densitometry(lanes: list[dict], control: str = "") -> Report:
    """lanes: [{"lane": "ctrl", "target": 1200, "loading": 3000}, ...]; control = the reference lane's name."""
    if not lanes:
        raise BiologyError("give the lanes with target and loading-control intensities")
    ratios = {}
    for item in lanes:
        name = str(item.get("lane") or len(ratios) + 1)
        target, loading = float(item.get("target") or 0), float(item.get("loading") or 0)
        if loading <= 0:
            raise BiologyError(f"lane {name}: the loading control must be positive")
        ratios[name] = target / loading
    reference = control or next(iter(ratios))
    if reference not in ratios:
        raise BiologyError(f"no lane named {reference!r}")
    base = ratios[reference]
    report = Report()
    report.lines.append(f"Western blot densitometry: target / loading control, relative to lane {reference!r}:")
    for name, ratio in ratios.items():
        relative = ratio / base if base else float("nan")
        report.lines.append(f"  {name}: normalised {ratio:.4g}, fold change {relative:.3g}")
        report.rows.append({"lane": name, "normalised": ratio, "fold_change": relative})
    report.lines.append("Valid only in the linear range of the detection (no saturated bands); give biological "
                        "replicates for statistics.")
    return report
