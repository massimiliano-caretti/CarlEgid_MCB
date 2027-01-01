"""
Microbial growth: growth curves, generation time and plate counts.

  growth_curve   OD (or counts) over time: the maximum specific growth rate mu_max = the steepest slope of ln(OD -
                 blank) over a sliding window of points (linear regression), the doubling time ln 2 / mu_max, the lag
                 time (where the tangent at mu_max meets ln OD0) and the modified Gompertz fit of Zwietering et al.
                 (1990) on ln(N/N0): y = A exp(-exp(mu e (lambda - t) / A + 1))
  generation     g = t / log2(N / N0) and the number of generations
  cfu            plate counts -> CFU per mL (or per g): the plates in the countable range (default 30-300, ISO 7218 /
                 FDA BAM practice) give sum(colonies) / sum(volume x dilution), the weighted mean over dilutions;
                 plates outside the range are reported (TNTC, or "estimated" below the range)
"""

from __future__ import annotations

import math

import numpy as np

from engine.domains.science.biology.numeric import BiologyError, Report, Series, as_array, fit_curve, linear_fit


def _gompertz(t, p):
    a, mu, lag = p
    return a * np.exp(-np.exp(mu * math.e / a * (lag - t) + 1.0))


def growth_curve(times, values, blank: float = 0.0, window: int = 0, time_unit: str = "h") -> Report:
    t, od = as_array(times, "times"), as_array(values, "values")
    if t.size != od.size:
        raise BiologyError("times and values must have the same number of points")
    if t.size < 5:
        raise BiologyError("a growth curve needs at least 5 time points")
    order = np.argsort(t)
    t, od = t[order], od[order] - float(blank or 0)
    if (od <= 0).any():
        keep = od > 0
        t, od = t[keep], od[keep]
        dropped = int((~keep).sum())
    else:
        dropped = 0
    if t.size < 5:
        raise BiologyError("fewer than 5 positive values after the blank subtraction")
    y = np.log(od)
    width = int(window) if window and window >= 3 else max(3, min(6, t.size // 4 + 1))
    best = None
    for start in range(0, t.size - width + 1):
        line = linear_fit(t[start:start + width], y[start:start + width])
        if best is None or line.values[1] > best[1].values[1]:
            best = (start, line)
    start, line = best
    mu = line.values[1]
    report = Report(x_label=f"time ({time_unit})", y_label="ln(OD)", title="Growth curve")
    if mu <= 0:
        report.lines.append("No growth: the steepest slope of ln(OD) is not positive.")
        return report
    doubling = math.log(2) / mu
    t_star, y_star = float(t[start:start + width].mean()), float(line.values[0] + mu * t[start:start + width].mean())
    lag = max(0.0, t_star - (y_star - y[0]) / mu)
    report.lines += [
        f"Exponential phase: points {start + 1}-{start + width} (t = {t[start]:g}-{t[start + width - 1]:g} {time_unit}),"
        f" sliding-window regression of ln(OD{' - blank' if blank else ''}) on time ({width} points).",
        f"mu_max = {mu:.4g} per {time_unit} (SE {line.errors[1]:.2g}, R² = {line.r2:.4f})",
        f"doubling (generation) time = ln2 / mu_max = {doubling:.4g} {time_unit} ({doubling * 60:.4g} min)"
        if time_unit == "h" else f"doubling (generation) time = ln2 / mu_max = {doubling:.4g} {time_unit}",
        f"lag time (tangent method) = {lag:.4g} {time_unit}",
        f"maximum OD reached = {od.max() + float(blank or 0):.4g}"]
    if dropped:
        report.lines.append(f"{dropped} point(s) at or below the blank were left out.")
    rel = y - y[0]
    try:
        fit = fit_curve(_gompertz, t, rel, [max(float(rel.max()), 0.1), mu, lag], ["A", "mu_m", "lambda"])
        report.lines.append("Modified Gompertz fit (Zwietering 1990) on ln(N/N0): " + "; ".join(fit.lines())
                            + f" | {fit.quality()}")
        grid = np.linspace(float(t.min()), float(t.max()), 150)
        report.series.append(Series("Gompertz fit", grid.tolist(), (y[0] + _gompertz(grid, fit.values)).tolist()))
    except BiologyError as exc:
        report.lines.append(f"Gompertz fit not computed ({exc}).")
    report.series.insert(0, Series("ln(OD) data", t.tolist(), y.tolist(), points=True))
    report.series.append(Series("exponential-phase tangent", [lag, float(t[min(start + width, t.size - 1)])],
                                [float(y[0]), float(y[0] + mu * (t[min(start + width, t.size - 1)] - lag))]))
    report.rows = [{"time": a, "od": b + float(blank or 0), "ln_od": c} for a, b, c in zip(t, od, y)]
    return report


def generation(n0: float, n: float, elapsed: float, time_unit: str = "h") -> Report:
    if n0 <= 0 or n <= 0 or elapsed <= 0:
        raise BiologyError("N0, N and the elapsed time must be positive")
    if n <= n0:
        raise BiologyError("N must be larger than N0 for a generation time")
    generations = math.log2(n / n0)
    g = elapsed / generations
    return Report(lines=[f"generations n = log2(N/N0) = {generations:.4g}",
                         f"generation time g = t / n = {g:.4g} {time_unit}",
                         f"growth rate constant k = n / t = {generations / elapsed:.4g} generations per {time_unit}; "
                         f"specific growth rate mu = ln(N/N0) / t = {math.log(n / n0) / elapsed:.4g} per {time_unit}"])


def cfu(plates: list[dict], low: int = 30, high: int = 300, unit: str = "mL") -> Report:
    """plates: [{"colonies": 123, "dilution": 1e-5 or "10^-5", "volume_ml": 0.1}, ...]."""
    if not plates:
        raise BiologyError("give the plates: colonies, dilution and plated volume")
    kept, outside, rows = [], [], []
    for number, plate in enumerate(plates, 1):
        try:
            colonies = plate.get("colonies")
            tntc = isinstance(colonies, str) and colonies.strip().upper() in ("TNTC", "TMTC", ">300")
            count = None if tntc else float(colonies)
            dilution = _dilution(plate.get("dilution"))
            volume = float(plate.get("volume_ml") or plate.get("volume") or 0)
        except (TypeError, ValueError) as exc:
            raise BiologyError(f"plate {number}: colonies, dilution and volume_ml must be numbers ({exc})") from exc
        if volume <= 0 or dilution <= 0:
            raise BiologyError(f"plate {number}: the volume and the dilution must be positive")
        row = {"plate": number, "colonies": "TNTC" if tntc else count, "dilution": dilution, "volume_ml": volume}
        if not tntc and low <= count <= high:
            kept.append((count, volume * dilution))
            row["used"] = "yes"
        else:
            outside.append((count, volume * dilution, tntc))
            row["used"] = "no (TNTC)" if tntc or count > high else "no (below range)"
        rows.append(row)
    report = Report(rows=rows)
    if kept:
        value = sum(c for c, _ in kept) / sum(w for _, w in kept)
        report.lines.append(f"{len(kept)} plate(s) in the countable range {low}-{high}: CFU per {unit} = "
                            f"sum(colonies) / sum(volume x dilution) = {value:.3g} ({value:.4e})")
        if len(kept) > 1:
            single = [c / w for c, w in kept]
            spread = max(single) / min(single) if min(single) > 0 else float("inf")
            report.lines.append(f"per-plate values: {', '.join(f'{x:.3g}' for x in single)} (max/min = {spread:.2g}"
                                + ("; more than 2x apart: check pipetting and dilutions)" if spread > 2 else ")"))
    else:
        counted = [(c, w) for c, w, t in outside if not t and c is not None]
        if counted:
            count, weight = max(counted, key=lambda item: item[0])
            report.lines.append(f"No plate in the countable range {low}-{high}: ESTIMATED CFU per {unit} = "
                                f"{count / weight:.3g} from the plate with {count:g} colonies (report it as an "
                                "estimate)")
        else:
            report.lines.append(f"Every plate is TNTC (too numerous to count): plate higher dilutions; CFU per {unit} "
                                f"is above {high / min(w for _, w, _ in outside):.3g}.")
    return report


def _dilution(value) -> float:
    """1e-5, 0.00001, "10^-5", "10-5", "1:100000" -> 1e-5."""
    if isinstance(value, (int, float)):
        number = float(value)
        return 1.0 / number if number > 1 else number
    text = str(value or "").strip().replace(" ", "")
    if text.startswith("1:"):
        return 1.0 / float(text[2:])
    if text.startswith("10^") or text.startswith("10-"):
        exponent = float(text[3:] if text.startswith("10^") else text[2:])
        return 10.0 ** (-abs(exponent))
    number = float(text)
    return 1.0 / number if number > 1 else number
