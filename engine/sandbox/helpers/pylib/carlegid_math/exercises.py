"""
Learning mode: generated exercises with solutions computed by the CAS (never by the model), graded from secondary
school to university, reproducible with a seed. Every solution is checked by an independent way (substitution,
differentiation, numeric evaluation) before it is shown.

Topics: linear and quadratic equations, systems, derivatives, integrals, limits, matrices (determinant / inverse),
probability (binomial), trigonometric equations, ODEs (first order linear), number theory (gcd / congruences).
Levels: 1 = lower secondary, 2 = upper secondary, 3 = first university years, 4 = advanced.
"""

from __future__ import annotations

from carlegid_math import operation
from carlegid_math.core import MathLabError, Result, latex, rng, sympy

TOPICS = ("linear_equation", "quadratic_equation", "linear_system", "derivative", "integral", "limit", "matrix",
          "binomial_probability", "trig_equation", "ode", "number_theory")


def _nonzero(generator, low: int, high: int) -> int:
    value = 0
    while value == 0:
        value = generator.randint(low, high)
    return value


def _exercise(topic: str, level: int, generator) -> dict:
    sp = sympy()
    x, y = sp.symbols("x y")
    big = 5 * level + 4
    if topic == "linear_equation":
        a, b, c = _nonzero(generator, -big, big), generator.randint(-big, big), generator.randint(-big, big)
        eq = sp.Eq(a * x + b, c)
        solution = sp.solve(eq, x)
        check = all(sp.simplify(eq.lhs.subs(x, s) - eq.rhs) == 0 for s in solution)
        return {"text": f"Solve ${latex(eq)}$.", "solution": solution, "check": check}
    if topic == "quadratic_equation":
        r1, r2 = generator.randint(-big, big), generator.randint(-big, big)
        a = _nonzero(generator, -2, 2) if level > 1 else 1
        poly = sp.expand(a * (x - r1) * (x - r2))
        solution = sorted(set(sp.solve(poly, x)))
        return {"text": f"Solve ${latex(sp.Eq(poly, 0))}$.", "solution": solution,
                "check": all(poly.subs(x, s) == 0 for s in solution)}
    if topic == "linear_system":
        sx, sy = generator.randint(-big, big), generator.randint(-big, big)
        a, b, c, d = (_nonzero(generator, -6, 6) for _ in range(4))
        while a * d - b * c == 0:
            d = _nonzero(generator, -6, 6)
        eqs = [sp.Eq(a * x + b * y, a * sx + b * sy), sp.Eq(c * x + d * y, c * sx + d * sy)]
        solution = sp.solve(eqs, [x, y], dict=True)
        return {"text": "Solve the system " + ", ".join(f"${latex(e)}$" for e in eqs) + ".", "solution": solution,
                "check": solution == [{x: sx, y: sy}]}
    if topic == "derivative":
        pieces = [x ** generator.randint(2, 4), sp.sin(generator.randint(1, 3) * x), sp.exp(generator.randint(1, 2) * x),
                  sp.log(x), sp.sqrt(x)]
        f = pieces[generator.randrange(len(pieces))] * pieces[generator.randrange(len(pieces))] if level > 2 else \
            sum(generator.randint(1, 5) * x ** k for k in range(generator.randint(2, 4)))
        d = sp.simplify(sp.diff(f, x))
        point = sp.Rational(7, 5)
        h = sp.Rational(1, 10 ** 8)
        numeric = (f.subs(x, point + h) - f.subs(x, point - h)) / (2 * h)
        return {"text": f"Differentiate $f(x) = {latex(f)}$.", "solution": d,
                "check": abs(float(sp.N(numeric - d.subs(x, point), 30))) < 1e-6}
    if topic == "integral":
        F = sum(generator.randint(1, 4) * x ** k for k in range(1, 3 + level)) + (sp.sin(x) if level > 2 else 0)
        f = sp.diff(F, x)
        a, b = 0, generator.randint(1, 3)
        value = sp.integrate(f, (x, a, b))
        return {"text": f"Compute $\\int_{{{a}}}^{{{b}}} {latex(f)}\\,dx$.", "solution": value,
                "check": sp.simplify(value - (F.subs(x, b) - F.subs(x, a))) == 0}
    if topic == "limit":
        k = generator.randint(1, 5)
        options = [(sp.sin(k * x) / x, 0), ((x ** 2 - k ** 2) / (x - k), k), ((1 + sp.Rational(1, k) / x) ** x, sp.oo),
                   ((sp.exp(k * x) - 1) / x, 0)]
        f, a = options[generator.randrange(len(options))]
        value = sp.limit(f, x, a)
        near = a + sp.Rational(1, 10 ** 6) if a != sp.oo else sp.Integer(10 ** 8)
        return {"text": f"Compute $\\lim_{{x \\to {latex(a)}}} {latex(f)}$.", "solution": value,
                "check": abs(complex(f.evalf(30, subs={x: near}) - value)) < 1e-4}
    if topic == "matrix":
        size = 2 if level < 3 else 3
        M = sp.Matrix(size, size, lambda i, j: generator.randint(-5, 5))
        while M.det() == 0:
            M = sp.Matrix(size, size, lambda i, j: generator.randint(-5, 5))
        inverse = M.inv()
        return {"text": f"Compute the determinant and the inverse of ${latex(M)}$.",
                "solution": {"determinant": M.det(), "inverse": inverse},
                "check": (M * inverse - sp.eye(size)).is_zero_matrix}
    if topic == "binomial_probability":
        n, k = generator.randint(4, 6 + 2 * level), None
        k = generator.randint(0, n)
        p = sp.Rational(generator.randint(1, 9), 10)
        value = sp.binomial(n, k) * p ** k * (1 - p) ** (n - k)
        from sympy import stats as ss

        X = ss.Binomial("X", n, p)
        return {"text": f"A test succeeds with probability {p}. Over {n} independent trials, what is the probability "
                        f"of exactly {k} successes?", "solution": value,
                "check": sp.simplify(ss.P(sp.Eq(X, k)) - value) == 0}
    if topic == "trig_equation":
        k = generator.choice([sp.Rational(1, 2), sp.sqrt(2) / 2, sp.sqrt(3) / 2, 0, 1])
        eq = sp.Eq(sp.sin(x), k)
        solution = sp.solveset(eq, x, sp.Interval(0, 2 * sp.pi))
        return {"text": f"Solve ${latex(eq)}$ for $0 \\le x \\le 2\\pi$.", "solution": solution,
                "check": all(sp.simplify(sp.sin(s) - k) == 0 for s in solution)}
    if topic == "ode":
        a, b = _nonzero(generator, -3, 3), generator.randint(1, 5)
        f = sp.Function("y")
        eq = sp.Eq(f(x).diff(x) + a * f(x), b)
        solution = sp.dsolve(eq, f(x), ics={f(0): 0})
        return {"text": f"Solve ${latex(eq)}$ with $y(0) = 0$.", "solution": solution.rhs,
                "check": bool(sp.checkodesol(eq, solution)[0]) and solution.rhs.subs(x, 0) == 0}
    if topic == "number_theory":
        a, b = generator.randint(20, 400 * level), generator.randint(20, 400 * level)
        g = sp.gcd(a, b)
        return {"text": f"Find gcd({a}, {b}) and integers u, v with {a} u + {b} v = gcd.",
                "solution": {"gcd": g, "bezout": sp.gcdex(a, b)[:2]},
                "check": a * sp.gcdex(a, b)[0] + b * sp.gcdex(a, b)[1] == g}
    raise MathLabError(f"topic: one of {', '.join(TOPICS)}")


@operation("exercises", "generate graded exercises with their solutions computed and checked by the CAS "
                        "(levels 1-4, reproducible with a seed)")
def generate_exercises(args: dict, ctx) -> Result:
    """topic (one of the topics), level (1-4, default 2), count (default 5, max 30), seed (optional)"""
    sp = sympy()
    topic = str(args.get("topic") or "")
    level = max(1, min(4, int(args.get("level") or 2)))
    count = max(1, min(30, int(args.get("count") or 5)))
    generator = rng(args.get("seed", ctx.seed))
    items = []
    result = Result(method="random parameters, CAS solutions")
    for number in range(1, count + 1):
        item = _exercise(topic, level, generator)
        items.append({"number": number, "exercise": item["text"], "solution": item["solution"],
                      "solution_latex": latex(item["solution"]) if not isinstance(item["solution"], (dict, list))
                      else sp.sstr(item["solution"])})
        result.check(f"exercise {number}: solution verified independently", bool(item["check"]), "")
    result.value = {"topic": topic, "level": level, "exercises": items}
    result.notes.append("give the exercises first and the solutions only when the student asks (learning mode)")
    return result
