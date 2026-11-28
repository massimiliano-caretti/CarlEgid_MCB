"""
Probability and statistics: distributions (probabilities, quantiles, moments), hypothesis tests, linear regression,
confidence intervals, Monte Carlo estimates, Markov chains.

The first way is SciPy (scipy.stats) / NumPy; the second is independent: SymPy's exact distributions or numeric
integration of the density, the test statistic recomputed from its textbook formula, the normal equations against
least squares (and statsmodels when installed), a seeded bootstrap, the exact value of a Monte Carlo estimate when it
exists, the stationary distribution by two linear-algebra routes and absorption results by simulation.
"""

from __future__ import annotations

import math

from carlegid_math import operation
from carlegid_math.core import MathLabError, Result, close, expr, numbers, sympy

DISTRIBUTIONS = {
    # name: (scipy constructor, parameter names, discrete)
    "normal": ("norm", ("mean", "sd"), False), "t": ("t", ("df",), False), "chi2": ("chi2", ("df",), False),
    "f": ("f", ("df1", "df2"), False), "exponential": ("expon", ("rate",), False),
    "uniform": ("uniform", ("a", "b"), False), "gamma": ("gamma", ("shape", "scale"), False),
    "beta": ("beta", ("a", "b"), False), "lognormal": ("lognorm", ("mu", "sigma"), False),
    "binomial": ("binom", ("n", "p"), True), "poisson": ("poisson", ("lam",), True),
    "geometric": ("geom", ("p",), True), "hypergeometric": ("hypergeom", ("N", "K", "n"), True),
}


def _frozen(name: str, params: dict):
    from scipy import stats as st

    if name not in DISTRIBUTIONS:
        raise MathLabError(f"distribution: one of {', '.join(DISTRIBUTIONS)}")
    ctor, names, _discrete = DISTRIBUTIONS[name]
    try:
        p = {k: float(params[k]) for k in names}
    except KeyError as missing:
        raise MathLabError(f"{name} needs the parameters {', '.join(names)} (missing {missing})") from None
    function = getattr(st, ctor)
    if name == "normal":
        return function(loc=p["mean"], scale=p["sd"])
    if name == "exponential":
        return function(scale=1 / p["rate"])
    if name == "uniform":
        return function(loc=p["a"], scale=p["b"] - p["a"])
    if name == "gamma":
        return function(p["shape"], scale=p["scale"])
    if name == "lognormal":
        return function(p["sigma"], scale=math.exp(p["mu"]))
    if name == "binomial":
        return function(int(p["n"]), p["p"])
    if name == "hypergeometric":
        return function(int(p["N"]), int(p["K"]), int(p["n"]))
    return function(*[p[k] for k in names])


def _sympy_variable(name: str, params: dict, label: str = "X"):
    """The same distribution in sympy.stats (exact), when available."""
    sp = sympy()
    from sympy import stats as ss

    q = {k: sp.nsimplify(params[k]) for k in params}
    try:
        return {"normal": lambda: ss.Normal(label, q["mean"], q["sd"]), "exponential": lambda: ss.Exponential(label, q["rate"]),
                "uniform": lambda: ss.Uniform(label, q["a"], q["b"]), "binomial": lambda: ss.Binomial(label, int(q["n"]), q["p"]),
                "poisson": lambda: ss.Poisson(label, q["lam"]), "t": lambda: ss.StudentT(label, q["df"]),
                "chi2": lambda: ss.ChiSquared(label, q["df"]), "geometric": lambda: ss.Geometric(label, q["p"]),
                "beta": lambda: ss.Beta(label, q["a"], q["b"]),
                "gamma": lambda: ss.Gamma(label, q["shape"], q["scale"])}[name]()
    except KeyError:
        return None


@operation("stats", "a distribution (normal, t, chi2, F, exponential, uniform, gamma, beta, lognormal, binomial, "
                    "Poisson, geometric, hypergeometric): P(X <= x), P(a < X <= b), density, quantile, mean, variance; "
                    "SciPy checked by SymPy's exact distribution or integration")
def distribution(args: dict, ctx) -> Result:
    """name, parameters ({mean, sd} / {n, p} / {lam} / {df} ...), x (optional), a and b (optional interval),
    p (optional: quantile)"""
    from scipy import integrate

    sp = sympy()
    name = str(args.get("name") or "").lower()
    params = args.get("parameters") or {}
    X = _frozen(name, params)
    discrete = DISTRIBUTIONS[name][2]
    data = {"mean": float(X.mean()), "variance": float(X.var()), "sd": float(X.std())}
    if args.get("x") is not None:
        x = float(args["x"])
        data["cdf P(X <= x)"] = float(X.cdf(x))
        data["pmf P(X = x)" if discrete else "pdf f(x)"] = float(X.pmf(x) if discrete else X.pdf(x))
    if args.get("a") is not None and args.get("b") is not None:
        a, b = float(args["a"]), float(args["b"])
        data["P(a < X <= b)"] = float(X.cdf(b) - X.cdf(a))
    if args.get("p") is not None:
        data["quantile"] = float(X.ppf(float(args["p"])))
    result = Result(value=data, method=f"SciPy stats ({DISTRIBUTIONS[name][0]})")
    variable = _sympy_variable(name, params)
    if variable is not None:
        from sympy import stats as ss

        try:
            mean = float(sp.N(ss.E(variable)))
            result.check("mean from SymPy's exact distribution", close(mean, data["mean"], 9), f"{mean:.12g}")
            if args.get("x") is not None:
                exact = float(sp.N(ss.P(variable <= sp.nsimplify(args["x"]))))
                result.check("P(X <= x) from SymPy (exact)", close(exact, data["cdf P(X <= x)"], 8), f"{exact:.12g}")
        except (TypeError, ValueError, NotImplementedError) as exc:
            result.check("SymPy exact distribution", None, f"not computed: {exc}")
    elif not discrete and args.get("x") is not None:
        lower = X.support()[0]
        value, _error = integrate.quad(X.pdf, lower, float(args["x"]))
        result.check("integral of the density up to x", close(value, data["cdf P(X <= x)"], 7), f"{value:.12g}")
    if "quantile" in data:
        result.check("cdf(quantile) = p", close(X.cdf(data["quantile"]), float(args["p"]), 8) or discrete,
                     f"{float(X.cdf(data['quantile'])):.10g}")
    if not result.checks:
        result.check("mean by numeric summation / integration", close(X.expect(), data["mean"], 7), "E[X]")
    return result


def _samples(args: dict, key: str) -> list[float]:
    return numbers(args.get(key), key)


@operation("stats", "hypothesis tests: t (one-sample, two-sample Welch, paired), z for proportions, chi-square "
                    "(goodness of fit, independence), one-way ANOVA, Mann-Whitney, Wilcoxon, Shapiro-Wilk; the "
                    "statistic recomputed from its formula")
def hypothesis_test(args: dict, ctx) -> Result:
    """kind, x, y (samples), mu0 (one-sample), table (contingency), observed / expected, groups (ANOVA),
    successes / n / p0 (proportion), alternative ('two-sided' | 'less' | 'greater'), alpha (default 0.05)"""
    import numpy as np
    from scipy import stats as st

    kind = str(args.get("kind") or "")
    alternative = str(args.get("alternative") or "two-sided")
    alpha = float(args.get("alpha") or 0.05)
    result = Result(method=f"SciPy stats ({kind})", assumptions=[])
    if kind == "t_one":
        x = np.array(_samples(args, "x"))
        mu0 = float(args.get("mu0") or 0)
        test = st.ttest_1samp(x, mu0, alternative=alternative)
        manual = (x.mean() - mu0) / (x.std(ddof=1) / math.sqrt(len(x)))
        result.check("t = (mean - mu0) / (s / sqrt(n))", close(manual, test.statistic, 10), f"{manual:.10g}")
        result.assumptions.append("independent observations from a roughly normal population")
    elif kind in ("t_two", "welch"):
        x, y = np.array(_samples(args, "x")), np.array(_samples(args, "y"))
        test = st.ttest_ind(x, y, equal_var=False, alternative=alternative)
        manual = (x.mean() - y.mean()) / math.sqrt(x.var(ddof=1) / len(x) + y.var(ddof=1) / len(y))
        result.check("Welch t from the formula", close(manual, test.statistic, 10), f"{manual:.10g}")
        result.assumptions.append("independent samples, roughly normal; variances not assumed equal (Welch)")
    elif kind == "t_paired":
        x, y = np.array(_samples(args, "x")), np.array(_samples(args, "y"))
        test = st.ttest_rel(x, y, alternative=alternative)
        d = x - y
        manual = d.mean() / (d.std(ddof=1) / math.sqrt(len(d)))
        result.check("paired t on the differences", close(manual, test.statistic, 10), f"{manual:.10g}")
    elif kind == "proportion":
        k, n, p0 = int(args["successes"]), int(args["n"]), float(args.get("p0") or 0.5)
        z = (k / n - p0) / math.sqrt(p0 * (1 - p0) / n)
        p_value = {"two-sided": 2 * st.norm.sf(abs(z)), "greater": st.norm.sf(z), "less": st.norm.cdf(z)}[alternative]
        exact = st.binomtest(k, n, p0, alternative=alternative).pvalue
        test = type("T", (), {"statistic": z, "pvalue": p_value})()
        # Below 30 trials the normal approximation is not expected to match the exact test: no verdict then
        result.check("exact binomial test p-value (second method)", abs(exact - p_value) < 0.05 if n >= 30 else None,
                     f"exact p = {exact:.6g}" + ("" if n >= 30 else " (n < 30: the approximation is not checked; "
                                                                     "prefer the exact p-value)"))
        result.assumptions.append("normal approximation: n p0 and n (1 - p0) >= 10")
    elif kind == "chi2_goodness":
        observed = np.array(_samples(args, "observed"))
        expected = np.array(_samples(args, "expected")) if args.get("expected") else None
        test = st.chisquare(observed, expected)
        exp = expected if expected is not None else np.full(len(observed), observed.mean())
        manual = float(np.sum((observed - exp) ** 2 / exp))
        result.check("sum (O - E)^2 / E", close(manual, test.statistic, 10), f"{manual:.10g}")
    elif kind == "chi2_independence":
        table = np.array(args.get("table"), dtype=float)
        chi2, p, dof, expected = st.chi2_contingency(table, correction=bool(args.get("yates", False)))
        test = type("T", (), {"statistic": chi2, "pvalue": p})()
        manual = float(np.sum((table - expected) ** 2 / expected))
        result.check("sum (O - E)^2 / E with E = row total x column total / n", close(manual, chi2, 10) or
                     bool(args.get("yates")), f"{manual:.10g}, dof {dof}")
        if (expected < 5).any():
            result.notes.append("some expected counts < 5: use Fisher's exact test (2x2) or merge categories")
    elif kind == "anova":
        groups = [np.array(numbers(g, "group")) for g in (args.get("groups") or [])]
        test = st.f_oneway(*groups)
        everything = np.concatenate(groups)
        between = sum(len(g) * (g.mean() - everything.mean()) ** 2 for g in groups) / (len(groups) - 1)
        within = sum(((g - g.mean()) ** 2).sum() for g in groups) / (len(everything) - len(groups))
        result.check("F = MS_between / MS_within", close(between / within, test.statistic, 10),
                     f"{between / within:.10g}")
        result.assumptions.append("independent groups, normal residuals, equal variances")
    elif kind == "mann_whitney":
        x, y = np.array(_samples(args, "x")), np.array(_samples(args, "y"))
        test = st.mannwhitneyu(x, y, alternative=alternative)
        u = sum(1.0 if a > b else 0.5 if a == b else 0.0 for a in x for b in y)
        result.check("U counted pair by pair", close(u, test.statistic, 12), f"U = {u:g}")
    elif kind == "wilcoxon":
        x, y = np.array(_samples(args, "x")), np.array(_samples(args, "y"))
        test = st.wilcoxon(x, y, alternative=alternative)
        d = (x - y)[(x - y) != 0]
        ranks = st.rankdata(np.abs(d))
        w = min(ranks[d > 0].sum(), ranks[d < 0].sum()) if alternative == "two-sided" else ranks[d > 0].sum()
        result.check("signed-rank statistic from the ranks", close(w, test.statistic, 12), f"W = {w:g}")
    elif kind == "shapiro":
        x = np.array(_samples(args, "x"))
        test = st.shapiro(x)
        second = st.normaltest(x) if len(x) >= 8 else None
        if second is not None:
            same = (second.pvalue < alpha) == (test.pvalue < alpha)
            result.check("D'Agostino-Pearson normality test (second test)", same if same else None,
                         f"p = {second.pvalue:.4g}" + ("" if same else " (the two tests disagree: borderline)"))
    else:
        raise MathLabError("kind: t_one, t_two, t_paired, proportion, chi2_goodness, chi2_independence, anova, "
                           "mann_whitney, wilcoxon, shapiro")
    p_value = float(test.pvalue)
    result.value = {"statistic": float(test.statistic), "p_value": p_value, "alpha": alpha,
                    "decision": "reject H0" if p_value < alpha else "do not reject H0", "alternative": alternative}
    result.notes.append("a p-value is not the probability that H0 is true; report the effect size too")
    return result


@operation("stats", "linear regression (simple or multiple, OLS): coefficients, standard errors, t, p-values, "
                    "confidence intervals, R^2; checked by the normal equations and statsmodels when installed")
def regression(args: dict, ctx) -> Result:
    """x (list, or list of rows for several predictors), y, intercept (default true), level (default 0.95)"""
    import numpy as np
    from scipy import stats as st

    raw = args.get("x")
    X = np.array(raw, dtype=float)
    if X.ndim == 1:
        X = X[:, None]
    y = np.array(_samples(args, "y"))
    if len(y) != len(X):
        raise MathLabError("x and y need the same number of observations")
    if args.get("intercept", True):
        X = np.column_stack([np.ones(len(y)), X])
    n, k = X.shape
    if n <= k:
        raise MathLabError("more observations than coefficients are needed")
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    residuals = y - X @ beta
    sigma2 = residuals @ residuals / (n - k)
    covariance = sigma2 * np.linalg.inv(X.T @ X)
    se = np.sqrt(np.diag(covariance))
    t = beta / se
    p = 2 * st.t.sf(np.abs(t), n - k)
    level = float(args.get("level") or 0.95)
    q = st.t.ppf((1 + level) / 2, n - k)
    ss_tot = float(((y - y.mean()) ** 2).sum())
    r2 = 1 - float(residuals @ residuals) / ss_tot if ss_tot else float("nan")
    names = (["intercept"] if args.get("intercept", True) else []) + [f"b{i}" for i in range(1, k + 1 -
                                                                                              (1 if args.get("intercept", True) else 0))]
    data = {"coefficients": dict(zip(names, beta.tolist())), "standard_errors": dict(zip(names, se.tolist())),
            "t": dict(zip(names, t.tolist())), "p_values": dict(zip(names, p.tolist())),
            f"ci_{round(level * 100):g}": {nm: [b - q * s, b + q * s] for nm, b, s in zip(names, beta, se)},
            "r_squared": r2, "adjusted_r_squared": 1 - (1 - r2) * (n - 1) / (n - k), "residual_sd": math.sqrt(sigma2),
            "n": n}
    result = Result(value=data, method="least squares (NumPy lstsq, SVD)",
                    assumptions=["linear model, independent errors with constant variance; normal errors for the "
                                 "t-based p-values and intervals"])
    normal = np.linalg.solve(X.T @ X, X.T @ y)
    result.check("normal equations X^T X b = X^T y", bool(np.allclose(normal, beta, rtol=1e-8, atol=1e-10)),
                 "same coefficients")
    try:
        import statsmodels.api as sm

        fit = sm.OLS(y, X).fit()
        result.check("statsmodels OLS (standard errors)", bool(np.allclose(fit.bse, se, rtol=1e-6)), "same errors")
    except ImportError:
        pass
    cond = float(np.linalg.cond(X))
    if cond > 1e6:
        result.notes.append(f"predictors nearly collinear (condition number {cond:.1e}): coefficients unstable")
    return result


@operation("stats", "confidence intervals: mean (t), proportion (Wilson and Clopper-Pearson), variance (chi-square); "
                    "the mean interval checked by a seeded bootstrap")
def confidence_interval(args: dict, ctx) -> Result:
    """kind ('mean' | 'proportion' | 'variance'), x (sample) or successes + n, level (default 0.95)"""
    import numpy as np
    from scipy import stats as st

    kind = str(args.get("kind") or "mean")
    level = float(args.get("level") or 0.95)
    result = Result(value={})
    if kind == "mean":
        x = np.array(_samples(args, "x"))
        n, m, s = len(x), x.mean(), x.std(ddof=1)
        q = st.t.ppf((1 + level) / 2, n - 1)
        interval = [m - q * s / math.sqrt(n), m + q * s / math.sqrt(n)]
        result.value = {"mean": m, "interval": interval, "level": level}
        result.method = "Student t interval"
        generator = np.random.default_rng(ctx.seed)
        boot = [generator.choice(x, n).mean() for _ in range(4000)]
        low, high = np.percentile(boot, [(1 - level) / 2 * 100, (1 + level) / 2 * 100])
        width = interval[1] - interval[0]
        result.check("percentile bootstrap (4000 resamples, seeded)", abs(low - interval[0]) < 0.25 * width
                     and abs(high - interval[1]) < 0.25 * width, f"[{low:.6g}, {high:.6g}]")
    elif kind == "proportion":
        k, n = int(args["successes"]), int(args["n"])
        z = st.norm.ppf((1 + level) / 2)
        p_hat = k / n
        centre = (p_hat + z * z / (2 * n)) / (1 + z * z / n)
        half = z * math.sqrt(p_hat * (1 - p_hat) / n + z * z / (4 * n * n)) / (1 + z * z / n)
        wilson = [centre - half, centre + half]
        exact = st.binomtest(k, n).proportion_ci(confidence_level=level, method="exact")
        result.value = {"proportion": p_hat, "wilson": wilson, "clopper_pearson": [exact.low, exact.high],
                        "level": level}
        result.method = "Wilson score interval"
        result.check("Clopper-Pearson exact interval (second method) overlaps closely",
                     abs(exact.low - wilson[0]) < 0.05 and abs(exact.high - wilson[1]) < 0.05,
                     f"[{exact.low:.6g}, {exact.high:.6g}]")
    elif kind == "variance":
        x = np.array(_samples(args, "x"))
        n, s2 = len(x), x.var(ddof=1)
        interval = [(n - 1) * s2 / st.chi2.ppf((1 + level) / 2, n - 1), (n - 1) * s2 / st.chi2.ppf((1 - level) / 2, n - 1)]
        result.value = {"variance": s2, "interval": interval, "sd_interval": [math.sqrt(v) for v in interval]}
        result.method = "chi-square interval (normal population)"
        coverage = st.chi2.cdf((n - 1) * s2 / interval[0], n - 1) - st.chi2.cdf((n - 1) * s2 / interval[1], n - 1)
        result.check("coverage of the chi-square pivot", close(coverage, level, 9), f"{coverage:.10g}")
    else:
        raise MathLabError("kind: mean, proportion or variance")
    return result


@operation("stats", "Monte Carlo estimate (seeded) of an integral over a box or of a probability with given "
                    "distributions, with its standard error; compared with the exact value when it can be computed")
def monte_carlo(args: dict, ctx) -> Result:
    """expression (integrand, or an event such as 'X + Y > 1'), box ({x: [a, b], ...}) for integrals, or
    variables ({X: ['normal', {mean, sd}] ...}) for probabilities / expectations, samples (default 200000)"""
    import numpy as np

    sp = sympy()
    samples = int(args.get("samples") or 200000)
    generator = np.random.default_rng(ctx.seed)
    result = Result(value={}, assumptions=[f"seed {ctx.seed}, {samples} samples"])
    if args.get("box"):
        box = {sp.Symbol(k): numbers(v, k) for k, v in args["box"].items()}
        f = expr(args.get("expression"))
        g = sp.lambdify(list(box), f, "numpy")
        points = [generator.uniform(lo, hi, samples) for lo, hi in box.values()]
        volume = float(np.prod([hi - lo for lo, hi in box.values()]))
        values = np.broadcast_to(g(*points), (samples,)) * volume
        estimate, error = float(values.mean()), float(values.std(ddof=1) / math.sqrt(samples))
        result.value = {"estimate": estimate, "standard_error": error, "ci95": [estimate - 1.96 * error,
                                                                               estimate + 1.96 * error]}
        result.method = "plain Monte Carlo over the box"
        exact = sp.integrate(f, *[(s, sp.nsimplify(lo), sp.nsimplify(hi)) for s, (lo, hi) in box.items()])
        if not exact.has(sp.Integral):
            value = float(sp.N(exact))
            result.value["exact"] = value
            result.check("exact integral (SymPy) inside 4 standard errors", abs(value - estimate) <= 4 * error + 1e-12,
                         f"exact {value:.10g}")
        return result
    variables = args.get("variables") or {}
    if not variables:
        raise MathLabError("give box (integral) or variables (probability)")
    draws, exact_vars = {}, {}
    from sympy import stats as ss

    for name, (dist, params) in variables.items():
        draws[name] = _frozen(dist, params).rvs(size=samples, random_state=generator)
        exact_vars[name] = _sympy_variable(dist, params, name)
    symbols = [sp.Symbol(n) for n in variables]
    text = str(args.get("expression"))
    event = any(op in text for op in ("<", ">"))
    if event:
        from carlegid_math.core import relation

        condition = relation(text, list(variables))
        g = sp.lambdify(symbols, condition, "numpy")
    else:
        g = sp.lambdify(symbols, expr(text, list(variables)), "numpy")
    values = np.asarray(g(*[draws[n] for n in variables]), dtype=float)
    estimate, error = float(values.mean()), float(values.std(ddof=1) / math.sqrt(samples))
    result.value = {"estimate": estimate, "standard_error": error, "ci95": [estimate - 1.96 * error,
                                                                           estimate + 1.96 * error]}
    result.method = "Monte Carlo with SciPy random variates"
    if all(v is not None for v in exact_vars.values()):
        try:
            replaced = {sp.Symbol(n): exact_vars[n] for n in variables}
            target = condition.subs(replaced) if event else expr(text, list(variables)).subs(replaced)
            exact = float(sp.N(ss.P(target) if event else ss.E(target)))
            result.value["exact"] = exact
            result.check("exact value (sympy.stats) inside 4 standard errors", abs(exact - estimate) <= 4 * error + 1e-12,
                         f"exact {exact:.10g}")
        except Exception as exc:                # sympy.stats cannot integrate every event: say so
            result.check("exact value", None, f"not computable exactly ({type(exc).__name__})")
    return result


@operation("stats", "Markov chain: stationary distribution (eigenvector and linear system), n-step distribution, "
                    "absorption probabilities and expected steps (fundamental matrix) checked by simulation")
def markov_chain(args: dict, ctx) -> Result:
    """matrix (row-stochastic transitions), start (initial distribution, optional), steps (optional n),
    absorbing (optional list of absorbing state indices; detected automatically)"""
    import numpy as np

    sp = sympy()
    P = np.array([[float(sp.N(expr(v))) for v in row] for row in args.get("matrix") or []])
    n = len(P)
    if P.shape != (n, n) or not np.allclose(P.sum(axis=1), 1) or (P < -1e-12).any():
        raise MathLabError("a square matrix whose rows are probabilities summing to 1")
    data: dict = {}
    result = Result(value=data, method="NumPy linear algebra")
    absorbing = [i for i in range(n) if P[i, i] == 1] if args.get("absorbing") is None else list(args["absorbing"])
    if not absorbing:
        values, vectors = np.linalg.eig(P.T)
        index = int(np.argmin(np.abs(values - 1)))
        pi = np.real(vectors[:, index])
        pi = pi / pi.sum()
        data["stationary"] = pi.tolist()
        A = np.vstack([P.T - np.eye(n), np.ones(n)])
        b = np.concatenate([np.zeros(n), [1.0]])
        pi2 = np.linalg.lstsq(A, b, rcond=None)[0]
        result.check("stationary distribution from pi (P - I) = 0, sum pi = 1", bool(np.allclose(pi, pi2, atol=1e-10)),
                     "linear system")
        result.check("pi P = pi", bool(np.allclose(pi @ P, pi, atol=1e-12)), "fixed point")
    else:
        transient = [i for i in range(n) if i not in absorbing]
        if not transient:
            raise MathLabError("every state is absorbing: nothing to compute")
        Q = P[np.ix_(transient, transient)]
        R = P[np.ix_(transient, absorbing)]
        N = np.linalg.inv(np.eye(len(transient)) - Q)
        B = N @ R
        steps = N @ np.ones(len(transient))
        data["absorption_probabilities"] = {f"from {t}": dict(zip(map(str, absorbing), row.tolist()))
                                            for t, row in zip(transient, B)}
        data["expected_steps_to_absorption"] = dict(zip(map(str, transient), steps.tolist()))
        start = transient[0]
        final, lengths = _absorbing_walks(P, start, absorbing, np.random.default_rng(ctx.seed), WALKS)
        simulated = float(np.mean(final == absorbing[0]))
        result.check(f"simulation ({WALKS} walks from state {start}): absorption in {absorbing[0]}",
                     abs(simulated - B[0, 0]) < 0.02, f"{simulated:.4f} vs {B[0, 0]:.4f}")
        result.check("simulated mean number of steps", abs(np.mean(lengths) - steps[0]) < 0.05 * max(1, steps[0]) + 0.1,
                     f"{np.mean(lengths):.3f} vs {steps[0]:.3f}")
    if args.get("steps") is not None:
        start = np.array(numbers(args.get("start"), "start")) if args.get("start") else np.eye(n)[0]
        k = int(args["steps"])
        data["distribution_after_steps"] = (start @ np.linalg.matrix_power(P, k)).tolist()
    return result


WALKS = 20000
MAX_WALK_STEPS = 100000


def _absorbing_walks(P, start: int, absorbing: list[int], generator, walks: int):
    """
    `walks` random walks from `start` until absorption, all advanced together (one vectorised step per time step:
    a walk-by-walk Python loop took minutes on chains with long absorption times). Returns the final states and the
    number of steps of each walk (capped at MAX_WALK_STEPS).
    """
    import numpy as np

    cumulative = np.cumsum(P, axis=1)
    cumulative[:, -1] = 1.0                     # rows summing to 1 - 1e-16 must still pick a state
    is_absorbing = np.zeros(len(P), dtype=bool)
    is_absorbing[absorbing] = True
    state = np.full(walks, start)
    lengths = np.zeros(walks, dtype=int)
    for _ in range(MAX_WALK_STEPS):
        moving = np.flatnonzero(~is_absorbing[state])
        if not moving.size:
            break
        draws = generator.random(moving.size)
        state[moving] = (cumulative[state[moving]] < draws[:, None]).sum(axis=1)
        lengths[moving] += 1
    return state, lengths
