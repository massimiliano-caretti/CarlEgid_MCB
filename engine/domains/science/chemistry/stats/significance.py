"""Outlier tests (Grubbs, Dixon, Cochran), t / F tests, ANOVA (ISO 5725), recovery, control charts, Bland-Altman."""

from __future__ import annotations

import math
from typing import Sequence

import numpy as np

from engine.domains.science.chemistry.stats.distributions import StatsError, _array, describe, f_cdf, f_ppf, t_cdf, t_ppf


# --------------------------------------------------------------------------- #
# Outliers and tests
# --------------------------------------------------------------------------- #

def grubbs(values: Sequence[float], alpha: float = 0.05) -> dict:
    data = _array(values, minimum=3)
    n, mean, sd = data.size, float(data.mean()), float(data.std(ddof=1))
    if sd == 0:
        raise StatsError("all values are equal")
    index = int(np.argmax(np.abs(data - mean)))
    g = abs(float(data[index]) - mean) / sd
    t = t_ppf(1 - alpha / (2 * n), n - 2)
    critical = (n - 1) / math.sqrt(n) * math.sqrt(t * t / (n - 2 + t * t))
    return {"test": "Grubbs (two-sided)", "suspect": float(data[index]), "index": index, "G": g,
            "G_critical": critical, "alpha": alpha, "outlier": g > critical,
            "notes": ["assumes normally distributed data; investigate an outlier before removing it (ISO 5725-2)"]}


# Dixon r10 critical values (Rorabacher 1991), n = 3..10
DIXON_R10 = {
    0.10: (0.941, 0.765, 0.642, 0.560, 0.507, 0.468, 0.437, 0.412),
    0.05: (0.970, 0.829, 0.710, 0.625, 0.568, 0.526, 0.493, 0.466),
    0.01: (0.994, 0.926, 0.821, 0.740, 0.680, 0.634, 0.598, 0.568),
}


def dixon(values: Sequence[float], alpha: float = 0.05) -> dict:
    data = np.sort(_array(values, minimum=3))
    n = data.size
    if n > 10:
        raise StatsError("Dixon's Q (r10) is tabulated for 3-10 values: use Grubbs")
    if alpha not in DIXON_R10:
        raise StatsError("alpha must be 0.10, 0.05 or 0.01 for Dixon's table")
    spread = float(data[-1] - data[0])
    if spread == 0:
        raise StatsError("all values are equal")
    q_low, q_high = float(data[1] - data[0]) / spread, float(data[-1] - data[-2]) / spread
    suspect, q = (float(data[0]), q_low) if q_low >= q_high else (float(data[-1]), q_high)
    critical = DIXON_R10[alpha][n - 3]
    return {"test": "Dixon Q (r10)", "suspect": suspect, "Q": q, "Q_critical": critical, "alpha": alpha,
            "outlier": q > critical, "source": "Rorabacher (1991) critical values"}


def cochran(groups: Sequence[Sequence[float]], alpha: float = 0.05) -> dict:
    arrays = [_array(g, f"group {i + 1}") for i, g in enumerate(groups)]
    if len(arrays) < 2:
        raise StatsError("Cochran's test needs at least two groups")
    sizes = {a.size for a in arrays}
    if len(sizes) != 1:
        raise StatsError("Cochran's test needs groups of equal size")
    n, k = sizes.pop(), len(arrays)
    variances = [float(a.var(ddof=1)) for a in arrays]
    total = sum(variances)
    if total == 0:
        raise StatsError("all variances are zero")
    c = max(variances) / total
    f = f_ppf(1 - alpha / k, n - 1, (k - 1) * (n - 1))
    critical = 1 / (1 + (k - 1) / f)
    return {"test": "Cochran C", "C": c, "C_critical": critical, "alpha": alpha,
            "suspect_group": int(np.argmax(variances)) + 1, "variances": variances, "outlier": c > critical}


def t_test(a: Sequence[float], b: Sequence[float] | None = None, reference: float | None = None,
           paired: bool = False, equal_var: bool | None = None, alpha: float = 0.05) -> dict:
    x = _array(a, "a")
    if b is None:
        if reference is None:
            raise StatsError("give a second sample or a reference value")
        n = x.size
        t = (float(x.mean()) - reference) / (float(x.std(ddof=1)) / math.sqrt(n))
        df = n - 1
        kind = "one sample vs reference"
    elif paired:
        y = _array(b, "b")
        if y.size != x.size:
            raise StatsError("paired samples must have the same length")
        d = x - y
        if float(d.std(ddof=1)) == 0:
            raise StatsError("all the paired differences are equal: no t test (the bias is exactly the difference)")
        t = float(d.mean()) / (float(d.std(ddof=1)) / math.sqrt(d.size))
        df = d.size - 1
        kind = "paired"
    else:
        y = _array(b, "b")
        v1, v2, n1, n2 = float(x.var(ddof=1)), float(y.var(ddof=1)), x.size, y.size
        if equal_var is None:
            equal_var = not f_test(x, y, alpha)["significant"]
        if equal_var:
            sp = math.sqrt(((n1 - 1) * v1 + (n2 - 1) * v2) / (n1 + n2 - 2))
            t = (float(x.mean()) - float(y.mean())) / (sp * math.sqrt(1 / n1 + 1 / n2))
            df = n1 + n2 - 2
            kind = "two samples, pooled variance"
        else:
            se = math.sqrt(v1 / n1 + v2 / n2)
            t = (float(x.mean()) - float(y.mean())) / se
            df = (v1 / n1 + v2 / n2) ** 2 / ((v1 / n1) ** 2 / (n1 - 1) + (v2 / n2) ** 2 / (n2 - 1))
            kind = "two samples, Welch (unequal variances)"
    p = 2 * (1 - t_cdf(abs(t), df))
    critical = t_ppf(1 - alpha / 2, df)
    return {"test": f"t test ({kind})", "t": t, "df": df, "t_critical": critical, "p_value": p, "alpha": alpha,
            "significant": abs(t) > critical}


def f_test(a: Sequence[float], b: Sequence[float], alpha: float = 0.05) -> dict:
    x, y = _array(a, "a"), _array(b, "b")
    v1, v2 = float(x.var(ddof=1)), float(y.var(ddof=1))
    if min(v1, v2) == 0:
        raise StatsError("a variance is zero")
    (big, d1), (small, d2) = sorted([(v1, x.size - 1), (v2, y.size - 1)], reverse=True)
    f = big / small
    critical = f_ppf(1 - alpha / 2, d1, d2)
    return {"test": "F test (two-sided)", "F": f, "df": [d1, d2], "F_critical": critical, "alpha": alpha,
            "p_value": min(1.0, 2 * (1 - f_cdf(f, d1, d2))), "significant": f > critical}


def anova(groups: Sequence[Sequence[float]], alpha: float = 0.05) -> dict:
    """One-way ANOVA; with groups = days / analysts / instruments it gives the ISO 5725 precision estimates."""
    arrays = [_array(g, f"group {i + 1}") for i, g in enumerate(groups)]
    k = len(arrays)
    if k < 2:
        raise StatsError("ANOVA needs at least two groups")
    sizes = np.array([a.size for a in arrays], dtype=float)
    total_n = sizes.sum()
    grand = float(np.concatenate(arrays).mean())
    ssb = float(sum(a.size * (a.mean() - grand) ** 2 for a in arrays))
    ssw = float(sum(((a - a.mean()) ** 2).sum() for a in arrays))
    dfb, dfw = k - 1, int(total_n) - k
    msb, msw = ssb / dfb, ssw / dfw
    f = msb / msw if msw else math.inf
    n0 = (total_n - (sizes ** 2).sum() / total_n) / (k - 1)
    s_between2 = max(0.0, (msb - msw) / n0)
    s_r = math.sqrt(msw)
    s_ip = math.sqrt(msw + s_between2)
    return {"test": "one-way ANOVA", "F": f, "df": [dfb, dfw], "F_critical": f_ppf(1 - alpha, dfb, dfw),
            "p_value": 1 - f_cdf(f, dfb, dfw) if math.isfinite(f) else 0.0, "alpha": alpha,
            "significant": f > f_ppf(1 - alpha, dfb, dfw), "ms_between": msb, "ms_within": msw,
            "repeatability_sd": s_r, "between_group_sd": math.sqrt(s_between2),
            "intermediate_precision_sd": s_ip, "grand_mean": grand,
            "repeatability_rsd_percent": 100 * s_r / grand if grand else None,
            "intermediate_precision_rsd_percent": 100 * s_ip / grand if grand else None,
            "notes": ["ISO 5725-2: s_r = sqrt(MS within), s_between = sqrt((MS between - MS within) / n0), "
                      "intermediate precision = sqrt(s_r² + s_between²)"]}


def recovery(found: Sequence[float], added: float, native: float = 0.0, confidence: float = 0.95) -> dict:
    data = _array(found, "found")
    rec = 100 * (data - native) / added
    summary = describe(rec, confidence)
    level = round(confidence * 100)
    ci = summary[f"ci{level}"]
    return {"recoveries_percent": rec.tolist(), "mean_recovery_percent": summary["mean"], "sd": summary["sd"],
            f"ci{level}": ci, "includes_100": ci[0] <= 100 <= ci[1]}


def control_chart(values: Sequence[float], mean: float | None = None, sd: float | None = None) -> dict:
    """Shewhart chart: warning limits ±2s, action limits ±3s and the usual run rules."""
    data = _array(values, minimum=2)
    center = float(data.mean()) if mean is None else float(mean)
    s = float(data.std(ddof=1)) if sd is None else float(sd)
    z = (data - center) / s if s else np.zeros_like(data)
    violations = []
    for i, value in enumerate(z):
        if abs(value) > 3:
            violations.append({"index": i, "rule": "beyond an action limit (3s)"})
        if i >= 2:
            last = z[i - 2:i + 1]
            for side in (1, -1):
                if sum(1 for v in last if v * side > 2) >= 2:
                    violations.append({"index": i, "rule": "2 of 3 points beyond the same warning limit (2s)"})
        if i >= 6:
            last = z[i - 6:i + 1]
            if np.all(last > 0) or np.all(last < 0):
                violations.append({"index": i, "rule": "7 points in a row on one side of the centre line"})
    return {"centre": center, "sd": s, "warning_limits": [center - 2 * s, center + 2 * s],
            "action_limits": [center - 3 * s, center + 3 * s], "violations": violations,
            "in_control": not violations,
            "notes": ["limits from these data unless mean / sd of a reference period are given"]}


def bland_altman(a: Sequence[float], b: Sequence[float]) -> dict:
    x, y = _array(a, "method A"), _array(b, "method B")
    if x.size != y.size:
        raise StatsError("the two methods need the same samples")
    d = x - y
    bias, sd = float(d.mean()), float(d.std(ddof=1))
    paired = t_test(x, y, paired=True) if sd > 0 else None
    return {"bias": bias, "sd_differences": sd, "limits_of_agreement": [bias - 1.96 * sd, bias + 1.96 * sd],
            "bias_significant": paired["significant"] if paired else bias != 0, "paired_t": paired,
            "differences": d.tolist(), "means": ((x + y) / 2).tolist()}
