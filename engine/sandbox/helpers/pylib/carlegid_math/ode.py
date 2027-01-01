"""
Differential equations: ODEs in closed form (SymPy dsolve, checked by substitution with checkodesol and against a
numeric solution), numeric ODE systems (stiff or not: two different SciPy integrators compared), first-order PDEs
(pdsolve + checkpdesol), the 1D heat equation by Fourier series (checked by a finite-difference solution), equilibria
and their stability, bifurcations of one-dimensional flows, Lyapunov exponents of maps (chaos), and finite elements
for 1D boundary problems (own linear elements, or scikit-fem when installed, compared with the exact solution).
"""

from __future__ import annotations

import math

from carlegid_math import operation
from carlegid_math.core import MathLabError, Result, expr, given, latex, numbers, symbols_of, sympy


def _function_and_variable(args: dict):
    sp = sympy()
    name = str(args.get("function") or "y")
    x = sp.Symbol(str(args.get("variable") or "x"))
    f = sp.Function(name)
    return f, x


def _ode_text(text: str, f, x):
    """y'' + y = 0 / y(x)'' / Derivative(y(x), x) -> a SymPy equation in f(x)."""
    import re

    sp = sympy()
    name = f.__name__
    text = str(text)
    text = re.sub(rf"\b{name}\s*('+)", lambda m: f"Derivative({name}({x.name}), {x.name}, {len(m.group(1))})", text)
    text = re.sub(rf"\b{name}\s*\(\s*{x.name}\s*\)", f"{name}({x.name})", text)
    text = re.sub(rf"\b{name}\b(?!\s*\()", f"{name}({x.name})", text)
    text = text.replace(f"{name}({x.name})({x.name})", f"{name}({x.name})")
    from sympy.parsing.sympy_parser import parse_expr

    local = {name: f, x.name: x, "Derivative": sp.Derivative, "E": sp.E, "e": sp.E, "pi": sp.pi, "I": sp.I}
    sides = text.replace("^", "**").split("=")
    left = parse_expr(sides[0], local_dict=local)
    right = parse_expr(sides[1], local_dict=local) if len(sides) > 1 else 0
    return sp.Eq(left, right)


@operation("ode", "ODE in closed form with optional initial conditions: dsolve, solution substituted back "
                  "(checkodesol) and compared with a numeric solution when the problem is an IVP")
def ode_solve(args: dict, ctx) -> Result:
    """equation ("y'' + y = 0", "y' = x*y"), function ('y'), variable ('x'), initial ({"y(0)": 1, "y'(0)": 0}),
    hint (optional dsolve hint)"""
    import numpy as np
    from scipy.integrate import solve_ivp

    sp = sympy()
    f, x = _function_and_variable(args)
    equation = _ode_text(args.get("equation"), f, x)
    ics, conditions = {}, {}
    for key, value in (args.get("initial") or {}).items():
        key = str(key).replace(" ", "")
        order = key.count("'")
        point = expr(key[key.index("(") + 1:key.rindex(")")])
        target = f(x).diff(x, order).subs(x, point) if order else f(point)
        ics[target] = expr(value)
        conditions[order] = (point, expr(value))
    hint = args.get("hint") or "default"
    solution = sp.dsolve(equation, f(x), ics=ics or None, hint=hint)
    solutions = solution if isinstance(solution, list) else [solution]
    result = Result(value=[s.rhs if not ics else sp.simplify(s.rhs) for s in solutions], method="SymPy dsolve",
                    latex=" ; ".join(latex(s) for s in solutions))
    for s in solutions:
        ok, residual = sp.checkodesol(equation, s)
        result.check("solution substituted into the equation (checkodesol)", bool(ok),
                     "residual 0" if ok else f"residual {sp.sstr(residual)[:120]}")
    order = sp.ode_order(equation, f(x))
    points = {point for point, _value in conditions.values()}
    if (sorted(conditions) == list(range(order)) and len(points) == 1 and len(solutions) == 1
            and not solutions[0].rhs.free_symbols - {x}):
        highest = sp.solve(equation, f(x).diff(x, order))
        if highest:
            ys = sp.symbols(f"Y0:{order}")
            replacement = {f(x).diff(x, k): ys[k] for k in range(order - 1, 0, -1)}
            replacement[f(x)] = ys[0]
            rhs_highest = sp.lambdify((x, *ys), highest[0].subs(replacement), "numpy")
            x0 = float(next(iter(points)))
            starts = [float(conditions[k][1]) for k in range(order)]

            def rhs(t, y):
                return [*y[1:], rhs_highest(t, *y)]

            span = (x0, x0 + float(args.get("check_length") or 2))
            run = solve_ivp(rhs, span, starts, method="DOP853", rtol=1e-11, atol=1e-12, dense_output=True)
            g = sp.lambdify(x, solutions[0].rhs, "numpy")
            grid = np.linspace(*span, 7)
            exact = np.array([complex(g(t)).real for t in grid])
            worst = float(np.max(np.abs(run.sol(grid)[0] - exact)))
            result.check(f"numeric solution of the IVP (SciPy DOP853) on [{span[0]:g}, {span[1]:g}]",
                         worst < 1e-6 * max(1.0, float(np.max(np.abs(exact)))), f"max difference {worst:.1e}")
    if not ics:
        result.notes.append("general solution: C1, C2... are arbitrary constants")
    return result


@operation("ode", "numeric ODE system y' = f(t, y) (stiff or not): two integrators (Radau / LSODA vs DOP853 / RK45) "
                  "compared; values at chosen times")
def ode_numeric(args: dict, ctx) -> Result:
    """equations (right-hand sides, list), variables (names of y), t ('t'), t_span [t0, t1], initial (list),
    stiff (true / false), times (optional list of output times)"""
    import numpy as np
    from scipy.integrate import solve_ivp

    sp = sympy()
    names = symbols_of(args.get("variables"))
    t = sp.Symbol(str(args.get("t") or "t"))
    rhs_exprs = [expr(e, [n.name for n in names] + [t.name]) for e in (args.get("equations") or [])]
    if len(rhs_exprs) != len(names) or not names:
        raise MathLabError("one right-hand side per variable")
    f = sp.lambdify((t, *names), rhs_exprs, "numpy")
    t0, t1 = numbers(args.get("t_span") or [0, 10], "t_span")
    y0 = numbers(args.get("initial"), "initial")
    stiff = bool(args.get("stiff"))
    times = numbers(args["times"], "times") if args.get("times") else list(np.linspace(t0, t1, 11))
    first, second = ("Radau", "LSODA") if stiff else ("DOP853", "RK45")
    runs = {}
    for method in (first, second):
        runs[method] = solve_ivp(lambda tt, y: f(tt, *y), (t0, t1), y0, method=method, t_eval=times, rtol=1e-10,
                                 atol=1e-12)
        if not runs[method].success:
            raise MathLabError(f"{method} failed: {runs[method].message}")
    values = runs[first].y
    result = Result(value={"times": times, **{n.name: values[i].tolist() for i, n in enumerate(names)}},
                    method=f"SciPy solve_ivp {first} (rtol 1e-10)")
    difference = float(np.max(np.abs(runs[first].y - runs[second].y)))
    scale = max(1.0, float(np.max(np.abs(values))))
    result.check(f"second integrator ({second})", difference < 1e-5 * scale, f"max difference {difference:.1e}")
    if not stiff and runs[first].nfev > 50000:
        result.notes.append("many function evaluations: the system may be stiff (retry with stiff = true)")
    return result


@operation("ode", "first-order PDE solved with SymPy pdsolve, the solution substituted back (checkpdesol)")
def pde_solve(args: dict, ctx) -> Result:
    """equation in u(x, y) using Derivative(u(x, y), x) or u_x / u_y shorthands"""
    sp = sympy()
    x, y = sp.symbols("x y")
    u = sp.Function(str(args.get("function") or "u"))
    text = str(args.get("equation")).replace("u_x", "Derivative(u(x, y), x)").replace("u_y", "Derivative(u(x, y), y)")
    from sympy.parsing.sympy_parser import parse_expr

    local = {"u": u, "x": x, "y": y, "Derivative": sp.Derivative, "E": sp.E, "e": sp.E}
    sides = text.replace("^", "**").split("=")
    equation = sp.Eq(parse_expr(sides[0], local_dict=local), parse_expr(sides[1], local_dict=local)
                     if len(sides) > 1 else 0)
    solution = sp.pdsolve(equation)
    result = Result(value=solution.rhs, latex=latex(solution), method="SymPy pdsolve (characteristics)")
    ok, residual = sp.checkpdesol(equation, solution)
    result.check("solution substituted into the PDE (checkpdesol)", bool(ok), "residual 0" if ok else str(residual))
    result.notes.append("F is an arbitrary differentiable function")
    return result


@operation("ode", "1D heat equation u_t = k u_xx on [0, L], u = 0 at both ends, u(x, 0) = f(x): Fourier sine "
                  "series, checked against a finite-difference (method of lines) solution")
def heat_equation(args: dict, ctx) -> Result:
    """initial (f(x)), L (default 1), k (diffusivity, default 1), terms (default 30), time (output time, default 0.1)"""
    import numpy as np
    from scipy.integrate import solve_ivp

    sp = sympy()
    x, t = sp.symbols("x t", real=True)
    f = expr(args.get("initial") or "sin(pi*x)").subs(sp.Symbol("x"), x)
    L = float(args.get("L") or 1)
    k = float(args.get("k") or 1)
    terms = int(args.get("terms") or 30)
    when = float(given(args, "time", 0.1))
    if when < 0 or L <= 0 or k <= 0:
        raise MathLabError("the heat equation runs forward: time >= 0, L > 0, diffusivity k > 0")
    Ls = sp.nsimplify(L)
    coefficients = []
    for n in range(1, terms + 1):
        b = sp.integrate(f * sp.sin(n * sp.pi * x / Ls), (x, 0, Ls)) * 2 / Ls
        coefficients.append(sp.simplify(b))
    series = sum(b * sp.sin(n * sp.pi * x / Ls) * sp.exp(-k * (n * sp.pi / Ls) ** 2 * t)
                 for n, b in enumerate(coefficients, 1))
    grid = np.linspace(0, L, 101)
    g = sp.lambdify((x, t), series, "numpy")
    analytic = np.array([float(g(xx, when)) for xx in grid])
    result = Result(value={"coefficients_b_n": coefficients[:10], "u_at_time": when,
                           "u_samples": dict(zip([round(v, 3) for v in grid[::10]], analytic[::10].tolist()))},
                    method=f"separation of variables, Fourier sine series ({terms} terms)",
                    latex="u(x,t) = \\sum_n b_n \\sin(n\\pi x/L) e^{-k (n\\pi/L)^2 t}")
    h = grid[1] - grid[0]
    u0 = np.array([float(sp.N(f.subs(x, v))) for v in grid])
    u0[0] = u0[-1] = 0.0

    def rhs(_t, u):
        du = np.zeros_like(u)
        du[1:-1] = k * (u[2:] - 2 * u[1:-1] + u[:-2]) / (h * h)
        return du

    if when > 0:
        numeric = solve_ivp(rhs, (0, when), u0, method="BDF", t_eval=[when], rtol=1e-8, atol=1e-10).y[:, -1]
    else:                                       # t = 0: the series is compared with the initial profile itself
        numeric = u0
    error = float(np.max(np.abs(numeric - analytic)))
    result.check("finite differences in x + BDF in time (101 points)", error < 5e-3 * max(1.0, float(np.max(np.abs(u0)))),
                 f"max difference {error:.1e} (discretisation error O(h^2))")
    return result


@operation("ode", "equilibria of an autonomous system x' = f(x): Jacobian, eigenvalues, type (node, saddle, focus, "
                  "centre) and stability; checked by NumPy eigenvalues and a short simulation")
def equilibria(args: dict, ctx) -> Result:
    """equations (right-hand sides), variables, parameters (optional values {name: value})"""
    import numpy as np
    from scipy.integrate import solve_ivp

    sp = sympy()
    names = symbols_of(args.get("variables"))
    exprs = [expr(e, [n.name for n in names]) for e in (args.get("equations") or [])]
    values = {sp.Symbol(k): expr(v) for k, v in (args.get("parameters") or {}).items()}
    exprs = [e.subs(values) for e in exprs]
    if len(exprs) != len(names):
        raise MathLabError("one right-hand side per variable")
    points = sp.solve(exprs, names, dict=True)
    J = sp.Matrix(exprs).jacobian(names)
    rows = []
    result = Result(method="linearisation (Hartman-Grobman)")
    f = sp.lambdify(names, exprs, "numpy")
    for point in points:
        if any(not v.is_real for v in point.values() if v.is_number):
            continue
        Jp = J.subs(point)
        eigen = [complex(sp.N(v)) for v, m in Jp.eigenvals().items() for _ in range(m)]
        real = [e.real for e in eigen]
        if all(abs(e.real) < 1e-12 for e in eigen) and any(abs(e.imag) > 0 for e in eigen):
            kind, stable = "centre (linearisation inconclusive for the nonlinear system)", None
        elif any(r > 1e-12 for r in real) and any(r < -1e-12 for r in real):
            kind, stable = "saddle", False
        elif all(r < -1e-12 for r in real):
            kind, stable = ("stable focus (spiral)" if any(abs(e.imag) > 1e-12 for e in eigen) else "stable node"), True
        elif all(r > 1e-12 for r in real):
            kind, stable = ("unstable focus (spiral)" if any(abs(e.imag) > 1e-12 for e in eigen) else "unstable node"), False
        else:
            kind, stable = "non-hyperbolic (zero eigenvalue): linearisation inconclusive", None
        rows.append({"point": point, "jacobian": Jp, "eigenvalues": [f"{e.real:.10g}{e.imag:+.10g}i" for e in eigen],
                     "type": kind, "asymptotically_stable": stable})
        Jn = np.array(Jp.evalf().tolist(), dtype=float)
        numeric = np.linalg.eigvals(Jn)
        result.check(f"NumPy eigenvalues at {sp.sstr(point)}", all(min(abs(n - e) for n in numeric) < 1e-8 for e in eigen),
                     "same eigenvalues")
        if stable is not None:
            start = np.array([float(sp.N(point[n])) for n in names]) + 1e-3
            run = solve_ivp(lambda _t, y: f(*y), (0, 20), start, rtol=1e-9, atol=1e-12)
            distance = float(np.linalg.norm(run.y[:, -1] - (start - 1e-3)))
            converges = distance < 1e-3 * math.sqrt(len(names))
            result.check(f"trajectory from a nearby point {'approaches' if stable else 'leaves'} {sp.sstr(point)}",
                         converges == stable, f"distance after t = 20: {distance:.1e}")
    result.value = {"jacobian": J, "equilibria": rows}
    return result


@operation("ode", "bifurcations of a 1D flow x' = f(x, r): fixed-point branches, their stability, bifurcation points "
                  "(f = f_x = 0); checked by a numeric scan of the parameter")
def bifurcation(args: dict, ctx) -> Result:
    """expression (f(x, r)), variable ('x'), parameter ('r'), r_range [lo, hi]"""
    import numpy as np

    sp = sympy()
    x = sp.Symbol(str(args.get("variable") or "x"), real=True)
    r = sp.Symbol(str(args.get("parameter") or "r"), real=True)
    f = expr(args.get("expression")).subs({sp.Symbol(x.name): x, sp.Symbol(r.name): r})
    branches = sp.solve(f, x)
    fx = sp.diff(f, x)
    critical = sp.solve([f, fx], [x, r], dict=True)
    data = {"branches": [{"x*(r)": b, "stability_condition (f_x < 0)": sp.simplify(fx.subs(x, b))} for b in branches],
            "bifurcation_points": critical}
    result = Result(value=data, method="SymPy (solve f = 0 and f = f_x = 0)")
    lo, hi = numbers(args.get("r_range") or [-2, 2], "r_range")
    changes = []
    previous = None
    for value in np.linspace(lo, hi, 401):
        g = sp.lambdify(x, f.subs(r, value), "numpy")
        grid = np.linspace(-10, 10, 4001)
        with np.errstate(all="ignore"):
            signs = np.sign(g(grid))
        roots = int(np.sum(signs[:-1] * signs[1:] < 0) + np.sum(signs == 0))
        if previous is not None and roots != previous:
            changes.append(round(float(value), 3))
        previous = roots
    data["numeric_changes_of_the_number_of_fixed_points"] = changes
    expected = sorted(float(sp.N(c[r])) for c in critical if c[r].is_real and lo <= float(sp.N(c[r])) <= hi)
    agrees = all(any(abs(c - e) < (hi - lo) / 100 for c in changes) for e in expected) if expected else None
    result.check("numeric scan: the number of fixed points changes at the bifurcation values", agrees,
                 f"changes near r = {changes[:8]}")
    return result


@operation("ode", "Lyapunov exponent of a 1D map x -> g(x) (e.g. logistic r x (1 - x)): average of log|g'| and, "
                  "independently, the divergence of two nearby orbits")
def lyapunov(args: dict, ctx) -> Result:
    """map (g(x)), x0 (default 0.2), iterations (default 20000), transient (default 1000)"""
    import mpmath

    sp = sympy()
    x = sp.Symbol("x")
    g = expr(args.get("map") or "3.9*x*(1-x)")
    gf = sp.lambdify(x, g, "math")
    dg = sp.lambdify(x, sp.diff(g, x), "math")
    x0 = float(given(args, "x0", 0.2))
    n = int(args.get("iterations") or 20000)
    transient = int(args.get("transient") or 1000)
    value = x0
    for _ in range(transient):
        value = gf(value)
    total, start = 0.0, value
    for _ in range(n):
        total += math.log(max(abs(dg(value)), 1e-300))
        value = gf(value)
    exponent = total / n
    result = Result(value={"lyapunov_exponent": exponent, "chaotic": exponent > 0}, method="average of log|g'(x_n)|")
    with mpmath.workdps(40):
        h = sp.lambdify(x, g, "mpmath")
        a, d0, acc, steps = mpmath.mpf(start), mpmath.mpf("1e-12"), mpmath.mpf(0), 0
        b = a + d0
        for _ in range(min(n, 5000)):
            a, b = h(a), h(b)
            d = abs(b - a)
            if d == 0:
                b = a + d0
                continue
            acc += mpmath.log(d / d0)
            b = a + (b - a) * d0 / d          # renormalise (Benettin)
            steps += 1
        second = float(acc / steps) if steps else float("nan")
    result.check("divergence of two nearby orbits (Benettin, renormalised, 40 digits)",
                 abs(second - exponent) < 0.05 * max(1.0, abs(exponent)) + 0.02, f"{second:.4f}")
    return result


@operation("ode", "finite elements for -u'' = f on [a, b] with Dirichlet ends: linear elements, compared with the "
                  "exact solution and refined to show the convergence")
def fem_1d(args: dict, ctx) -> Result:
    """f (source of -u'' = f, default 1), a, b (interval, default 0, 1), ua, ub (boundary values, default 0), elements (default 64)"""
    import numpy as np

    sp = sympy()
    x = sp.Symbol("x")
    f = expr(args.get("f") or 1)
    a, b = float(args.get("a") or 0), float(args.get("b") if args.get("b") is not None else 1)
    ua, ub = float(args.get("ua") or 0), float(args.get("ub") or 0)
    elements = int(args.get("elements") or 64)
    ff = sp.lambdify(x, f, "numpy")

    def solve(m):
        nodes = np.linspace(a, b, m + 1)
        h = np.diff(nodes)
        K = np.zeros((m + 1, m + 1))
        F = np.zeros(m + 1)
        gauss = [(-1 / math.sqrt(3), 1.0), (1 / math.sqrt(3), 1.0)]
        for e in range(m):
            k = np.array([[1, -1], [-1, 1]]) / h[e]
            K[e:e + 2, e:e + 2] += k
            for s, w in gauss:
                xi = (nodes[e] + nodes[e + 1]) / 2 + s * h[e] / 2
                phi = np.array([(1 - s) / 2, (1 + s) / 2])
                F[e:e + 2] += w * float(np.real(ff(xi))) * phi * h[e] / 2
        u = np.zeros(m + 1)
        u[0], u[-1] = ua, ub
        inner = slice(1, m)
        rhs = F[inner] - K[inner, 0] * ua - K[inner, -1] * ub
        u[inner] = np.linalg.solve(K[inner, inner], rhs)
        return nodes, u

    library = "own linear elements"
    try:
        import skfem  # noqa: F401
        library = "own linear elements (scikit-fem is installed: use it through run_python for 2D / 3D meshes)"
    except ImportError:
        pass
    nodes, u = solve(elements)
    y = sp.Function("y")
    exact = sp.dsolve(sp.Eq(-y(x).diff(x, 2), f), y(x), ics={y(sp.nsimplify(a)): sp.nsimplify(ua),
                                                               y(sp.nsimplify(b)): sp.nsimplify(ub)}).rhs
    ef = sp.lambdify(x, exact, "numpy")
    error = float(np.max(np.abs(u - np.real(ef(nodes)))))
    nodes2, u2 = solve(elements * 2)
    error2 = float(np.max(np.abs(u2 - np.real(ef(nodes2)))))
    result = Result(value={"exact_solution": exact, "nodes": nodes[::max(1, elements // 8)].tolist(),
                           "u": u[::max(1, elements // 8)].tolist(), "max_error": error},
                    method=f"Galerkin FEM, {library}, {elements} elements")
    result.check("max nodal error against the exact solution (SymPy dsolve)", error < 1e-3 * max(1.0, float(np.max(np.abs(u)))),
                 f"{error:.2e}")
    result.notes.append(f"refined to {elements * 2} elements: error {error2:.2e} (linear elements: O(h^2) in general)")
    return result

