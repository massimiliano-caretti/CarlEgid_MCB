"""
Statistics for biology, computed in pure Python (results match R / statsmodels; the method is always stated):

  p_adjust        multiple-testing correction like R's p.adjust: bonferroni, holm, hochberg, BH (fdr_bh), BY
  kaplan_meier    survival curves (product-limit), Greenwood standard errors with log-transformed 95% intervals
                  (R survfit's default), the median survival, and the log-rank test between groups (chi-square with
                  k - 1 degrees of freedom, like R survdiff)
  sample_size     per-group size for two means (normal approximation with the Guenther correction, close to the
                  exact t-test), one / paired mean, two proportions (Fleiss, no continuity correction)
  chi2_sf         the chi-square upper tail (regularised incomplete gamma), used by the tests above
"""

from __future__ import annotations

import math
from statistics import NormalDist

from engine.domains.science.bioinformatics import BioError

METHODS = {"bonferroni": "bonferroni", "holm": "holm", "hochberg": "hochberg", "bh": "BH", "fdr": "BH",
           "fdr_bh": "BH", "benjamini-hochberg": "BH", "by": "BY", "fdr_by": "BY"}


def p_adjust(p_values: list[float], method: str = "BH") -> dict:
    key = METHODS.get(str(method or "BH").strip().lower())
    if key is None:
        raise BioError(f"method {method!r}: one of bonferroni, holm, hochberg, BH, BY")
    p = [float(x) for x in p_values]
    if any(not 0 <= x <= 1 for x in p):
        raise BioError("p-values must be between 0 and 1")
    n = len(p)
    if n == 0:
        raise BioError("no p-values")
    order = sorted(range(n), key=lambda i: p[i])
    adjusted = [0.0] * n
    if key == "bonferroni":
        adjusted = [min(1.0, x * n) for x in p]
    elif key == "holm":
        running = 0.0
        for rank, i in enumerate(order):
            running = max(running, min(1.0, (n - rank) * p[i]))
            adjusted[i] = running
    else:
        q = sum(1.0 / k for k in range(1, n + 1)) if key == "BY" else 1.0
        running = 1.0
        for rank in range(n - 1, -1, -1):
            i = order[rank]
            factor = (n - rank) if key == "hochberg" else n * q / (rank + 1)
            running = min(running, factor * p[i])
            adjusted[i] = min(1.0, running)
    return {"method": key, "n_tests": n, "adjusted": [round(a, 12) for a in adjusted],
            "significant_at_0.05": sum(1 for a in adjusted if a < 0.05),
            "note": "as R p.adjust (BH = Benjamini-Hochberg FDR, BY = Benjamini-Yekutieli)"}


# --- chi-square tail -----------------------------------------------------------------------------------------------

def _gamma_q(a: float, x: float) -> float:
    """Regularised upper incomplete gamma Q(a, x) (series below a + 1, continued fraction above)."""
    if x <= 0:
        return 1.0
    gln = math.lgamma(a)
    if x < a + 1:
        term = total = 1.0 / a
        ap = a
        for _ in range(10000):
            ap += 1
            term *= x / ap
            total += term
            if abs(term) < abs(total) * 1e-15:
                break
        return max(0.0, 1.0 - total * math.exp(-x + a * math.log(x) - gln))
    b = x + 1 - a
    c, d = 1e300, 1.0 / b
    h = d
    for i in range(1, 10000):
        an = -i * (i - a)
        b += 2
        d = an * d + b
        d = 1e-300 if abs(d) < 1e-300 else d
        c = b + an / c
        c = 1e-300 if abs(c) < 1e-300 else c
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1) < 1e-15:
            break
    return math.exp(-x + a * math.log(x) - gln) * h


def chi2_sf(statistic: float, df: int) -> float:
    return _gamma_q(df / 2.0, statistic / 2.0)


# --- survival ---------------------------------------------------------------------------------------------------------

def _km(times: list[float], events: list[int]) -> list[dict]:
    pairs = sorted(zip(times, events))
    at_risk = len(pairs)
    survival, greenwood = 1.0, 0.0
    rows, i = [], 0
    z = NormalDist().inv_cdf(0.975)
    while i < len(pairs):
        t = pairs[i][0]
        deaths = censored = 0
        while i < len(pairs) and pairs[i][0] == t:
            deaths += 1 if pairs[i][1] else 0
            censored += 0 if pairs[i][1] else 1
            i += 1
        if deaths:
            survival *= 1 - deaths / at_risk
            greenwood += deaths / (at_risk * (at_risk - deaths)) if at_risk > deaths else float("inf")
            se_log = math.sqrt(greenwood)
            low = survival * math.exp(-z * se_log) if survival > 0 and math.isfinite(se_log) else 0.0
            high = min(1.0, survival * math.exp(z * se_log)) if survival > 0 and math.isfinite(se_log) else None
            rows.append({"time": t, "at_risk": at_risk, "events": deaths, "censored": censored,
                         "survival": round(survival, 6), "std_err": round(survival * se_log, 6)
                         if math.isfinite(se_log) else None, "ci95": [round(low, 6), round(high, 6) if high else None]})
        at_risk -= deaths + censored
    return rows


def _median(rows: list[dict]):
    for row in rows:
        if row["survival"] <= 0.5:
            return row["time"]
    return None


def _solve(matrix: list[list[float]], vector: list[float]) -> list[float]:
    """Gaussian elimination with partial pivoting (small systems)."""
    n = len(vector)
    a = [row[:] + [vector[i]] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(a[r][col]))
        if abs(a[pivot][col]) < 1e-12:
            raise BioError("the log-rank variance matrix is singular (a group without events or at-risk subjects)")
        a[col], a[pivot] = a[pivot], a[col]
        for r in range(n):
            if r != col:
                factor = a[r][col] / a[col][col]
                a[r] = [x - factor * y for x, y in zip(a[r], a[col])]
    return [a[i][n] / a[i][i] for i in range(n)]


def log_rank(times: list[float], events: list[int], groups: list[str]) -> dict:
    names = sorted(set(groups))
    k = len(names)
    if k < 2:
        raise BioError("the log-rank test needs at least two groups")
    index = {g: i for i, g in enumerate(names)}
    observed, expected = [0.0] * k, [0.0] * k
    variance = [[0.0] * k for _ in range(k)]
    for t in sorted({t for t, e in zip(times, events) if e}):
        at_risk = [0] * k
        deaths = [0] * k
        for time, event, group in zip(times, events, groups):
            if time >= t:
                at_risk[index[group]] += 1
            if time == t and event:
                deaths[index[group]] += 1
        n, d = sum(at_risk), sum(deaths)
        if n < 1:
            continue
        for i in range(k):
            observed[i] += deaths[i]
            expected[i] += d * at_risk[i] / n
            if n > 1:
                for j in range(k):
                    share = at_risk[i] / n
                    variance[i][j] += d * (n - d) / (n - 1) * ((share if i == j else 0.0) - share * at_risk[j] / n)
    diff = [o - e for o, e in zip(observed, expected)]
    reduced = [row[:k - 1] for row in variance[:k - 1]]
    statistic = sum(x * y for x, y in zip(diff[:k - 1], _solve(reduced, diff[:k - 1])))
    return {"groups": {g: {"observed": observed[i], "expected": round(expected[i], 4)} for g, i in index.items()},
            "chi_square": round(statistic, 4), "df": k - 1, "p_value": chi2_sf(statistic, k - 1),
            "method": "log-rank (Mantel-Cox), as R survdiff rho = 0"}


def kaplan_meier(times: list[float], events: list[int], groups: list[str] | None = None) -> dict:
    if len(times) != len(events) or (groups is not None and len(groups) != len(times)):
        raise BioError("times, events (and groups) must have the same length")
    if not times:
        raise BioError("no subjects")
    times = [float(t) for t in times]
    events = [1 if int(e) else 0 for e in events]
    labels = [str(g) for g in groups] if groups else ["all"] * len(times)
    curves = {}
    for name in sorted(set(labels)):
        t = [x for x, g in zip(times, labels) if g == name]
        e = [x for x, g in zip(events, labels) if g == name]
        rows = _km(t, e)
        curves[name] = {"subjects": len(t), "events": sum(e), "median_survival": _median(rows), "table": rows}
    result = {"curves": curves, "method": "Kaplan-Meier product-limit; Greenwood SE; 95% CI on the log scale "
                                          "(R survfit default); median = first time with S <= 0.5"}
    if len(curves) > 1:
        result["log_rank"] = log_rank(times, events, labels)
    return result


# --- sample size -----------------------------------------------------------------------------------------------------

def sample_size(design: str = "two_means", alpha: float = 0.05, power: float = 0.8, effect_size: float | None = None,
                delta: float | None = None, sd: float | None = None, p1: float | None = None, p2: float | None = None,
                two_sided: bool = True, ratio: float = 1.0) -> dict:
    normal = NormalDist()
    if not (0 < alpha < 1 and 0 < power < 1):
        raise BioError("alpha and power are between 0 and 1")
    za = normal.inv_cdf(1 - alpha / (2 if two_sided else 1))
    zb = normal.inv_cdf(power)
    if design in ("two_means", "one_mean", "paired"):
        d = effect_size if effect_size is not None else (float(delta) / float(sd) if delta is not None and sd else None)
        if not d:
            raise BioError("give effect_size (Cohen's d) or delta and sd")
        d = abs(float(d))
        if design == "two_means":
            n1 = (1 + 1 / ratio) * ((za + zb) / d) ** 2 + za ** 2 / 4
            n1, n2 = math.ceil(n1), math.ceil(n1 * ratio)
            return {"design": design, "n_group_1": n1, "n_group_2": n2, "total": n1 + n2, "effect_size_d": d,
                    "method": "normal approximation with the Guenther correction (+ z_alpha^2 / 4), close to the "
                              "exact two-sample t-test"}
        n = math.ceil(((za + zb) / d) ** 2 + za ** 2 / 2)
        return {"design": design, "n": n, "effect_size_d": d,
                "method": "normal approximation with the Guenther correction (+ z_alpha^2 / 2)"}
    if design == "two_proportions":
        if p1 is None or p2 is None or not (0 < p1 < 1 and 0 < p2 < 1) or p1 == p2:
            raise BioError("give two different proportions p1, p2 between 0 and 1")
        q1, q2 = 1 - p1, 1 - p2
        pbar = (p1 + ratio * p2) / (1 + ratio)
        n1 = ((za * math.sqrt(pbar * (1 - pbar) * (1 + 1 / ratio)) + zb * math.sqrt(p1 * q1 + p2 * q2 / ratio)) ** 2
              / (p1 - p2) ** 2)
        n1 = math.ceil(n1)
        return {"design": design, "n_group_1": n1, "n_group_2": math.ceil(n1 * ratio),
                "total": n1 + math.ceil(n1 * ratio),
                "method": "Fleiss formula without continuity correction"}
    raise BioError("design: two_means, one_mean, paired or two_proportions")
