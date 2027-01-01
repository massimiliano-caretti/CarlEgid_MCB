"""
Numerical analysis — and WHY a method works or fails: root finding with the iteration table and the observed order
of convergence (bisection, Newton, secant, fixed point), interpolation (Lagrange / Newton divided differences,
cubic splines), quadrature rules with their error (trapezoid, Simpson, Gauss-Legendre, Romberg), rounding errors
(the same formula in double precision and in 50 digits: cancellation, condition number of the problem) and ODE step
methods (Euler, Heun, RK4) with the observed order.

Checks: roots against SciPy's brentq / mpmath, interpolants through every node and against SymPy's interpolating
polynomial, quadrature against mpmath at high precision, observed orders against the theoretical ones.
"""

from __future__ import annotations

import math

from carlegid_math import operation
from carlegid_math.core import MathLabError, Result, expr, given, numbers, sympy


MAX_ROMBERG_LEVELS = 24


def _function(args: dict, key: str = "expression"):
    sp = sympy()
    x = sp.Symbol(str(args.get("variable") or "x"))
    f = expr(args.get(key), [x.name])
    return x, f, sp.lambdify(x, f, "math")


def _orders(errors: list[float]) -> list[float]:
    """Observed orders p from e_{k+1} ~ C e_k^p."""
    out = []
    for e0, e1, e2 in zip(errors, errors[1:], errors[2:]):
        if min(e0, e1, e2) > 0 and e0 != e1:
            try:
                out.append(math.log(e2 / e1) / math.log(e1 / e0))
            except (ValueError, ZeroDivisionError):
                continue
    return out


@operation("numerics", "root finding step by step (bisection, Newton, secant, fixed point): iteration table, "
                       "observed order of convergence, why it converges or fails; checked by brentq / mpmath")
def root_finding(args: dict, ctx) -> Result:
    """expression (f(x) = 0; for fixed_point: g(x) in x = g(x)), method, a and b (bracket, bisection), x0 (and x1 for
    the secant), tolerance (default 1e-12), max_iterations (default 60)"""
    import mpmath
    from scipy.optimize import brentq

    sp = sympy()
    method = str(args.get("method") or "newton")
    x, f, F = _function(args)
    tol = float(args.get("tolerance") or 1e-12)
    limit = int(args.get("max_iterations") or 60)
    rows, root = [], None
    result = Result(method=method)
    try:
        if method == "bisection":
            a, b = float(args["a"]), float(args["b"])
            if F(a) * F(b) > 0:
                raise MathLabError("bisection needs f(a) and f(b) of opposite signs")
            for k in range(limit):
                m = (a + b) / 2
                rows.append({"k": k, "a": a, "b": b, "m": m, "f(m)": F(m)})
                if F(a) * F(m) <= 0:
                    b = m
                else:
                    a = m
                if b - a < tol:
                    break
            root = (a + b) / 2
            result.notes.append("bisection always converges on a sign change, linearly: the error halves each step")
        elif method == "newton":
            d = sp.lambdify(x, sp.diff(f, x), "math")
            xk = float(given(args, "x0", 1))
            for k in range(limit):
                fx, dx = F(xk), d(xk)
                rows.append({"k": k, "x": xk, "f(x)": fx, "f'(x)": dx})
                if dx == 0:
                    result.notes.append("f'(x) = 0: Newton's step is undefined (horizontal tangent): FAILS here")
                    break
                step = fx / dx
                xk -= step
                if abs(step) < tol:
                    rows.append({"k": k + 1, "x": xk, "f(x)": F(xk)})
                    break
            root = xk
            multiplicity = 1
            while multiplicity < 6 and abs(float(sp.N(sp.diff(f, x, multiplicity).subs(x, root)))) < 1e-6:
                multiplicity += 1
            if multiplicity > 1:
                result.notes.append(f"root of multiplicity {multiplicity}: Newton is only linear here (order 1)")
            else:
                result.notes.append("simple root: Newton converges quadratically once close enough")
        elif method == "secant":
            x0, x1 = float(given(args, "x0", 0)), float(given(args, "x1", 1))
            for k in range(limit):
                f0, f1 = F(x0), F(x1)
                rows.append({"k": k, "x": x1, "f(x)": f1})
                if f1 == f0:
                    break
                x0, x1 = x1, x1 - f1 * (x1 - x0) / (f1 - f0)
                if abs(x1 - x0) < tol:
                    break
            root = x1
            result.notes.append("secant: superlinear, order (1 + sqrt 5) / 2 ~ 1.618 for a simple root")
        elif method == "fixed_point":
            xk = float(given(args, "x0", 0))
            d = sp.lambdify(x, sp.diff(f, x), "math")
            for k in range(limit):
                nxt = F(xk)
                rows.append({"k": k, "x": xk, "g(x)": nxt})
                if abs(nxt - xk) < tol:
                    xk = nxt
                    break
                xk = nxt
            root = xk
            slope = abs(d(root))
            result.notes.append(f"|g'(x*)| = {slope:.4g}: " + ("< 1, a contraction: converges (linearly, rate "
                                                                 f"{slope:.3g})" if slope < 1 else
                                                                 ">= 1: the iteration does not converge here"))
        else:
            raise MathLabError("method: bisection, newton, secant or fixed_point")
    except (OverflowError, ZeroDivisionError, ValueError) as exc:
        result.notes.append(f"the iteration broke down: {exc}")
    target = f - x if method == "fixed_point" else f
    G = sp.lambdify(x, target, "math")
    errors = []
    reference = None
    if root is not None and math.isfinite(root):
        try:
            with mpmath.workdps(40):
                reference = float(mpmath.findroot(sp.lambdify(x, target, "mpmath"), root))
        except (ValueError, ZeroDivisionError, TypeError):
            reference = None
        values = [r.get("m", r.get("x")) for r in rows]
        if reference is not None:
            errors = [abs(v - reference) for v in values if v is not None]
    result.value = {"root": root, "iterations": len(rows), "table": rows[:40],
                    "observed_orders": [round(p, 3) for p in _orders(errors)][-4:]}
    if reference is not None:
        result.check("mpmath findroot at 40 digits from the final value", abs(reference - root) < 1e-8 * max(1, abs(root)),
                     f"{reference:.15g}")
        try:
            a, b = reference - 1e-3, reference + 1e-3
            if G(a) * G(b) < 0:
                other = brentq(G, a, b, xtol=1e-15)
                result.check("SciPy brentq on a bracket around the root", abs(other - root) < 1e-8 * max(1, abs(root)),
                             f"{other:.15g}")
        except ValueError:
            pass
    else:
        result.check("independent root", None, "no root found to compare")
    return result


@operation("numerics", "interpolation through data points: Lagrange / Newton polynomial (divided differences) or "
                       "natural cubic spline, value at a point; checked through every node and against SymPy")
def interpolation(args: dict, ctx) -> Result:
    """x (nodes), y (values), kind ('polynomial' | 'spline'), at (optional point)"""
    import numpy as np
    from scipy.interpolate import CubicSpline

    sp = sympy()
    xs, ys = numbers(args.get("x"), "x"), numbers(args.get("y"), "y")
    if len(xs) != len(ys) or len(set(xs)) != len(xs):
        raise MathLabError("distinct nodes x, one value y each")
    kind = str(args.get("kind") or "polynomial")
    t = sp.Symbol("x")
    result = Result()
    if kind == "polynomial":
        n = len(xs)
        table = [list(map(sp.nsimplify, ys))]
        nodes = list(map(sp.nsimplify, xs))
        for level in range(1, n):
            previous = table[-1]
            table.append([(previous[i + 1] - previous[i]) / (nodes[i + level] - nodes[i]) for i in range(n - level)])
        coefficients = [column[0] for column in table]
        newton = sum(c * sp.prod([t - nodes[j] for j in range(k)]) for k, c in enumerate(coefficients))
        poly = sp.expand(newton)
        result.value = {"polynomial": poly, "newton_coefficients": coefficients}
        result.method = "Newton divided differences"
        result.check("SymPy interpolating polynomial (Lagrange)", sp.expand(sp.interpolate(list(zip(nodes, map(
            sp.nsimplify, ys))), t) - poly) == 0, "same polynomial")
        function = sp.lambdify(t, poly, "math")
        if n > 8:
            result.notes.append("high-degree interpolation on equally spaced nodes oscillates (Runge): prefer a spline")
    elif kind == "spline":
        spline = CubicSpline(xs, ys, bc_type="natural")
        result.value = {"pieces": [{"interval": [xs[i], xs[i + 1]], "coefficients_c3_c2_c1_c0":
                                    spline.c[:, i].tolist()} for i in range(len(xs) - 1)]}
        result.method = "natural cubic spline (SciPy)"
        function = spline
        second = spline(np.array(xs[1:-1]), 2)
        left = [float(spline.c[0, i] * 6 * (xs[i + 1] - xs[i]) + spline.c[1, i] * 2) for i in range(len(xs) - 2)]
        result.check("second derivative continuous at the inner nodes", bool(np.allclose(second, left, atol=1e-8)),
                     "C2 spline")
    else:
        raise MathLabError("kind: polynomial or spline")
    result.check("passes through every node", all(abs(float(function(a)) - b) < 1e-9 * max(1, abs(b))
                                                 for a, b in zip(xs, ys)), f"{len(xs)} nodes")
    if args.get("at") is not None:
        result.value["value_at"] = float(function(float(args["at"])))
    return result


@operation("numerics", "numerical integration rules (trapezoid, Simpson, Gauss-Legendre, Romberg) with the error "
                       "against a 30-digit reference and the observed order when the step is halved")
def quadrature(args: dict, ctx) -> Result:
    """expression, a, b, rule ('trapezoid' | 'simpson' | 'gauss' | 'romberg'), n (subintervals / points, default 8)"""
    import mpmath
    import numpy as np

    sp = sympy()
    x, f, F = _function(args)
    a, b = float(sp.N(expr(args.get("a")))), float(sp.N(expr(args.get("b"))))
    rule = str(args.get("rule") or "simpson")
    n = int(args.get("n") or 8)
    if n < 1 or (rule == "romberg" and n > MAX_ROMBERG_LEVELS):
        raise MathLabError(f"n: at least 1 (Romberg: levels, at most {MAX_ROMBERG_LEVELS}: level k evaluates f "
                           "2^k times)")

    def apply(m: int) -> float:
        if rule == "trapezoid":
            h = (b - a) / m
            return h * (F(a) / 2 + sum(F(a + k * h) for k in range(1, m)) + F(b) / 2)
        if rule == "simpson":
            m += m % 2
            h = (b - a) / m
            return h / 3 * (F(a) + F(b) + sum((4 if k % 2 else 2) * F(a + k * h) for k in range(1, m)))
        if rule == "gauss":
            nodes, weights = np.polynomial.legendre.leggauss(m)
            return float((b - a) / 2 * sum(w * F((b - a) / 2 * t + (a + b) / 2) for t, w in zip(nodes, weights)))
        if rule == "romberg":
            R = [[apply_trap(1)]]
            for i in range(1, m):
                R.append([apply_trap(2 ** i)])
                for j in range(1, i + 1):
                    R[i].append(R[i][j - 1] + (R[i][j - 1] - R[i - 1][j - 1]) / (4 ** j - 1))
            return R[-1][-1]
        raise MathLabError("rule: trapezoid, simpson, gauss or romberg")

    def apply_trap(m: int) -> float:
        h = (b - a) / m
        return h * (F(a) / 2 + sum(F(a + k * h) for k in range(1, m)) + F(b) / 2)

    value = apply(n)
    with mpmath.workdps(30):
        reference = float(mpmath.quad(sp.lambdify(x, f, "mpmath"), [a, b]))
    error = abs(value - reference)
    data = {"value": value, "reference_30_digits": reference, "error": error}
    result = Result(value=data, method=f"{rule} rule, n = {n}")
    if rule in ("trapezoid", "simpson"):
        error2 = abs(apply(2 * n) - reference)
        observed = math.log2(error / error2) if error2 > 0 and error > 0 else float("nan")
        data["observed_order"] = observed
        expected = 2 if rule == "trapezoid" else 4
        result.check(f"observed order ~ {expected} when the step is halved (smooth integrand)",
                     abs(observed - expected) < 0.5 if math.isfinite(observed) else None, f"{observed:.3f}")
    result.check("mpmath tanh-sinh quadrature at 30 digits (reference)", error < 1e-2 * max(1, abs(reference)),
                 f"error {error:.2e}")
    return result


@operation("numerics", "rounding errors: a formula evaluated in double precision and with 50 digits, the relative "
                       "error, the digits lost and the condition number of the problem")
def rounding(args: dict, ctx) -> Result:
    """expression, values ({x: '1e-8'}), alternative (optional mathematically equal formula, e.g. a stable rewrite)"""
    import mpmath

    sp = sympy()
    names = list((args.get("values") or {}).keys())
    f = expr(args.get("expression"), names)
    symbols = [sp.Symbol(n) for n in names]
    point = {sp.Symbol(k): v for k, v in (args.get("values") or {}).items()}
    double = sp.lambdify(symbols, f, "math")(*[float(v) for v in point.values()])
    with mpmath.workdps(50):
        exact = sp.lambdify(symbols, f, "mpmath")(*[mpmath.mpf(str(v)) for v in point.values()])
        relative = abs((double - exact) / exact) if exact != 0 else abs(double - exact)
        cond = None
        if len(symbols) == 1:
            derivative = sp.lambdify(symbols, sp.diff(f, symbols[0]), "mpmath")(mpmath.mpf(str(next(iter(point.values())))))
            xv = mpmath.mpf(str(next(iter(point.values()))))
            cond = abs(xv * derivative / exact) if exact != 0 else mpmath.inf
    correct = min(16.0, max(0.0, -math.log10(float(relative)))) if relative else 16.0
    data = {"double_precision": double, "fifty_digits": mpmath.nstr(exact, 25), "relative_error": float(relative),
            "correct_digits_in_double": round(correct, 1), "digits_lost": round(16.0 - correct, 1)}
    if cond is not None:
        data["condition_number"] = float(cond)
    result = Result(value=data, method="IEEE 754 double vs mpmath 50 digits")
    if args.get("alternative"):
        g = expr(args["alternative"], names)
        alternative = sp.lambdify(symbols, g, "math")(*[float(v) for v in point.values()])
        data["alternative_double"] = alternative
        data["alternative_relative_error"] = float(abs((alternative - exact) / exact)) if exact != 0 else None
        same = sp.simplify(f - g) == 0
        result.check("the two formulas are mathematically equal (SymPy)", same, "so only rounding differs")
    else:
        with mpmath.workdps(80):
            again = sp.lambdify(symbols, f, "mpmath")(*[mpmath.mpf(str(v)) for v in point.values()])
            stable = abs(again - exact) <= mpmath.mpf(10) ** -30 * max(1, abs(again))
        result.check("the 50-digit reference recomputed with 80 digits", bool(stable), "the reference is stable")
    if relative and relative > 1e-8:
        result.notes.append("large relative error in double precision: catastrophic cancellation or an "
                            "ill-conditioned problem (see condition_number); rewrite the formula or use more digits")
    return result


@operation("numerics", "ODE step methods (Euler, Heun, RK4) on y' = f(t, y): error at the end against the exact or a "
                       "reference solution, observed order when the step is halved")
def ode_methods(args: dict, ctx) -> Result:
    """expression (f(t, y)), t0, y0, t1, steps (default 20), method ('euler' | 'heun' | 'rk4' | 'all')"""
    from scipy.integrate import solve_ivp

    sp = sympy()
    t, y = sp.symbols("t y")
    f = sp.lambdify((t, y), expr(args.get("expression"), ["t", "y"]), "math")
    t0, y0, t1 = float(given(args, "t0", 0)), float(given(args, "y0", 1)), float(given(args, "t1", 1))
    steps = int(args.get("steps") or 20)
    reference = float(solve_ivp(lambda tt, yy: [f(tt, yy[0])], (t0, t1), [y0], method="DOP853", rtol=1e-13,
                                atol=1e-14).y[0, -1])

    def run(method: str, m: int) -> float:
        h, tt, yy = (t1 - t0) / m, t0, y0
        for _ in range(m):
            if method == "euler":
                yy += h * f(tt, yy)
            elif method == "heun":
                k1 = f(tt, yy)
                k2 = f(tt + h, yy + h * k1)
                yy += h / 2 * (k1 + k2)
            else:
                k1 = f(tt, yy)
                k2 = f(tt + h / 2, yy + h / 2 * k1)
                k3 = f(tt + h / 2, yy + h / 2 * k2)
                k4 = f(tt + h, yy + h * k3)
                yy += h / 6 * (k1 + 2 * k2 + 2 * k3 + k4)
            tt += h
        return yy

    chosen = str(args.get("method") or "all")
    expected = {"euler": 1, "heun": 2, "rk4": 4}
    if chosen != "all" and chosen not in expected:      # any other name silently ran RK4
        raise MathLabError("method: euler, heun, rk4 or all")
    methods = list(expected) if chosen == "all" else [chosen]
    data = {"reference": reference}
    result = Result(value=data, method="explicit one-step methods")
    for method in methods:
        e1, e2 = abs(run(method, steps) - reference), abs(run(method, 2 * steps) - reference)
        order = math.log2(e1 / e2) if e2 > 0 and e1 > 0 else float("nan")
        data[method] = {"value": run(method, steps), "error": e1, "observed_order": order}
        result.check(f"{method}: observed order ~ {expected[method]}", abs(order - expected[method]) < 0.4
                     if math.isfinite(order) and e2 > 1e-13 else None, f"{order:.3f}")
    result.notes.append("reference: SciPy DOP853 with rtol 1e-13; global error of a method of order p ~ C h^p")
    return result
