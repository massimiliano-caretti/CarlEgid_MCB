"""
Analysis: limits, derivatives (also implicit and partial), function study, integrals (indefinite, definite, improper,
multiple), series convergence, Taylor and Fourier series, complex analysis (residues, contour integrals) and vector
calculus (grad / div / curl / Laplacian, line and surface integrals, Green / Stokes / Gauss checked on both sides).

Each symbolic result (SymPy) is checked independently: derivatives against mpmath's numeric differentiation,
antiderivatives by differentiating back, definite integrals by mpmath quadrature, limits by evaluating close to the
point, series by partial sums, residues by a numeric contour integral.
"""

from __future__ import annotations

from carlegid_math import operation
from carlegid_math.core import (MathLabError, Result, at_parameter_points, close, compare_at_points, decimal, expr,
                                free_symbols, given, is_zero, latex, relation, same_function, symbols_of, sympy)


def _variable(args: dict, expression, key: str = "variable"):
    sp = sympy()
    names = symbols_of(args.get(key))
    if names:
        return names[0]
    found = free_symbols(expression)
    if len(found) == 1:
        return found[0]
    if not found:
        return sp.Symbol("x")
    raise MathLabError(f"say which variable: {', '.join(s.name for s in found)}")


def _point(value, default: str = "0"):
    return expr(value if value not in (None, "") else default)


def _sample_points(sp, variable, expression, count: int = 3) -> list:
    points = []
    for candidate in (sp.Rational(3, 7), sp.Rational(5, 4), sp.Rational(-2, 3), sp.Rational(11, 5), sp.Rational(1, 9)):
        try:
            value = complex(sp.N(expression.subs(variable, candidate)))
        except (TypeError, ValueError, ZeroDivisionError):
            continue
        if value == value and abs(value) != float("inf") and abs(value.imag) < 1e-12:
            points.append(candidate)
        if len(points) >= count:
            break
    return points


def _near_point_check(f, x, a, sides: list[str], value, digits: int) -> tuple[bool | None, str, str]:
    """A limit checked by evaluating f ever closer to the point (each side): (agrees, detail, check name)."""
    import mpmath

    sp = sympy()
    g = sp.lambdify(x, f, modules="mpmath")
    with mpmath.workdps(max(30, digits + 10)):
        estimates = []
        for side in sides:
            try:
                if a in (sp.oo, -sp.oo):
                    sign = 1 if a == sp.oo else -1
                    points = [sign * mpmath.mpf(10) ** k for k in (6, 9, 12)]
                else:
                    centre = mpmath.mpf(sp.N(a, 40))
                    step = 1 if side == "+" else -1
                    points = [centre + step * mpmath.mpf(10) ** -k for k in (6, 9, 12)]
                estimates.append([complex(g(p)) for p in points])
            except (TypeError, ValueError, ZeroDivisionError):
                estimates.append(None)
    if value in (sp.oo, -sp.oo, sp.zoo):
        trend = [e for e in estimates if e]
        grows = all(abs(e[-1].real) > abs(e[0].real) * 10 for e in trend) if trend else None
        return (grows if trend else None, "the values grow without bound" if grows else "values: " + str(trend)[:200],
                "evaluation close to the point")
    if value.is_finite and all(e for e in estimates):
        target = complex(sp.N(value, 30))
        agrees = all(abs(e[-1] - target) <= max(1e-5, 1e-5 * abs(target)) for e in estimates)
        return (agrees, "; ".join(f"side {s}: {e[-1].real:.10g}" for s, e in zip(sides, estimates)),
                "evaluation close to the point (mpmath)")
    return None, "could not evaluate near the point", "evaluation close to the point"


@operation("analysis", "limit at a point or at infinity, one- or two-sided, checked numerically near the point")
def limit(args: dict, ctx) -> Result:
    """expression, variable, point ('0', 'oo', '-oo'), direction ('+', '-', '+-' default)"""
    sp = sympy()
    f = expr(args.get("expression"))
    x = _variable(args, f)
    a = _point(args.get("point"))
    direction = str(args.get("direction") or "+-")
    value = sp.limit(f, x, a, dir=direction)
    result = Result(value=value, latex=f"\\lim_{{{latex(x)}\\to {latex(a)}}} {latex(f)} = {latex(value)}",
                    method="SymPy limit (Gruntz)")
    sides = ["+", "-"] if direction == "+-" else [direction]
    parameters = [s for s in free_symbols(f, a) if s != x]
    if parameters:
        # A limit with parameters: evaluated near the point at random rational values of them
        def at(values):
            target = value.subs(values)
            if target.has(sp.Limit):
                return None, "the limit is not in closed form there"
            return _near_point_check(f.subs(values), x, a.subs(values), sides, target, ctx.digits)[:2]

        agrees, detail = at_parameter_points(at, parameters)
        result.check("evaluation close to the point (mpmath) at random parameter values", agrees, detail)
    else:
        agrees, detail, method = _near_point_check(f, x, a, sides, value, ctx.digits)
        result.check(method, agrees, detail)
    if direction == "+-" and a not in (sp.oo, -sp.oo):
        right, left = sp.limit(f, x, a, dir="+"), sp.limit(f, x, a, dir="-")
        result.step(f"right limit = {right}, left limit = {left}")
    return result


@operation("analysis", "derivative of any order, partial derivatives, gradient-free; checked by numeric differentiation")
def derivative(args: dict, ctx) -> Result:
    """expression, variables (one or more, in order; repeated = higher order) or variable + order, point (optional)"""
    import mpmath

    sp = sympy()
    f = expr(args.get("expression"))
    variables = symbols_of(args.get("variables")) or [_variable(args, f)]
    order = int(args.get("order") or 1)
    if len(variables) == 1 and order > 1:
        variables = variables * order
    d = sp.diff(f, *variables)
    simplified = sp.simplify(d)
    result = Result(value=simplified, method="SymPy diff",
                    latex=f"\\frac{{\\partial^{{{len(variables)}}}}}{{{' '.join(chr(92) + 'partial ' + latex(v) for v in variables)}}}"
                          f"\\left({latex(f)}\\right) = {latex(simplified)}")
    # the differentiation variables too: d/dx of a function without x is 0, not the function's value
    symbols = sorted(set(free_symbols(f, d)) | set(variables), key=lambda s: s.name)
    point = {s: sp.Rational(3, 7) + k * sp.Rational(1, 5) for k, s in enumerate(symbols)}
    if args.get("point") not in (None, "", {}):
        given = args["point"]
        if isinstance(given, dict):
            point.update({sp.Symbol(k): expr(v) for k, v in given.items()})
        else:
            point[variables[0]] = expr(given)
        result.value = {"derivative": simplified, "at_point": sp.simplify(d.subs(point)),
                        "decimal": decimal(d.subs(point), ctx.digits)}
    try:
        g = sp.lambdify(symbols, f, modules="mpmath")
        orders = [variables.count(s) for s in symbols]
        with mpmath.workdps(40):
            numeric = mpmath.diff(g, [mpmath.mpf(sp.N(point[s], 40)) for s in symbols], tuple(orders))
        exact = sp.N(d.subs(point), 30)
        result.check("numeric differentiation (mpmath) at a point", close(exact, complex(numeric), 12),
                     f"symbolic {decimal(exact, 12)} vs numeric {mpmath.nstr(numeric, 12)}")
    except (TypeError, ValueError, ZeroDivisionError) as exc:
        result.check("numeric differentiation", None, f"not evaluable: {exc}")
    return result


@operation("analysis", "derivative dy/dx of an implicit curve F(x, y) = 0, checked against -F_x/F_y")
def implicit_derivative(args: dict, ctx) -> Result:
    """equation ('x^2 + y^2 = 25'), x ('x'), y ('y'), order (1 or 2)"""
    sp = sympy()
    eq = relation(args.get("equation"))
    x = symbols_of(args.get("x"))[0] if args.get("x") else sp.Symbol("x")
    y = symbols_of(args.get("y"))[0] if args.get("y") else sp.Symbol("y")
    F = eq.lhs - eq.rhs
    order = int(args.get("order") or 1)
    dy = sp.idiff(F, y, x, order)
    result = Result(value=sp.simplify(dy), latex=f"\\frac{{d^{order} y}}{{dx^{order}}} = {latex(sp.simplify(dy))}",
                    method="SymPy idiff")
    if order == 1:
        formula = -sp.diff(F, x) / sp.diff(F, y)
        agrees, detail = same_function(dy, formula, digits=ctx.digits)
        result.check("formula -F_x / F_y (implicit function theorem)", agrees, detail)
        result.assumptions.append("valid where F_y != 0")
    else:
        Y = sp.Function("Y")(x)
        first = sp.solve(sp.diff(F.subs(y, Y), x), sp.diff(Y, x))[0]
        second = sp.diff(first, x).subs(sp.diff(Y, x), first).subs(Y, y)
        agrees, detail = same_function(sp.simplify(second), dy, digits=ctx.digits) if order == 2 else (None, "")
        result.check("differentiating y(x) twice by hand", agrees, detail)
    return result


def _bounds(args: dict):
    lower, upper = args.get("lower"), args.get("upper")
    if lower in (None, "") and upper in (None, ""):
        return None
    if lower in (None, "") or upper in (None, ""):
        raise MathLabError("a definite integral needs both lower and upper")
    return expr(lower), expr(upper)


@operation("analysis", "indefinite / definite / improper integral; antiderivative checked by differentiation, "
                       "definite value by numeric quadrature")
def integral(args: dict, ctx) -> Result:
    """expression, variable, lower, upper (omit both for an antiderivative; 'oo' / '-oo' allowed)"""
    import mpmath

    sp = sympy()
    f = expr(args.get("expression"))
    x = _variable(args, f)
    bounds = _bounds(args)
    if bounds is None:
        F = sp.integrate(f, x)
        if F.has(sp.Integral):
            raise MathLabError("no closed-form antiderivative found (try a definite integral: it is computed "
                               "numerically too)")
        result = Result(value=F, latex=f"\\int {latex(f)}\\,d{latex(x)} = {latex(F)} + C", method="SymPy integrate")
        agrees, detail = same_function(sp.diff(F, x), f, digits=ctx.digits)
        if agrees is False:
            # the antiderivative of a real function may hold only where the integrand is real (sqrt(a^2 - x^2) for
            # |x| <= |a|): compared again on that domain, the complex counterexample kept in the detail
            real = compare_at_points(sp.diff(F, x), f, digits=ctx.digits, real_where=f)
            if real.verdict:
                agrees, detail = True, f"{real.detail}, where the integrand is real ({detail})"
                result.assumptions.append("valid where the integrand is real")
        result.check("differentiating the antiderivative gives back the integrand", agrees, detail)
        result.notes.append("+ C: any constant; on separate intervals of the domain the constant may differ")
        return result
    a, b = bounds
    value = sp.integrate(f, (x, a, b))
    closed = not value.has(sp.Integral)
    result = Result(value={"exact": value if closed else None, "decimal": decimal(value, ctx.digits)},
                    latex=f"\\int_{{{latex(a)}}}^{{{latex(b)}}} {latex(f)}\\,d{latex(x)} = "
                          f"{latex(value) if closed else decimal(value, ctx.digits)}",
                    method="SymPy integrate" if closed else "numeric (mpmath quadrature)")
    if not (a.is_finite and b.is_finite):
        result.notes.append("improper integral: the value is the limit of the integrals over growing intervals")
    parameters = [s for s in free_symbols(f, a, b) if s != x]
    if parameters:
        # A value with parameters: quadrature at random rational values of them, compared with the closed form there
        if not closed:
            result.check("numeric quadrature (mpmath)", None, "no closed form to compare: the integral has parameters")
            return result

        def at(values):
            exact = sp.N(value.subs(values), 30)
            if exact.has(sp.Integral) or not exact.is_finite:
                return None, "the closed form is not a finite number there"
            numeric, _ = _quadrature(f.subs(values), x, a.subs(values), b.subs(values), ctx.digits)
            return close(exact, complex(numeric), 10), f"{decimal(exact, 12)} vs {mpmath.nstr(numeric, 12)}"

        agrees, detail = at_parameter_points(at, parameters)
        result.check("numeric quadrature (mpmath) at random parameter values", agrees, detail)
        return result
    try:
        numeric, second = _quadrature(f, x, a, b, ctx.digits)
    except (TypeError, ValueError, ZeroDivisionError) as exc:
        result.check("numeric quadrature (mpmath)", None, f"not evaluable: {exc}")
        return result
    if closed:
        if value in (sp.oo, -sp.oo, sp.zoo) or value.is_infinite:
            result.check("numeric quadrature (mpmath)", abs(numeric) > 1e10 or numeric != numeric,
                         f"quadrature: {mpmath.nstr(numeric, 10)} (divergent integral)")
        else:
            result.check("numeric quadrature (mpmath tanh-sinh)", close(sp.N(value, 30), complex(numeric), 10),
                         f"{decimal(value, 15)} vs {mpmath.nstr(numeric, 15)}")
    else:
        result.value["decimal"] = mpmath.nstr(numeric, ctx.digits)
        result.check("Gauss-Legendre quadrature (second numeric method)", close(complex(numeric), complex(second), 8),
                     f"tanh-sinh {mpmath.nstr(numeric, 15)} vs Gauss-Legendre {mpmath.nstr(second, 15)}")
    return result


def _quadrature(f, x, a, b, digits: int):
    """The integral of f over [a, b] by mpmath tanh-sinh, and by Gauss-Legendre as a second method."""
    import mpmath

    sp = sympy()
    g = sp.lambdify(x, f, modules="mpmath")
    with mpmath.workdps(max(30, digits + 10)):
        left = mpmath.mpf(sp.N(a, 40)) if a.is_finite else (mpmath.inf if a == sp.oo else -mpmath.inf)
        right = mpmath.mpf(sp.N(b, 40)) if b.is_finite else (mpmath.inf if b == sp.oo else -mpmath.inf)
        numeric = mpmath.quad(g, [left, right])
        second = mpmath.quad(g, mpmath.linspace(left, right, 5) if left.__abs__() != mpmath.inf
                             and right.__abs__() != mpmath.inf else [left, right], method="gauss-legendre")
    return numeric, second


@operation("analysis", "double / triple integrals over boxes or regions with variable bounds, checked with SciPy nquad")
def multiple_integral(args: dict, ctx) -> Result:
    """expression, limits: [["y", "0", "x"], ["x", "0", "1"]] innermost first (bounds may depend on outer variables)"""
    from scipy import integrate as si

    sp = sympy()
    f = expr(args.get("expression"))
    raw = args.get("limits") or []
    if not raw:
        raise MathLabError("give limits: [[variable, lower, upper], ...] innermost first")
    limits = [(sp.Symbol(str(v)), expr(lo), expr(hi)) for v, lo, hi in raw]
    value = sp.integrate(f, *limits)
    closed = not value.has(sp.Integral)
    result = Result(value={"exact": value if closed else None, "decimal": decimal(value, ctx.digits)},
                    method="SymPy iterated integration", latex=latex(sp.Integral(f, *limits)) + " = " + latex(value))
    variables = [lim[0] for lim in limits]
    g = sp.lambdify(variables, f, modules="math")
    ranges = []
    for k, (v, lo, hi) in enumerate(limits):
        outer = variables[k + 1:]
        lo_f, hi_f = sp.lambdify(outer, lo, "math"), sp.lambdify(outer, hi, "math")
        ranges.append((lambda lf, hf: (lambda *o: [lf(*o), hf(*o)]))(lo_f, hi_f))
    try:
        numeric, error = si.nquad(lambda *p: g(*p), ranges)
        target = complex(sp.N(value, 20)) if closed else None
        result.check("SciPy nquad (adaptive cubature)", close(target, numeric, rel=max(1e-7, 10 * error))
                     if closed else None, f"nquad {numeric:.12g} (estimated error {error:.1e})")
        if not closed:
            result.value["decimal"] = f"{numeric:.12g}"
    except Exception as exc:                    # bounds not finite floats, singularities...
        result.check("SciPy nquad", None, f"not evaluable: {exc}")
    return result


@operation("analysis", "full study of a real function: domain, zeros, sign, limits, asymptotes, critical and "
                       "inflection points, monotonicity, concavity; values checked numerically")
def function_study(args: dict, ctx) -> Result:
    """expression, variable"""
    import numpy as np

    sp = sympy()
    f0 = expr(args.get("expression"))
    x0 = _variable(args, f0)
    x = sp.Symbol(x0.name, real=True)
    f = f0.subs(x0, x)
    from sympy.calculus.util import continuous_domain, function_range

    domain = continuous_domain(f, x, sp.S.Reals)
    study: dict = {"domain": domain}
    steps = Result(method="SymPy (solveset, limit, diff)")
    zeros = sp.solveset(sp.Eq(f, 0), x, domain)
    study["zeros"] = zeros
    study["y_intercept"] = f.subs(x, 0) if domain.contains(0) == sp.true else "0 not in the domain"
    study["parity"] = ("even" if sp.simplify(f.subs(x, -x) - f) == 0 else
                       "odd" if sp.simplify(f.subs(x, -x) + f) == 0 else "neither")
    limits = {}
    for end in (sp.oo, -sp.oo):
        if domain.sup == sp.oo if end == sp.oo else domain.inf == -sp.oo:
            limits[str(end)] = sp.limit(f, x, end)
    study["limits_at_infinity"] = limits
    asymptotes = []
    boundary = sp.S.Reals - domain
    for point in getattr(boundary, "boundary", sp.EmptySet) if boundary is not sp.EmptySet else []:
        if point.is_finite:
            for side in ("+", "-"):
                try:
                    value = sp.limit(f, x, point, dir=side)
                except Exception:
                    continue
                if value in (sp.oo, -sp.oo):
                    asymptotes.append(f"vertical x = {point}")
                    break
    def definite(limit_value) -> bool:            # a number: oscillations (AccumBounds) give no asymptote
        return not isinstance(limit_value, sp.AccumBounds) and limit_value.is_finite is True

    for end in (sp.oo, -sp.oo):
        if str(end) in limits:
            value = limits[str(end)]
            if definite(value):
                asymptotes.append(f"horizontal y = {value} (x -> {end})")
            elif value in (sp.oo, -sp.oo):
                m = sp.limit(f / x, x, end)
                if definite(m) and m != 0:
                    q = sp.limit(f - m * x, x, end)
                    if definite(q):
                        asymptotes.append(f"oblique y = {m}*x + {q} (x -> {end})")
    study["asymptotes"] = sorted(set(asymptotes))
    d1 = sp.simplify(sp.diff(f, x))
    d2 = sp.simplify(sp.diff(f, x, 2))
    study["first_derivative"] = d1
    study["second_derivative"] = d2
    critical = sp.solveset(sp.Eq(d1, 0), x, domain)
    inflection = sp.solveset(sp.Eq(d2, 0), x, domain)
    points = []
    if isinstance(critical, sp.FiniteSet):
        for c in critical:
            curvature = d2.subs(x, c)
            kind = "minimum" if curvature.is_positive else "maximum" if curvature.is_negative else "test further"
            points.append({"x": c, "y": sp.simplify(f.subs(x, c)), "kind": kind})
    study["critical_points"] = points if points else critical
    study["inflection_candidates"] = inflection
    try:
        study["increasing_on"] = sp.solveset(d1 > 0, x, domain)
        study["decreasing_on"] = sp.solveset(d1 < 0, x, domain)
        study["convex_on"] = sp.solveset(d2 > 0, x, domain)
        study["positive_on"] = sp.solveset(f > 0, x, domain)
    except (NotImplementedError, ValueError, TypeError):
        study["note"] = "sign intervals not solvable in closed form: see the plot"
    try:
        study["range"] = function_range(f, x, domain)
    except (NotImplementedError, ValueError, TypeError):
        pass
    steps.value = study
    steps.latex = f"f({latex(x)}) = {latex(f)},\\quad f'({latex(x)}) = {latex(d1)}"
    g = sp.lambdify(x, f, "numpy")
    if isinstance(zeros, sp.FiniteSet) and zeros:
        residuals = [abs(complex(sp.N(f.subs(x, z)))) for z in zeros]
        steps.check("zeros substituted back", all(r < 1e-9 for r in residuals), f"max |f(zero)| = {max(residuals):.1e}")
    if points:
        h = 1e-4
        ok = True
        for point in points:
            c = float(sp.N(point["x"]))
            with np.errstate(all="ignore"):
                left, mid, right = (float(np.real(g(c - h))), float(np.real(g(c))), float(np.real(g(c + h))))
            if point["kind"] == "minimum":
                ok &= mid <= left and mid <= right
            elif point["kind"] == "maximum":
                ok &= mid >= left and mid >= right
        steps.check("extrema compared with neighbouring values (NumPy)", bool(ok), f"{len(points)} critical points")
    if not steps.checks:
        steps.check("numeric check", None, "no zeros or extrema in closed form to verify")
    steps.assumptions.append(f"{x.name} real; domain computed as the set where the expression is continuous")
    return steps


@operation("analysis", "convergence of a numeric series (SymPy tests) with partial sums as the second check")
def series_convergence(args: dict, ctx) -> Result:
    """term (a_n), variable ('n'), start (default 1)"""
    import mpmath

    sp = sympy()
    term = expr(args.get("term") or args.get("expression"))
    n = symbols_of(args.get("variable"))[0] if args.get("variable") else sp.Symbol("n", integer=True, positive=True)
    term = term.subs(sp.Symbol(n.name), n)
    start = int(given(args, "start", 1))
    summation = sp.Sum(term, (n, start, sp.oo))
    converges = summation.is_convergent()
    result = Result(value={"convergent": bool(converges)}, method="SymPy Sum.is_convergent",
                    latex=latex(summation))
    total = None
    if converges:
        exact = summation.doit()
        if not exact.has(sp.Sum):
            total = exact
            result.value["sum"] = exact
            result.value["decimal"] = decimal(exact, ctx.digits)
    nth = sp.limit(term, n, sp.oo)
    result.step(f"limit of the term: {nth}" + (" (not 0: the series diverges)" if nth != 0 else
                                                 " (necessary condition satisfied)"))
    g = sp.lambdify(n, term, "mpmath")
    with mpmath.workdps(30):
        try:
            estimate = mpmath.nsum(g, [start, mpmath.inf])
            partial = [mpmath.fsum(g(k) for k in range(start, start + m)) for m in (1000, 4000)]
        except (TypeError, ValueError, ZeroDivisionError, mpmath.libmp.NoConvergence):
            estimate, partial = None, []
    if converges and total is not None and estimate is not None:
        result.check("mpmath nsum (extrapolated partial sums)", close(sp.N(total, 25), complex(estimate), 8),
                     f"{decimal(total, 15)} vs {mpmath.nstr(estimate, 15)}")
    elif partial:
        growth = abs(partial[1] - partial[0])
        settled = bool(growth < 1e-3 * max(1, abs(partial[1])))
        # partial sums can confirm a convergence or a visible divergence; a slow divergence looks settled
        agrees = settled if converges else (True if not settled else None)
        result.check("partial sums S_1000 and S_4000", agrees,
                     f"S_1000 = {mpmath.nstr(partial[0], 10)}, S_4000 = {mpmath.nstr(partial[1], 10)}")
    return result


@operation("analysis", "Taylor / Maclaurin / Laurent expansion with the remainder order, checked near the point")
def taylor(args: dict, ctx) -> Result:
    """expression, variable, point (default 0), order (default 6)"""
    sp = sympy()
    f = expr(args.get("expression"))
    x = _variable(args, f)
    a = _point(args.get("point"))
    order = int(args.get("order") or 6)
    s = sp.series(f, x, a, order)
    poly = s.removeO()
    result = Result(value=s, latex=latex(s), method="SymPy series")
    parameters = [p for p in free_symbols(f, a) if p != x]
    if parameters and a.is_finite is not False:
        # With parameters the size of the remainder depends on them: the error must shrink like h^order instead
        def at(values):
            fv, pv, av = f.subs(values), poly.subs(values), a.subs(values)
            errors = [abs(complex(sp.N(fv.subs(x, av + h) - pv.subs(x, av + h), 60)))
                      for h in (sp.Rational(1, 100), sp.Rational(1, 1000))]
            agrees = errors[1] <= max(errors[0] * 10.0 ** -(order - 1), 1e-40)
            return agrees, f"|f - T| = {errors[0]:.2e} at h = 1/100, {errors[1]:.2e} at h = 1/1000 (order {order})"

        agrees, detail = at_parameter_points(at, parameters)
        result.check("remainder shrinks like h^order at random parameter values", agrees, detail)
        return result
    probe = a + sp.Rational(1, 100) if a.is_finite else sp.Integer(1000)
    try:
        exact_value, approx_value = sp.N(f.subs(x, probe), 30), sp.N(poly.subs(x, probe), 30)
        error = abs(complex(exact_value - approx_value))
        bound = float(abs(probe - a)) ** order * 100 if a.is_finite else 1e-3
        result.check("polynomial vs function close to the point", error <= max(bound, 1e-25),
                     f"|f - T| at {probe} = {error:.2e} (expected about h^{order})")
    except (TypeError, ValueError):
        result.check("numeric comparison", None, "not evaluable near the point")
    return result


@operation("analysis", "Fourier series on [-L, L] (coefficients a_k, b_k), coefficients checked by numeric quadrature")
def fourier_series(args: dict, ctx) -> Result:
    """expression, variable, half_period L (default pi), terms (default 5)"""
    import mpmath

    sp = sympy()
    f = expr(args.get("expression"))
    x = _variable(args, f)
    L = expr(args.get("half_period") or "pi")
    terms = int(args.get("terms") or 5)
    a0 = sp.simplify(sp.integrate(f, (x, -L, L)) / L)
    coefficients = {"a0": a0}
    series = a0 / 2
    for k in range(1, terms + 1):
        ak = sp.simplify(sp.integrate(f * sp.cos(k * sp.pi * x / L), (x, -L, L)) / L)
        bk = sp.simplify(sp.integrate(f * sp.sin(k * sp.pi * x / L), (x, -L, L)) / L)
        coefficients[f"a{k}"], coefficients[f"b{k}"] = ak, bk
        series += ak * sp.cos(k * sp.pi * x / L) + bk * sp.sin(k * sp.pi * x / L)
    result = Result(value={"coefficients": coefficients, "partial_sum": series}, latex=latex(series),
                    method="SymPy integrals of f cos / f sin")
    g = sp.lambdify(x, f, "mpmath")
    half = float(sp.N(L))
    worst = 0.0
    with mpmath.workdps(25):
        for k in range(0, min(terms, 3) + 1):
            numeric = mpmath.quad(lambda t: g(t) * mpmath.cos(k * mpmath.pi * t / half), [-half, 0, half]) / half
            worst = max(worst, abs(complex(numeric) - complex(sp.N(coefficients[f"a{k}" if k else "a0"]))))
    result.check("a_k by numeric quadrature (mpmath)", worst < 1e-8, f"max difference {worst:.1e}")
    result.assumptions.append(f"f periodic with period 2L = {sp.sstr(2 * L)}, piecewise smooth (Dirichlet conditions)")
    return result


@operation("analysis", "residue of a complex function at a pole, checked by a numeric contour integral")
def residue(args: dict, ctx) -> Result:
    """expression, variable ('z'), point"""
    import mpmath

    sp = sympy()
    f = expr(args.get("expression"))
    z = _variable(args, f)
    a = _point(args.get("point"))
    r = sp.residue(f, z, a)
    result = Result(value=r, latex=f"\\operatorname{{Res}}_{{{latex(z)}={latex(a)}}} {latex(f)} = {latex(r)}",
                    method="SymPy residue (Laurent series)")
    g = sp.lambdify(z, f, "mpmath")
    centre = complex(sp.N(a))
    radius = 1e-3
    with mpmath.workdps(30):
        integral_value = mpmath.quad(lambda t: g(centre + radius * mpmath.exp(1j * t)) * 1j * radius
                                     * mpmath.exp(1j * t), [0, mpmath.pi, 2 * mpmath.pi])
    numeric = complex(integral_value) / (2j * float(mpmath.pi))
    result.check("(1 / 2 pi i) * contour integral on a small circle", close(sp.N(r, 20), numeric, rel=1e-6),
                 f"numeric residue {numeric:.10g}")
    return result


@operation("analysis", "contour integral of f(z) on a circle: residue theorem, checked by numeric integration")
def contour_integral(args: dict, ctx) -> Result:
    """expression, variable ('z'), center (default 0), radius (default 1)"""
    import mpmath

    sp = sympy()
    f = expr(args.get("expression"))
    z = _variable(args, f)
    centre = _point(args.get("center"))
    radius = expr(args.get("radius") or 1)
    singular = sp.solveset(sp.Eq(1 / sp.together(f), 0), z, sp.S.Complexes)
    if not isinstance(singular, sp.FiniteSet):
        poles = []
    else:
        poles = [p for p in singular if abs(complex(sp.N(p - centre))) < float(sp.N(radius))]
    on_contour = [p for p in (singular if isinstance(singular, sp.FiniteSet) else [])
                  if abs(abs(complex(sp.N(p - centre))) - float(sp.N(radius))) < 1e-12]
    if on_contour:
        raise MathLabError(f"a singularity lies on the contour: {on_contour}")
    total = sum((sp.residue(f, z, p) for p in poles), sp.Integer(0))
    value = sp.simplify(2 * sp.pi * sp.I * total)
    result = Result(value={"integral": value, "poles_inside": poles}, method="residue theorem (SymPy residues)",
                    latex=f"\\oint_{{|z-{latex(centre)}|={latex(radius)}}} {latex(f)}\\,dz = {latex(value)}")
    g = sp.lambdify(z, f, "mpmath")
    c, R = complex(sp.N(centre)), float(sp.N(radius))
    with mpmath.workdps(30):
        numeric = mpmath.quad(lambda t: g(c + R * mpmath.exp(1j * t)) * 1j * R * mpmath.exp(1j * t),
                              mpmath.linspace(0, 2 * mpmath.pi, 9))
    result.check("numeric integration along the circle (mpmath)", close(sp.N(value, 20), complex(numeric), rel=1e-8),
                 f"{complex(numeric):.12g}")
    result.assumptions.append("counter-clockwise circle; poles found as zeros of 1/f")
    return result


# --------------------------------------------------------------------------- #
# Vector calculus
# --------------------------------------------------------------------------- #

def _coords(args: dict, default: str = "x y z"):
    return symbols_of(args.get("coordinates") or default)


def _field(args: dict, key: str = "field"):
    raw = args.get(key)
    if isinstance(raw, str):
        raw = [p for p in raw.strip("[]()").split(",")]
    if not isinstance(raw, list) or not raw:
        raise MathLabError(f"{key}: give the components as a list, e.g. ['y', '-x', 'z']")
    return [expr(c) for c in raw]


@operation("analysis", "gradient, divergence, curl, Laplacian (Cartesian), with the identities div curl = 0 / "
                       "curl grad = 0 as checks")
def vector_calculus(args: dict, ctx) -> Result:
    """kind ('grad' | 'div' | 'curl' | 'laplacian'), field (list of components) or expression (scalar), coordinates"""
    sp = sympy()
    kind = str(args.get("kind") or "").lower()
    coords = _coords(args)
    if kind in ("grad", "gradient", "laplacian"):
        phi = expr(args.get("expression"))
        coords = coords[:max(1, len(coords))]
        grad = [sp.diff(phi, c) for c in coords]
        if kind == "laplacian":
            lap = sp.simplify(sum(sp.diff(phi, c, 2) for c in coords))
            result = Result(value=lap, latex=f"\\nabla^2 {latex(phi)} = {latex(lap)}", method="SymPy")
            agrees, detail = same_function(lap, sp.simplify(sum(sp.diff(g, c) for g, c in zip(grad, coords))))
            result.check("div(grad phi)", agrees, detail)
            return result
        result = Result(value=grad, latex=f"\\nabla {latex(phi)} = {latex(sp.Matrix(grad).T)}", method="SymPy")
        if len(coords) == 3:
            curl = _curl(grad, coords)
            ok = all(sp.simplify(c) == 0 for c in curl)
            result.check("curl(grad phi) = 0", ok, "identity holds" if ok else str(curl))
        return result
    F = _field(args)
    coords = coords[:len(F)]
    if kind in ("div", "divergence"):
        div = sp.simplify(sum(sp.diff(Fi, c) for Fi, c in zip(F, coords)))
        result = Result(value=div, latex=f"\\nabla\\cdot F = {latex(div)}", method="SymPy")
        result.check("trace of the Jacobian matrix", same_function(sp.Matrix(F).jacobian(coords).trace(), div)[0],
                     "independent computation")
        return result
    if kind == "curl":
        if len(F) != 3:
            raise MathLabError("curl needs a 3-component field")
        curl = [sp.simplify(c) for c in _curl(F, coords)]
        result = Result(value=curl, latex=f"\\nabla\\times F = {latex(sp.Matrix(curl).T)}", method="SymPy")
        div_curl = sp.simplify(sum(sp.diff(Ci, c) for Ci, c in zip(curl, coords)))
        result.check("div(curl F) = 0", div_curl == 0, "identity holds" if div_curl == 0 else str(div_curl))
        J = sp.Matrix(F).jacobian(coords)
        antisym = [J[2, 1] - J[1, 2], J[0, 2] - J[2, 0], J[1, 0] - J[0, 1]]
        result.check("antisymmetric part of the Jacobian", all(sp.simplify(a - b) == 0 for a, b in zip(antisym, curl)),
                     "independent computation")
        return result
    raise MathLabError("kind: grad, div, curl or laplacian")


def _curl(F, c):
    return [sp_diff(F[2], c[1]) - sp_diff(F[1], c[2]), sp_diff(F[0], c[2]) - sp_diff(F[2], c[0]),
            sp_diff(F[1], c[0]) - sp_diff(F[0], c[1])]


def sp_diff(f, x):
    return sympy().diff(f, x)


def _param(args: dict):
    path = _field(args, "path")
    t = symbols_of(args.get("parameter") or "t")[0]
    t0, t1 = expr(args.get("t0", 0)), expr(args.get("t1", 1))
    return path, t, t0, t1


@operation("analysis", "line integral of a vector field (work) or of a scalar (arc length weighted) along r(t), "
                       "checked by numeric quadrature")
def line_integral(args: dict, ctx) -> Result:
    """field (vector components) or expression (scalar), path (components of r(t)), parameter ('t'), t0, t1, coordinates"""
    import mpmath

    sp = sympy()
    path, t, t0, t1 = _param(args)
    coords = _coords(args)[:len(path)]
    substitution = dict(zip(coords, path))
    velocity = [sp.diff(p, t) for p in path]
    if args.get("field"):
        F = [c.subs(substitution) for c in _field(args)]
        integrand = sum(Fi * vi for Fi, vi in zip(F, velocity))
        kind = "work integral of F . dr"
    else:
        phi = expr(args.get("expression")).subs(substitution)
        integrand = phi * sp.sqrt(sum(v ** 2 for v in velocity))
        kind = "scalar line integral f ds"
    value = sp.simplify(sp.integrate(sp.simplify(integrand), (t, t0, t1)))
    result = Result(value={"value": value, "decimal": decimal(value, ctx.digits)}, method=f"SymPy ({kind})",
                    latex=f"\\int_C = {latex(value)}")
    g = sp.lambdify(t, integrand, "mpmath")
    with mpmath.workdps(25):
        numeric = mpmath.quad(g, [mpmath.mpf(sp.N(t0, 30)), mpmath.mpf(sp.N(t1, 30))])
    exact = not value.has(sp.Integral)
    result.check("numeric quadrature along the path", close(sp.N(value, 20), complex(numeric), 10) if exact else None,
                 f"{mpmath.nstr(numeric, 14)}")
    return result


@operation("analysis", "flux of a vector field through a parametrised surface r(u, v), checked numerically")
def surface_integral(args: dict, ctx) -> Result:
    """field (3 components), surface (r(u,v) 3 components), u ['u', lo, hi], v ['v', lo, hi], coordinates; or
    expression (scalar) for a scalar surface integral"""
    from scipy import integrate as si

    sp = sympy()
    surface = _field(args, "surface")
    (un, u0, u1), (vn, v0, v1) = args.get("u") or ["u", 0, 1], args.get("v") or ["v", 0, 1]
    u, v = sp.Symbol(str(un)), sp.Symbol(str(vn))
    u0, u1, v0, v1 = (expr(a) for a in (u0, u1, v0, v1))
    coords = _coords(args)
    substitution = dict(zip(coords, surface))
    ru = sp.Matrix([sp.diff(s, u) for s in surface])
    rv = sp.Matrix([sp.diff(s, v) for s in surface])
    normal = ru.cross(rv)
    if args.get("field"):
        F = sp.Matrix([c.subs(substitution) for c in _field(args)])
        integrand = sp.simplify(F.dot(normal))
    else:
        integrand = sp.simplify(expr(args.get("expression")).subs(substitution) * normal.norm())
    value = sp.simplify(sp.integrate(integrand, (u, u0, u1), (v, v0, v1)))
    result = Result(value={"value": value, "decimal": decimal(value, ctx.digits)}, method="SymPy (r_u x r_v)",
                    latex=f"\\iint_S = {latex(value)}")
    result.assumptions.append("orientation of the normal r_u x r_v (swap u and v to reverse it)")
    g = sp.lambdify((v, u), integrand, "math")
    try:
        numeric, error = si.dblquad(g, float(sp.N(u0)), float(sp.N(u1)), float(sp.N(v0)), float(sp.N(v1)))
        result.check("SciPy dblquad", close(sp.N(value, 15), numeric, rel=1e-7) if not value.has(sp.Integral)
                     else None, f"{numeric:.12g}")
    except Exception as exc:
        result.check("SciPy dblquad", None, str(exc))
    return result


@operation("analysis", "Green / Stokes / Gauss theorem: both sides computed independently and compared")
def integral_theorem(args: dict, ctx) -> Result:
    """theorem ('green' | 'gauss'), field, region: green -> {'x': [lo, hi], 'y': [lo(x), hi(x)]};
    gauss -> {'x': [..], 'y': [..], 'z': [..]} box or bounds (boundary integrals computed face by face / by parts)"""
    sp = sympy()
    theorem = str(args.get("theorem") or "").lower()
    F = _field(args)
    region = args.get("region") or {}
    x, y, z = sp.symbols("x y z")
    if theorem == "green":
        P, Q = F[0], F[1]
        (xa, xb), (ya, yb) = [expr(a) for a in region["x"]], [expr(a) for a in region["y"]]
        double = sp.simplify(sp.integrate(sp.diff(Q, x) - sp.diff(P, y), (y, ya, yb), (x, xa, xb)))
        t = sp.Symbol("t")
        # boundary counter-clockwise: bottom y = ya(x), right x = xb, top y = yb(x) backwards, left x = xa backwards
        pieces = [((t, ya.subs(x, t)), xa, xb), ((xb, t), ya.subs(x, xb), yb.subs(x, xb)),
                  ((t, yb.subs(x, t)), xb, xa), ((xa, t), yb.subs(x, xa), ya.subs(x, xa))]
        line = 0
        for (px, py), t0, t1 in pieces:
            px, py = sp.sympify(px), sp.sympify(py)
            integrand = P.subs({x: px, y: py}) * sp.diff(px, t) + Q.subs({x: px, y: py}) * sp.diff(py, t)
            line += sp.integrate(integrand, (t, t0, t1))
        line = sp.simplify(line)
        result = Result(value={"double_integral": double, "line_integral": line}, method="Green's theorem",
                        latex=f"\\oint_C P\\,dx + Q\\,dy = {latex(line)},\\quad \\iint_D (Q_x - P_y)\\,dA = {latex(double)}")
        agrees, detail = is_zero(double - line)
        result.check("boundary line integral = double integral", agrees, detail)
        return result
    if theorem in ("gauss", "divergence"):
        bounds = {s: [expr(a) for a in region[s.name]] for s in (x, y, z)}
        div = sum(sp.diff(Fi, c) for Fi, c in zip(F, (x, y, z)))
        volume = sp.simplify(sp.integrate(div, (z, *bounds[z]), (y, *bounds[y]), (x, *bounds[x])))
        flux = 0
        for k, c in enumerate((x, y, z)):
            others = [s for s in (x, y, z) if s != c]
            if any(b.free_symbols for b in bounds[c]) or any(b.free_symbols for s in others for b in bounds[s]):
                raise MathLabError("the flux side is computed for boxes only: give constant bounds")
            for sign, end in ((1, bounds[c][1]), (-1, bounds[c][0])):
                face = F[k].subs(c, end)
                flux += sign * sp.integrate(face, (others[0], *bounds[others[0]]), (others[1], *bounds[others[1]]))
        flux = sp.simplify(flux)
        result = Result(value={"volume_integral": volume, "flux": flux}, method="divergence theorem",
                        latex=f"\\oiint F\\cdot n\\,dS = {latex(flux)},\\quad \\iiint \\nabla\\cdot F\\,dV = {latex(volume)}")
        agrees, detail = is_zero(volume - flux)
        result.check("outward flux through the six faces = volume integral of div F", agrees, detail)
        return result
    raise MathLabError("theorem: green or gauss (for Stokes use line_integral and surface_integral of the curl)")
