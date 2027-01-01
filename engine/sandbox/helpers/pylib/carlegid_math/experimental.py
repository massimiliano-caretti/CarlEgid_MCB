"""
Experimental mathematics: recognising a numerical constant (mpmath identify / PSLQ), integer relations, guessing a
sequence (linear recurrences, polynomials), testing a conjecture over a large range and searching counterexamples.

What comes out is a CONJECTURE, never a proof: every result says so. Checks: a recognised constant recomputed at a
higher precision; a guessed formula tested on terms NOT used to find it; conjecture searches report the exact range
covered and every counterexample found.
"""

from __future__ import annotations

from carlegid_math import operation
from carlegid_math.core import MathLabError, Result, expr, sympy

MAX_RANGE = 2_000_000
CONJECTURE_NOTE = "experimental evidence, not a proof"


@operation("experimental", "recognise a decimal constant as a closed form (mpmath identify over pi, e, sqrt(2), "
                           "log 2, zeta(3)... ) and check it at higher precision")
def identify_constant(args: dict, ctx) -> Result:
    """value (decimal string with as many digits as known, or an expression to evaluate), constants (optional names),
    digits (precision of the given value)"""
    import mpmath

    sp = sympy()
    text = str(args.get("value"))
    digits = int(args.get("digits") or max(15, len(text.replace(".", "").replace("-", "")) - 1))
    names = args.get("constants") or ["pi", "e", "sqrt(2)", "sqrt(3)", "log(2)", "zeta(3)", "euler"]
    with mpmath.workdps(digits):
        try:
            value = mpmath.mpf(text)
        except (ValueError, TypeError):
            value = mpmath.mpf(sp.N(expr(text), digits + 10))
        found = mpmath.identify(value, [n for n in names], tol=mpmath.mpf(10) ** (-(digits - 3)))
    result = Result(method=f"mpmath identify (PSLQ), {digits} digits", notes=[CONJECTURE_NOTE])
    if not found:
        result.value = {"identified": None}
        result.check("closed form", None, "nothing found with these constants at this precision")
        return result
    candidate = expr(found.replace("euler", "EulerGamma"))     # mpmath's names -> SymPy's ("e" is E already)
    result.value = {"identified": found, "sympy_form": sp.sstr(candidate)}
    with mpmath.workdps(digits):
        error = abs(mpmath.mpf(sp.N(candidate, digits + 10)) - value)
    result.check(f"the closed form agrees with the given {digits} digits", float(error) < 10 ** (-(digits - 3)),
                 f"|difference| = {mpmath.nstr(error, 3)}")
    if not text.replace(".", "").replace("-", "").isdigit():
        high = sp.N(expr(text), digits + 30)
        agrees = abs(sp.N(candidate, digits + 30) - high) < sp.Float(10) ** (-(digits + 20))
        result.check(f"recomputed at {digits + 30} digits", bool(agrees), "higher precision")
    return result


@operation("experimental", "integer relation among real numbers (PSLQ): a1 x1 + ... + an xn = 0 with small integers")
def integer_relation(args: dict, ctx) -> Result:
    """values (list of expressions), digits (default 50), max_coefficient (default 10^6)"""
    import mpmath

    sp = sympy()
    digits = int(args.get("digits") or 50)
    exprs = [expr(v) for v in args.get("values") or []]
    if len(exprs) < 2:
        raise MathLabError("give at least two numbers")
    with mpmath.workdps(digits):
        values = [mpmath.mpf(sp.N(e, digits + 10)) for e in exprs]
        relation = mpmath.pslq(values, maxcoeff=int(args.get("max_coefficient") or 10 ** 6), maxsteps=10 ** 6)
    result = Result(method=f"PSLQ at {digits} digits", notes=[CONJECTURE_NOTE])
    if not relation:
        result.value = {"relation": None}
        result.check("relation", None, "none found within the coefficient bound")
        return result
    result.value = {"relation": relation, "as_equation": " + ".join(f"{c}*({sp.sstr(e)})" for c, e in
                                                                   zip(relation, exprs) if c) + " = 0"}
    residual = sp.N(sum(c * e for c, e in zip(relation, exprs)), digits + 40)
    exact = sp.simplify(sum(c * e for c, e in zip(relation, exprs))) == 0
    result.check(f"residual at {digits + 40} digits" + (" (and exact symbolically)" if exact else ""),
                 abs(residual) < sp.Float(10) ** (-(digits + 20)) or exact, f"{sp.sstr(sp.N(residual, 3))}")
    return result


@operation("experimental", "guess a formula for an integer sequence (polynomial or linear recurrence), fitted on the "
                           "first terms and tested on the remaining ones")
def guess_sequence(args: dict, ctx) -> Result:
    """terms (list, at least 6), offset (index of the first term, default 0)"""
    sp = sympy()
    terms = [sp.nsimplify(v) for v in args.get("terms") or []]
    if len(terms) < 6:
        raise MathLabError("give at least 6 terms")
    offset = int(args.get("offset") or 0)
    n = sp.Symbol("n")
    training = max(3, (2 * len(terms)) // 3)
    result = Result(notes=[CONJECTURE_NOTE])
    for degree in range(0, training - 1):
        poly = sp.interpolate([(offset + k, terms[k]) for k in range(degree + 1)], n)
        if all(sp.simplify(poly.subs(n, offset + k) - terms[k]) == 0 for k in range(training)):
            held = all(sp.simplify(poly.subs(n, offset + k) - terms[k]) == 0 for k in range(training, len(terms)))
            result.value = {"kind": "polynomial", "formula": sp.factor(poly), "next_terms":
                            [poly.subs(n, offset + len(terms) + k) for k in range(5)]}
            result.method = f"polynomial of degree {degree} fitted on {training} terms"
            result.check(f"predicts the {len(terms) - training} held-out terms", held, "")
            return result
    from carlegid_math.discrete import _find_recurrence

    coefficients = _find_recurrence(terms[:training])
    if coefficients:
        order = len(coefficients)
        extended = list(terms[:training])
        while len(extended) < len(terms) + 5:
            extended.append(sum(c * extended[-1 - i] for i, c in enumerate(coefficients)))
        held = extended[training:len(terms)] == terms[training:]
        result.value = {"kind": "linear recurrence", "recurrence": "a(n) = " + " + ".join(
            f"{sp.sstr(c)}*a(n-{i + 1})" for i, c in enumerate(coefficients)), "next_terms": extended[len(terms):]}
        result.method = f"linear recurrence of order {order} fitted on {training} terms"
        result.check(f"predicts the {len(terms) - training} held-out terms", held, "")
        return result
    result.value = {"kind": None}
    result.check("formula", None, "no polynomial or linear recurrence fits; search the OEIS (b-files can be read)")
    return result


@operation("experimental", "test a conjecture P(n) over a range of integers (up to 2 million) and list the "
                           "counterexamples; e.g. 'isprime(n**2 + n + 41)' or 'n**2 + 1 > 2*n'")
def test_conjecture(args: dict, ctx) -> Result:
    """predicate (expression in n that should be true), start (default 1), stop (inclusive), max_counterexamples
    (default 20)"""
    import re

    sp = sympy()
    start = int(args["start"]) if args.get("start") is not None else 1
    stop = int(args["stop"]) if args.get("stop") is not None else 1000
    if stop < start:
        raise MathLabError(f"empty range: stop ({stop}) is below start ({start})")
    if stop - start > MAX_RANGE:
        raise MathLabError(f"at most {MAX_RANGE} values per call (use Numba / Julia through run_python beyond)")
    text = str(args.get("predicate"))
    n = sp.Symbol("n", integer=True)
    from carlegid_math.core import relation

    if re.search(r"(<=|>=|==|!=|<|>|=)", text):
        predicate = relation(text, ["n"])
    else:
        predicate = expr(text, ["n"])
    predicate = predicate.subs(sp.Symbol("n"), n)
    helpers = {"isprime": sp.isprime, "totient": sp.totient}
    function = sp.lambdify(n, predicate, modules=[helpers, "math"])
    exact_function = sp.lambdify(n, predicate, modules=[helpers, "sympy"])     # integer arithmetic, no floats
    counterexamples, tested = [], 0
    limit = int(args.get("max_counterexamples") or 20)
    for k in range(start, stop + 1):
        tested += 1
        try:
            ok = bool(function(k))
        except (ValueError, ZeroDivisionError, OverflowError):
            ok = False
        if not ok:
            counterexamples.append(k)
            if len(counterexamples) >= limit:
                break
    result = Result(value={"tested_range": [start, start + tested - 1], "values_tested": tested,
                           "counterexamples": counterexamples, "holds_in_range": not counterexamples},
                    method="exhaustive evaluation", notes=[CONJECTURE_NOTE if not counterexamples else
                                                           "a single counterexample disproves the conjecture"])
    if counterexamples:
        first = counterexamples[0]
        exact = bool(exact_function(sp.Integer(first)))
        result.check(f"counterexample n = {first} re-evaluated exactly (SymPy)", not exact, f"P({first}) = {exact}")
    else:
        sample = list(range(start, start + tested, max(1, tested // 25)))
        ok = all(bool(exact_function(sp.Integer(k))) for k in sample)
        result.check("a sample of the range re-evaluated exactly (SymPy)", ok, f"{len(sample)} values")
    return result
