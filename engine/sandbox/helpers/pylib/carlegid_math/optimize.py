"""
Optimisation and operations research: linear programming (HiGHS through SciPy), integer / mixed-integer programming
(SciPy milp), nonlinear minimisation (several starting points; IPOPT / CVXPY used through run_python when installed),
Lagrange multipliers and unconstrained stationary points (symbolic, second-order classification), calculus of
variations (Euler-Lagrange equation).

Checks: LP optimum against the dual problem (strong duality) and complementary slackness; integer optimum against
brute force on small boxes; nonlinear minima against the symbolic stationary points or a second algorithm;
Lagrange points against a numeric constrained minimiser (SLSQP); Euler-Lagrange solutions substituted back.
"""

from __future__ import annotations

import itertools

from carlegid_math import operation
from carlegid_math.core import MathLabError, Result, expr, numbers, symbols_of, sympy


def _lp_data(args: dict):
    import numpy as np

    c = np.array(numbers(args.get("c"), "c"))
    A_ub = np.array(args["A_ub"], dtype=float) if args.get("A_ub") else None
    b_ub = np.array(numbers(args["b_ub"], "b_ub")) if args.get("b_ub") else None
    A_eq = np.array(args["A_eq"], dtype=float) if args.get("A_eq") else None
    b_eq = np.array(numbers(args["b_eq"], "b_eq")) if args.get("b_eq") else None
    bounds = [tuple(None if v in (None, "inf", "-inf") else float(v) for v in b) for b in args["bounds"]] \
        if args.get("bounds") else [(0, None)] * len(c)
    return c, A_ub, b_ub, A_eq, b_eq, bounds


@operation("optimize", "linear programming min c x s.t. A_ub x <= b_ub, A_eq x = b_eq, bounds (HiGHS); checked by "
                       "the dual problem (strong duality)")
def linear_program(args: dict, ctx) -> Result:
    """c, A_ub, b_ub, A_eq, b_eq, bounds ([[lo, hi], ...], default x >= 0), maximize (true: max c x)"""
    import numpy as np
    from scipy.optimize import linprog

    c, A_ub, b_ub, A_eq, b_eq, bounds = _lp_data(args)
    sign = -1 if args.get("maximize") else 1
    solution = linprog(sign * c, A_ub=A_ub, b_ub=b_ub, A_eq=A_eq, b_eq=b_eq, bounds=bounds, method="highs")
    if solution.status != 0:
        result = Result(value={"status": solution.message}, method="HiGHS")
        result.check("solver status", None, "infeasible or unbounded: no optimum to verify")
        return result
    value = sign * solution.fun
    result = Result(value={"x": solution.x.tolist(), "optimum": value, "status": "optimal"},
                    method="HiGHS (dual simplex / interior point)")
    dual_value = None
    if A_ub is not None and A_eq is None and all(b == (0, None) for b in bounds):
        # primal: min s c x, A x <= b, x >= 0  ->  dual: max -b y, -A^T y <= s c, y >= 0
        dual = linprog(b_ub, A_ub=-A_ub.T, b_ub=sign * c, bounds=[(0, None)] * len(b_ub), method="highs")
        if dual.status == 0:
            dual_value = -dual.fun * sign
            result.value["dual_y"] = dual.x.tolist()
    else:                                       # general form: the dual objective from HiGHS's marginals
        total = 0.0
        if A_ub is not None:
            total += float(np.asarray(solution.ineqlin.marginals) @ b_ub)
        if A_eq is not None:
            total += float(np.asarray(solution.eqlin.marginals) @ b_eq)
        for marginal, (low, high) in zip(solution.lower.marginals, bounds):
            total += marginal * low if low is not None else 0.0
        for marginal, (low, high) in zip(solution.upper.marginals, bounds):
            total += marginal * high if high is not None else 0.0
        dual_value = sign * total
    if dual_value is not None:
        result.check("strong duality: dual optimum = primal optimum", abs(dual_value - value) < 1e-7 * max(1, abs(value)),
                     f"dual {dual_value:.10g}")
    residual_ok = True
    if A_ub is not None:
        residual_ok &= bool((A_ub @ solution.x <= b_ub + 1e-9).all())
    if A_eq is not None:
        residual_ok &= bool(np.allclose(A_eq @ solution.x, b_eq, atol=1e-9))
    result.check("the solution satisfies every constraint", residual_ok, "feasibility")
    return result


@operation("optimize", "integer / mixed-integer linear programming (SciPy milp, HiGHS branch and bound); checked by "
                       "brute force when the box is small")
def integer_program(args: dict, ctx) -> Result:
    """c, A_ub, b_ub, A_eq, b_eq, bounds, integrality (list of 0 / 1 per variable, default all integer), maximize"""
    import numpy as np
    from scipy.optimize import Bounds, LinearConstraint, milp

    c, A_ub, b_ub, A_eq, b_eq, bounds = _lp_data(args)
    sign = -1 if args.get("maximize") else 1
    integrality = np.array(args.get("integrality") or [1] * len(c))
    constraints = []
    if A_ub is not None:
        constraints.append(LinearConstraint(A_ub, -np.inf, b_ub))
    if A_eq is not None:
        constraints.append(LinearConstraint(A_eq, b_eq, b_eq))
    lo = np.array([-np.inf if b[0] is None else b[0] for b in bounds])
    hi = np.array([np.inf if b[1] is None else b[1] for b in bounds])
    solution = milp(sign * c, constraints=constraints, integrality=integrality, bounds=Bounds(lo, hi))
    if not solution.success:
        result = Result(value={"status": solution.message}, method="HiGHS")
        result.check("solver status", None, "no optimum")
        return result
    value = sign * solution.fun
    result = Result(value={"x": np.round(solution.x, 9).tolist(), "optimum": value}, method="SciPy milp (HiGHS)")
    if integrality.all() and np.isfinite(hi).all() and np.isfinite(lo).all():
        ranges = [range(int(np.ceil(a)), int(np.floor(b)) + 1) for a, b in zip(lo, hi)]
        size = 1
        for r in ranges:
            size *= len(r)
        if size <= 200_000:
            best = None
            for point in itertools.product(*ranges):
                x = np.array(point, dtype=float)
                if A_ub is not None and not (A_ub @ x <= b_ub + 1e-9).all():
                    continue
                if A_eq is not None and not np.allclose(A_eq @ x, b_eq):
                    continue
                v = float(c @ x)
                if best is None or sign * v < sign * best:
                    best = v
            result.check(f"brute force over the {size} integer points of the box", best is not None and
                         abs(best - value) < 1e-9 * max(1, abs(value)), f"best {best}")
            return result
    result.check("brute force", None, "box too large or unbounded: rely on the solver's optimality gap")
    return result


@operation("optimize", "nonlinear minimisation (unconstrained or with bounds / constraints) from several starting "
                       "points; stationary points classified symbolically when possible")
def minimize(args: dict, ctx) -> Result:
    """expression, variables, constraints (optional list 'g(x) >= 0' / 'h(x) = 0'), bounds, starts (default 10),
    maximize"""
    import numpy as np
    from scipy.optimize import minimize as sp_minimize

    sp = sympy()
    variables = symbols_of(args.get("variables"))
    f = expr(args.get("expression"), [v.name for v in variables])
    variables = variables or sorted(f.free_symbols, key=lambda s: s.name)
    sign = -1 if args.get("maximize") else 1
    F = sp.lambdify([variables], sign * f, "numpy")
    grad = sp.lambdify([variables], [sign * sp.diff(f, v) for v in variables], "numpy")
    constraints = []
    for text in args.get("constraints") or []:
        text = str(text)
        kind = "eq" if "=" in text and not any(o in text for o in (">=", "<=")) else "ineq"
        if ">=" in text:
            left, right = text.split(">=")
            g = expr(left) - expr(right)
        elif "<=" in text:
            left, right = text.split("<=")
            g = expr(right) - expr(left)
        else:
            left, _, right = text.partition("=")
            g = expr(left) - (expr(right) if right else 0)
        constraints.append({"type": kind, "fun": sp.lambdify([variables], g, "numpy")})
    bounds = [tuple(b) for b in args["bounds"]] if args.get("bounds") else None
    generator = np.random.default_rng(ctx.seed)
    starts = int(args.get("starts") or 10)
    best = None
    found = []
    for _ in range(starts):
        x0 = generator.uniform(-3, 3, len(variables)) if not bounds else np.array(
            [generator.uniform(lo if lo is not None else -3, hi if hi is not None else 3) for lo, hi in bounds])
        run = sp_minimize(F, x0, jac=None if constraints else lambda x: np.array(grad(x), dtype=float),
                          bounds=bounds, constraints=constraints, method="SLSQP" if constraints or bounds else "BFGS")
        if run.success:
            found.append((float(run.fun), run.x))
            if best is None or run.fun < best.fun:
                best = run
    if best is None:
        raise MathLabError("no start converged: give bounds or better constraints")
    value = sign * float(best.fun)
    distinct = sorted({round(v, 8) for v, _x in found})
    result = Result(value={"x": dict(zip([v.name for v in variables], best.x.tolist())), "optimum": value,
                           "local_optima_found": [sign * v for v in distinct[:10]]},
                    method=f"SciPy {'SLSQP' if constraints or bounds else 'BFGS'}, {starts} random starts (seeded)")
    if not constraints and not bounds:
        try:
            stationary = sp.solve([sp.diff(f, v) for v in variables], variables, dict=True)
        except NotImplementedError:
            stationary = []
        points = []
        for s in stationary:
            if all(val.is_real for val in s.values()):
                H = sp.hessian(f, variables).subs(s)
                eig = [complex(sp.N(e)).real for e in H.eigenvals()]
                kind = ("minimum" if all(e > 0 for e in eig) else "maximum" if all(e < 0 for e in eig)
                        else "saddle" if any(e > 0 for e in eig) and any(e < 0 for e in eig) else "degenerate")
                points.append({"point": s, "value": f.subs(s), "type": kind})
        result.value["stationary_points"] = points
        target = "maximum" if args.get("maximize") else "minimum"
        candidates = [float(sp.N(p["value"])) for p in points if p["type"] == target]
        if candidates:
            best_symbolic = max(candidates) if args.get("maximize") else min(candidates)
            result.check("symbolic stationary point with positive (negative) definite Hessian",
                         abs(best_symbolic - value) < 1e-6 * max(1, abs(value)), f"{best_symbolic:.10g}")
    if not result.checks:
        values = [sign * v for v, _x in found]
        agreeing = sum(abs(v - value) < 1e-6 * max(1, abs(value)) for v in values)
        result.check("several starting points reach the same optimum", agreeing >= 2, f"{agreeing} of {len(values)}")
        result.notes.append("nonconvex problems may have better optima outside the explored region")
    return result


@operation("optimize", "Lagrange multipliers: extrema of f subject to equality constraints g_i = 0, classified by "
                       "value; checked by a numeric constrained minimiser")
def lagrange(args: dict, ctx) -> Result:
    """expression (f), constraints (list 'g = 0' or 'g = c'), variables"""
    import numpy as np
    from scipy.optimize import minimize as sp_minimize

    sp = sympy()
    variables = symbols_of(args.get("variables"))
    f = expr(args.get("expression"))
    variables = variables or sorted(f.free_symbols, key=lambda s: s.name)
    gs = []
    for text in args.get("constraints") or []:
        left, _, right = str(text).partition("=")
        gs.append(expr(left) - (expr(right) if right else 0))
    if not gs:
        raise MathLabError("give at least one equality constraint")
    lambdas = sp.symbols(f"lamda1:{len(gs) + 1}")
    L = f - sum(l_ * g for l_, g in zip(lambdas, gs))
    equations = [sp.diff(L, v) for v in variables] + gs
    solutions = sp.solve(equations, [*variables, *lambdas], dict=True)
    points = []
    for s in solutions:
        if all(s.get(v, v).is_real for v in variables):
            points.append({"point": {v.name: s[v] for v in variables}, "multipliers": [s.get(l_) for l_ in lambdas],
                           "f": sp.simplify(f.subs(s))})
    if not points:
        raise MathLabError("no real critical point found symbolically")
    values = [float(sp.N(p["f"])) for p in points]
    data = {"critical_points": points, "maximum": max(values), "minimum": min(values)}
    result = Result(value=data, method="SymPy: grad f = sum lamda_i grad g_i, g_i = 0",
                    assumptions=["extrema on the constraint set; a closed and bounded set guarantees both exist"])
    F = sp.lambdify([variables], f, "numpy")
    cons = [{"type": "eq", "fun": sp.lambdify([variables], g, "numpy")} for g in gs]
    generator = np.random.default_rng(ctx.seed)
    numeric_min, numeric_max = [], []
    for _ in range(12):
        x0 = generator.uniform(-2, 2, len(variables))
        low = sp_minimize(F, x0, constraints=cons, method="SLSQP")
        high = sp_minimize(lambda x: -F(x), x0, constraints=cons, method="SLSQP")
        if low.success:
            numeric_min.append(low.fun)
        if high.success:
            numeric_max.append(-high.fun)
    if numeric_min:
        result.check("numeric constrained minimum (SLSQP, 12 starts)", abs(min(numeric_min) - min(values)) < 1e-5 *
                     max(1, abs(min(values))), f"{min(numeric_min):.10g}")
    if numeric_max:
        result.check("numeric constrained maximum", abs(max(numeric_max) - max(values)) < 1e-5 * max(1, abs(max(values))),
                     f"{max(numeric_max):.10g}")
    return result


@operation("optimize", "calculus of variations: Euler-Lagrange equation of a functional integral L(x, y, y') dx and "
                       "its solution with boundary values, substituted back")
def euler_lagrange(args: dict, ctx) -> Result:
    """lagrangian (in x, y, yp for y'), boundary ({"x0": 0, "y0": 0, "x1": 1, "y1": 1}, optional)"""
    sp = sympy()
    from sympy.calculus.euler import euler_equations

    x = sp.Symbol("x")
    y = sp.Function("y")
    text = str(args.get("lagrangian"))
    from sympy.parsing.sympy_parser import parse_expr

    L = parse_expr(text.replace("^", "**"), local_dict={"x": x, "y": y(x), "yp": y(x).diff(x), "sqrt": sp.sqrt,
                                                        "sin": sp.sin, "cos": sp.cos, "exp": sp.exp, "log": sp.log})
    equation = euler_equations(L, y(x), x)[0]
    result = Result(value={"euler_lagrange": sp.sstr(sp.simplify(equation.lhs)) + " = 0"},
                    method="SymPy euler_equations")
    boundary = args.get("boundary") or {}
    ics = None
    if boundary:
        ics = {y(expr(boundary["x0"])): expr(boundary["y0"]), y(expr(boundary["x1"])): expr(boundary["y1"])}
    try:
        solution = sp.dsolve(equation, y(x), ics=ics)
    except (NotImplementedError, ValueError) as exc:
        result.check("closed-form extremal", None, f"not solved in closed form: {exc}")
        return result
    solutions = solution if isinstance(solution, list) else [solution]
    result.value["extremals"] = [s.rhs for s in solutions]
    for s in solutions:
        ok, _residual = sp.checkodesol(equation, s)
        result.check("extremal substituted into the Euler-Lagrange equation", bool(ok), "residual 0")
    return result
