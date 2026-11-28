"""
Algebra: equations, inequalities (absolute value, irrational, exponential, logarithmic) and systems; polynomials
(factoring over Q, modulo p or over an extension, roots, division, gcd, partial fractions); rewriting of expressions;
abstract algebra: Groebner bases and ideal membership, permutations, permutation groups, finite fields GF(p^n), Galois
groups of polynomials over Q.

Checks: every solution substituted back into every equation; inequality sets tested on points inside and outside;
roots compared with NumPy's companion-matrix roots; divisions recombined; group orders recomputed by enumerating the
group; field inverses multiplied back; the Galois group's parity compared with the discriminant.
"""

from __future__ import annotations

from carlegid_math import operation
from carlegid_math.core import (MIN_SAMPLE_POINTS, SAMPLE_POINTS, SAMPLE_SEED, MathLabError, Result, close, decimal,
                                evaluate_at, expr, finite_members, free_symbols, given, is_zero, latex,
                                parameter_points, relation, roots_match, same_function, same_members, symbols_of,
                                sympy)


def _equations(args: dict, variables, real: bool):
    raw = args.get("equations") or args.get("equation") or args.get("expression")
    if isinstance(raw, str):
        raw = [raw]
    if not raw:
        raise MathLabError("give the equation(s)")
    names = [v.name for v in variables]
    return [relation(r, names, real) for r in raw]


def _domain(args: dict):
    sp = sympy()
    return sp.S.Complexes if str(args.get("domain") or "real").lower().startswith("c") else sp.S.Reals


@operation("algebra", "equations, inequalities and systems (exact, else numeric); every solution substituted back, "
                      "inequality sets tested inside and outside")
def solve(args: dict, ctx) -> Result:
    """equations (list) or equation, variables (default: all symbols), domain ('real' default | 'complex')"""
    sp = sympy()
    domain = _domain(args)
    real = domain == sp.S.Reals
    guess = symbols_of(args.get("variables"), real=real)
    equations = _equations(args, guess, real)
    variables = guess or free_symbols(*equations)
    if not variables:
        raise MathLabError("no unknown in the equations")
    result = Result(assumptions=[f"domain: {'real' if real else 'complex'} numbers"])
    inequality = any(not isinstance(e, (sp.Eq,)) for e in equations)
    if len(variables) == 1 and len(equations) == 1:
        x = variables[0]
        solution_set = sp.solveset(equations[0], x, domain)
        # other symbols are parameters: the set is also checked at random rational values of them
        parameters = [s for s in free_symbols(equations[0]) if s != x]
        if isinstance(solution_set, sp.ConditionSet) and parameters and real:
            # "x > a" has no answer for a complex a: in the real domain the parameters are real too
            reals = {p: sp.Symbol(p.name, real=True) for p in parameters if not p.is_real}
            retry = sp.solveset(equations[0].xreplace(reals), x, domain) if reals else solution_set
            if not isinstance(retry, sp.ConditionSet):
                equations[0], solution_set = equations[0].xreplace(reals), retry
                parameters = [s for s in free_symbols(equations[0]) if s != x]
                result.assumptions.append("parameters real")
        result.method = "SymPy solveset"
        result.latex = f"{latex(equations[0])} \\iff {latex(x)} \\in {latex(solution_set)}"
        if isinstance(solution_set, sp.FiniteSet):
            values, rejected = [], []
            for value in solution_set:
                agrees, detail = is_zero((equations[0].lhs - equations[0].rhs).subs(x, value), ctx.digits)
                if agrees is False and parameters:
                    # valid for some parameter values only (sqrt(a^2) = a needs a >= 0): kept, the instantiated
                    # check below decides
                    agrees, detail = None, f"holds only for some parameter values: {detail}"
                if agrees is False:             # an extraneous root (or one outside the domain): dropped, reported
                    rejected.append({"candidate": value, "why": detail})
                    continue
                values.append(value)
                result.check(f"substitution of {sp.sstr(value)}", agrees, detail)
            if parameters:
                _parametric_check(equations[0], x, solution_set, domain, result, ctx)
            result.value = {"solutions": values, "decimals": [decimal(v, ctx.digits) for v in values]}
            if rejected:
                result.value["rejected_candidates"] = rejected
                result.notes.append("candidates that failed the substitution check were rejected (extraneous roots "
                                    "or outside the domain)")
            if not values:
                result.check("no solution", None, "empty set (check the domain)")
            return result
        if isinstance(solution_set, sp.ConditionSet):
            if parameters:                      # a numeric root search needs numbers, not parameters
                result.value = {"solution_set": solution_set}
                result.check("solution set", None, "no closed form with parameters: give them values to solve "
                                                   "numerically")
                return result
            return _numeric_roots(equations[0], x, result, ctx, real)
        parts = solution_set.args if isinstance(solution_set, sp.Union) else (solution_set,)
        # integer-indexed families (sin(x) = 0: 2*n*pi + ...); an ImageSet over another set (sqrt(x) = a gives
        # {x^2 | x in {a} ∩ [0, oo)}) is a parametric solution, checked below
        families = [part for part in parts if isinstance(part, sp.ImageSet)
                    and part.base_sets and all(base.is_subset(sp.S.Integers) for base in part.base_sets)]
        result.value = {"solution_set": solution_set}
        if parameters:
            _parametric_check(equations[0], x, solution_set, domain, result, ctx, inequality)
            return result
        if not inequality and families:
            # sin(x) = 0 is a Union of ImageSets: rational sample points never hit it, so substitute members instead
            members = []
            for part in families:
                n = part.lamda.variables[0]
                members += [part.lamda.expr.subs(n, k) for k in (0, 1, -1)]
            ok = all(is_zero((equations[0].lhs - equations[0].rhs).subs(x, m))[0] for m in members)
            result.check("members of the infinite family substituted back (n = 0, 1, -1)", ok, f"{len(members)} members")
            return result
        if inequality or isinstance(solution_set, (sp.Interval, sp.Union, sp.Complement)):
            _check_set(equations[0], x, solution_set, result)
        return result
    if inequality:
        raise MathLabError("systems of inequalities: solve each inequality and intersect the sets (one variable), "
                           "or use optimize / plots for regions")
    solutions = sp.solve(equations, variables, dict=True)
    result.method = "SymPy solve"
    if not solutions:
        try:
            linear = sp.linsolve(equations, variables)
        except (ValueError, NotImplementedError, TypeError):
            linear = sp.EmptySet
        if linear is sp.EmptySet:
            result.value = {"solutions": []}
            result.check("no solution", None, "inconsistent system or no closed form; try numeric starting points")
            return result
    result.value = {"solutions": solutions}
    result.latex = " ; ".join(", ".join(f"{latex(k)} = {latex(v)}" for k, v in s.items()) for s in solutions)
    for solution in solutions:
        residuals = [(e.lhs - e.rhs).subs(solution) for e in equations]
        verdicts = [is_zero(r, ctx.digits) for r in residuals]
        agrees = all(v[0] for v in verdicts) if all(v[0] is not None for v in verdicts) else None
        result.check(f"substitution of {sp.sstr(solution)} into every equation", agrees,
                     "; ".join(v[1] for v in verdicts)[:300])
    if len(solutions) == 1:
        try:                                    # a square linear system: solved again by LU decomposition
            A, b = sp.linear_eq_to_matrix([e.lhs - e.rhs for e in equations], variables)
            if A.shape[0] == A.shape[1] and not A.free_symbols and A.det() != 0:
                lu = A.LUsolve(b)
                same = all(sp.simplify(lu[i] - solutions[0].get(v, v)) == 0 for i, v in enumerate(variables))
                result.check("linear system solved again by LU decomposition", same, "independent method")
        except (ValueError, TypeError, NotImplementedError, sp.polys.polyerrors.PolynomialError):
            pass                                # not linear: the substitution check stands alone
    return result


def _numeric_roots(equation, x, result: Result, ctx, real: bool) -> Result:
    import mpmath

    sp = sympy()
    f = equation.lhs - equation.rhs
    g = sp.lambdify(x, f, "mpmath")
    roots = []
    starts = [k / 2 for k in range(-20, 21)]
    with mpmath.workdps(max(30, ctx.digits + 10)):
        for start in starts:
            try:
                root = mpmath.findroot(g, start)
            except (ValueError, ZeroDivisionError, TypeError):
                continue
            if real and abs(mpmath.im(root)) > 1e-20:
                continue
            root = mpmath.re(root) if real else root
            if all(abs(root - r) > 1e-12 for r in roots):
                roots.append(root)
        roots.sort(key=lambda r: float(mpmath.re(r)))
        result.method = "numeric (mpmath findroot from 41 starting points in [-10, 10])"
        result.value = {"solutions": [mpmath.nstr(r, ctx.digits) for r in roots]}
        for r in roots:
            residual = abs(g(r))
            # an independent bracketing method confirms each real root (sign change around it)
            try:
                h = mpmath.mpf(10) ** -8
                brackets = mpmath.sign(g(r - h)) != mpmath.sign(g(r + h))
            except (TypeError, ValueError):
                brackets = None
            result.check(f"residual at {mpmath.nstr(r, 12)} and sign change around it",
                         bool(residual < 10 ** -(ctx.digits - 2)) and (brackets is not False),
                         f"|f| = {mpmath.nstr(residual, 3)}, sign change: {brackets}")
    result.notes.append("no closed form: roots searched numerically in [-10, 10]; others may exist outside")
    return result


def _set_mismatches(inequality, x, solution_set) -> tuple[list[str], int]:
    """(sample points where the inequality and the set disagree, how many points could be tested)."""
    sp = sympy()
    samples = [sp.Rational(k, 3) for k in range(-30, 31, 4)] + [sp.Integer(k) for k in (-1000, 1000)]
    wrong, tested = [], 0
    for point in samples:
        try:
            truth = bool(inequality.subs(x, point))
        except TypeError:
            continue                            # outside the domain (e.g. log of a negative number)
        inside = solution_set.contains(point)
        if inside in (sp.true, sp.false):
            tested += 1
            if bool(inside) != truth:
                wrong.append(sp.sstr(point))
    return wrong, tested


def _check_set(inequality, x, solution_set, result: Result) -> None:
    wrong, tested = _set_mismatches(inequality, x, solution_set)
    if not tested:                              # nothing decided: never a vacuous "consistent"
        result.check("the inequality tested at sample points inside and outside the set", None,
                     "no sample point could be decided")
        return
    result.check("the inequality tested at sample points inside and outside the set", not wrong,
                 f"consistent at every sample point ({tested})" if not wrong else "inconsistent at " + ", ".join(wrong))


def _parametric_check(relation_, x, solution_set, domain, result: Result, ctx, inequality: bool = False) -> None:
    """
    A solution set with parameters, checked at random rational values of them (fixed seed): the set and the
    equation are instantiated; for an equation every member of the concrete set must satisfy the concrete equation and
    the members must be those of the concrete equation solved directly; for an inequality the concrete set and
    inequality must agree at sample points. The first parameter values where they do not is the counterexample.
    """
    sp = sympy()
    parameters = [s for s in free_symbols(relation_) if s != x]
    checked = 0
    for point in parameter_points(parameters):
        where = ", ".join(f"{p} = {v}" for p, v in point.items())
        try:
            concrete_set, concrete = solution_set.subs(point), relation_.subs(point)
            if inequality:
                wrong, tested = _set_mismatches(concrete, x, concrete_set)
                if not tested:
                    continue
                problem = f"at {where} the set and the inequality disagree at x = {', '.join(wrong)}" if wrong else ""
            else:
                members = finite_members(concrete_set, ctx.digits)
                if members is None or concrete in (sp.true, sp.false):
                    continue
                failing = []
                for member in concrete_set:
                    left_exact, left = evaluate_at(concrete.lhs, {x: member}, ctx.digits)
                    right_exact, right = evaluate_at(concrete.rhs, {x: member}, ctx.digits)
                    exact = left_exact is not None and right_exact is not None
                    if (left_exact != right_exact) if exact else not close(left, right, ctx.digits):
                        failing.append(sp.sstr(member))
                direct = finite_members(sp.solveset(concrete, x, domain), ctx.digits)
                if failing:
                    problem = f"at {where} the member(s) {', '.join(failing)} do not satisfy {sp.sstr(concrete)}"
                elif direct is None:
                    continue
                elif not same_members(members, direct, ctx.digits):
                    problem = (f"at {where} the set gives {sp.sstr(concrete_set)} but {sp.sstr(concrete)} solved "
                               f"directly gives {sp.sstr(sp.solveset(concrete, x, domain))}")
                else:
                    problem = ""
        except (ArithmeticError, TypeError, ValueError, NotImplementedError, AttributeError):
            continue                            # a pole or a point outside the domain: another point is drawn
        if problem:
            result.check("the solution at random rational parameter values", False,
                         f"different {problem} (seed {SAMPLE_SEED})")
            return
        checked += 1
        if checked >= SAMPLE_POINTS:
            break
    if checked < MIN_SAMPLE_POINTS:
        result.check("the solution at random rational parameter values", None,
                     f"could not be instantiated ({checked} usable parameter points)")
        return
    how = ("the concrete set agrees with the concrete inequality at sample points" if inequality else
           "every member satisfies the concrete equation and the members equal its direct solution")
    result.check("the solution at random rational parameter values", True,
                 f"numeric: at {checked} random rational parameter points (seed {SAMPLE_SEED}) {how}")


@operation("algebra", "polynomial: factor (over Q, mod p, over Q(sqrt...)), roots with multiplicity, division, gcd, "
                      "partial fractions; each recombined or compared with numeric roots")
def polynomial(args: dict, ctx) -> Result:
    """kind ('factor' | 'roots' | 'divide' | 'gcd' | 'partial_fractions'), expression, divisor / other,
    variable, modulus (prime, for factor), extension (e.g. 'sqrt(2)')"""
    import numpy as np

    sp = sympy()
    kind = str(args.get("kind") or "factor")
    p = expr(args.get("expression"))
    x = symbols_of(args.get("variable"))[0] if args.get("variable") else (free_symbols(p) or [sp.Symbol("x")])[0]
    if kind == "factor":
        options = {}
        if args.get("modulus"):
            options["modulus"] = int(args["modulus"])
        if args.get("extension"):
            options["extension"] = expr(args["extension"])
        factored = sp.factor(p, **options)
        result = Result(value=factored, latex=f"{latex(p)} = {latex(factored)}", method="SymPy factor",
                        assumptions=[f"factored over {'GF(' + str(options['modulus']) + ')' if 'modulus' in options else 'Q(' + sp.sstr(options['extension']) + ')' if 'extension' in options else 'the rationals'}"])
        if "modulus" in options:
            diff = sp.Poly(sp.expand(factored) - p, x, modulus=options["modulus"])
            result.check("product expanded modulo p", diff.is_zero, "difference is 0 mod p")
        else:
            agrees, detail = is_zero(sp.expand(factored - p))
            result.check("product of the factors expanded", agrees, detail)
        return result
    if kind == "roots":
        roots = sp.roots(sp.Poly(p, x))
        result = Result(value={"roots": roots}, method="SymPy roots (radicals) ", latex=latex(roots))
        degree = sp.Poly(p, x).degree()
        if sum(roots.values()) < degree:
            numeric = sp.Poly(p, x).nroots(n=ctx.digits)
            result.value = {"roots_exact": roots, "all_roots_numeric": numeric}
            result.notes.append("not all roots have a closed form (degree >= 5 or casus irreducibilis): numeric values")
        coefficients = [complex(c) for c in sp.Poly(p, x).all_coeffs()]
        companion = [complex(z) for z in np.roots(coefficients)]
        exact = [(complex(sp.N(r)), m) for r, m in roots.items()]
        if not exact:
            numeric_roots = [(complex(r), 1) for r in result.value["all_roots_numeric"]]
            ok = len(numeric_roots) == len(companion) and roots_match(numeric_roots, companion)
            result.check("NumPy companion-matrix eigenvalues vs SymPy nroots", ok, f"{len(companion)} roots compared")
        elif sum(m for _root, m in exact) == len(companion):
            ok = roots_match(exact, companion)
            result.check("NumPy companion-matrix eigenvalues", ok, f"{len(companion)} roots compared")
        else:
            result.check("NumPy companion-matrix eigenvalues", None, f"{len(companion)} numeric roots")
        return result
    if kind == "divide":
        d = expr(args.get("divisor") or args.get("other"))
        q, r = sp.div(p, d, x)
        result = Result(value={"quotient": q, "remainder": r}, method="SymPy div (long division)",
                        latex=f"{latex(p)} = ({latex(d)})({latex(q)}) + {latex(r)}")
        agrees, detail = is_zero(sp.expand(q * d + r - p))
        result.check("divisor x quotient + remainder = dividend", agrees, detail)
        return result
    if kind == "gcd":
        other = expr(args.get("other") or args.get("divisor"))
        g = sp.gcd(p, other)
        result = Result(value=g, method="SymPy gcd", latex=f"\\gcd = {latex(g)}")
        _q1, r1 = sp.div(p, g, x)
        _q2, r2 = sp.div(other, g, x)
        result.check("the gcd divides both polynomials", r1 == 0 and r2 == 0, f"remainders {r1}, {r2}")
        s, t, h = sp.gcdex(p, other, x)
        result.check("extended Euclid (Bezout) gives the same gcd", sp.simplify(h / sp.LC(h, x) - g / sp.LC(g, x)) == 0,
                     f"s*p + t*q = {sp.sstr(h)}")
        return result
    if kind in ("partial_fractions", "apart"):
        decomposed = sp.apart(p, x)
        result = Result(value=decomposed, method="SymPy apart", latex=f"{latex(p)} = {latex(decomposed)}")
        agrees, detail = same_function(sp.together(decomposed), p)
        result.check("terms recombined over a common denominator", agrees, detail)
        return result
    raise MathLabError("kind: factor, roots, divide, gcd or partial_fractions")


REWRITES = ("simplify", "expand", "factor", "together", "cancel", "trigsimp", "expand_trig", "powsimp", "logcombine",
            "expand_log", "radsimp", "nsimplify", "rationalize")


@operation("algebra", "rewrite an expression (simplify, expand, factor, together, cancel, trigsimp, logcombine...), "
                      "checked equal to the original")
def rewrite(args: dict, ctx) -> Result:
    """expression, how (one of simplify, expand, factor, together, cancel, trigsimp, expand_trig, powsimp, logcombine,
    expand_log, radsimp, nsimplify, rationalize), positive (true: symbols positive, needed for log / root rules)"""
    sp = sympy()
    how = str(args.get("how") or "simplify")
    if how not in REWRITES:
        raise MathLabError(f"how: one of {', '.join(REWRITES)}")
    e = expr(args.get("expression"))
    if args.get("positive"):
        e = e.subs({s: sp.Symbol(s.name, positive=True) for s in free_symbols(e)})
    function = {"rationalize": sp.radsimp}.get(how) or getattr(sp, how)
    kwargs = {"force": True} if how in ("logcombine", "expand_log") and args.get("positive") else {}
    rewritten = function(e, **kwargs)
    result = Result(value=rewritten, latex=f"{latex(e)} = {latex(rewritten)}", method=f"SymPy {how}")
    if args.get("positive"):
        result.assumptions.append("all symbols positive")
    agrees, detail = same_function(e, rewritten, digits=ctx.digits)
    result.check("equal to the original (symbolic difference or random points)", agrees, detail)
    return result


@operation("algebra", "Groebner basis of a polynomial ideal (lex / grlex / grevlex), ideal membership; checked by "
                      "reducing the generators")
def groebner(args: dict, ctx) -> Result:
    """polynomials (list), variables (ordered), order ('lex' default | 'grlex' | 'grevlex'), member (optional poly),
    modulus (optional prime)"""
    sp = sympy()
    polys = [expr(p) for p in (args.get("polynomials") or [])]
    if not polys:
        raise MathLabError("give the generators: polynomials")
    variables = symbols_of(args.get("variables")) or free_symbols(*polys)
    order = str(args.get("order") or "lex")
    options = {"order": order}
    if args.get("modulus"):
        options["modulus"] = int(args["modulus"])
    G = sp.groebner(polys, *variables, **options)
    result = Result(value={"basis": list(G.exprs)}, method=f"SymPy groebner (Buchberger / F5B), order {order}",
                    latex=", ".join(latex(g) for g in G.exprs))
    reduced = [G.reduce(p)[1] for p in polys]
    result.check("every generator reduces to 0 modulo the basis", all(r == 0 for r in reduced),
                 "generators in the ideal of the basis")
    other = "grevlex" if order == "lex" else "lex"
    G2 = sp.groebner(polys, *variables, **{**options, "order": other})
    back = all(G2.reduce(g)[1] == 0 for g in G.exprs)
    result.check(f"the basis lies in the ideal computed again with order {other}", back, "same ideal")
    if args.get("member"):
        m = expr(args["member"])
        quotients, remainder = G.reduce(m)
        result.value["member"] = {"polynomial": m, "in_ideal": remainder == 0, "remainder": remainder}
        combination = sp.expand(sum(q * g for q, g in zip(quotients, G.exprs)) + remainder - m)
        result.check("division identity sum(q_i g_i) + r = f", combination == 0, "recombined")
    if order == "lex":
        result.notes.append("lex basis: the last polynomials eliminate variables (triangular system for solving)")
    return result


def _permutation(data, size: int | None = None):
    from sympy.combinatorics import Permutation

    if isinstance(data, str):
        import re

        cycles = [[int(v) for v in re.split(r"[\s,]+", c.strip()) if v] for c in re.findall(r"\(([^)]*)\)", data)]
        if not cycles:
            raise MathLabError("write a permutation as cycles '(1 2 3)(4 5)' or as an array [2, 0, 1]")
        p = Permutation(cycles, size=size) if size else Permutation(cycles)
        return p
    if isinstance(data, list) and data and isinstance(data[0], list):
        return Permutation(data, size=size) if size else Permutation(data)
    return Permutation(list(data))


@operation("algebra", "permutations: cycles, order, sign, inverse, powers, composition (cycles '(1 2 3)(4 5)' or "
                      "arrays, points from 0 unless one_based)")
def permutation(args: dict, ctx) -> Result:
    """permutation, other (optional: composition p*other = apply p first, then other), power (optional),
    size (optional), one_based (true: points 1..n)"""
    one = bool(args.get("one_based"))
    size = int(args["size"]) + (1 if one else 0) if args.get("size") else None
    p = _permutation(args.get("permutation"), size)
    data = {"cycles": _cycles(p, one), "order": p.order(), "sign": p.signature(),
            "parity": "even" if p.is_even else "odd", "inverse": _cycles(~p, one)}
    result = Result(value=data, method="SymPy combinatorics")
    if args.get("other"):
        q = _permutation(args["other"], p.size if size is None else size)
        data["composition"] = _cycles(p * q, one)
        image = [q(p(i)) for i in range(max(p.size, q.size))]
        result.check("composition recomputed point by point (p first, then other)", list((p * q).array_form) ==
                     image[:len((p * q).array_form)], "same images")
    if args.get("power") is not None:
        data["power"] = _cycles(p ** int(args["power"]), one)
    result.check("p^order is the identity", (p ** p.order()).is_Identity, f"order {p.order()}")
    cycles = len(p.full_cyclic_form)
    result.check("sign = (-1)^(n - number of cycles)", (-1) ** (p.size - cycles) == p.signature(),
                 f"{p.size} points, {cycles} cycles")
    if one:
        result.assumptions.append("points numbered from 1 (point 0 unused)")
    return result


def _cycles(p, one: bool) -> str:
    cycles = p.cyclic_form
    if not cycles:
        return "()"
    return "".join("(" + " ".join(str(v) for v in c) + ")" for c in cycles)


@operation("algebra", "permutation group from generators (or named: symmetric, alternating, cyclic, dihedral): order, "
                      "abelian, cyclic, solvable, centre; order checked by enumerating the group")
def group(args: dict, ctx) -> Result:
    """generators (list of permutations) or named ('symmetric' | 'alternating' | 'cyclic' | 'dihedral') + n,
    element (optional permutation: membership)"""
    from sympy.combinatorics import PermutationGroup
    from sympy.combinatorics.named_groups import AlternatingGroup, CyclicGroup, DihedralGroup, SymmetricGroup

    named = str(args.get("named") or "").lower()
    if named:
        n = int(args.get("n") or 3)
        families = {"symmetric": SymmetricGroup, "alternating": AlternatingGroup, "cyclic": CyclicGroup,
                    "dihedral": DihedralGroup}
        if named not in families:
            raise MathLabError(f"named: one of {', '.join(families)} (or give generators)")
        G = families[named](n)
    else:
        gens = [_permutation(g) for g in (args.get("generators") or [])]
        if not gens:
            raise MathLabError("give generators or named + n")
        size = max(g.size for g in gens)
        gens = [_permutation(g, size) for g in (args.get("generators") or [])]
        G = PermutationGroup(gens)
    order = G.order()
    data = {"order": order, "degree": G.degree, "abelian": G.is_abelian, "cyclic": G.is_cyclic,
            "solvable": G.is_solvable, "centre_order": G.center().order(),
            "generators": [_cycles(g, False) for g in G.generators]}
    result = Result(value=data, method="SymPy (Schreier-Sims)")
    if args.get("element"):
        data["contains_element"] = G.contains(_permutation(args["element"], G.degree))
    if order <= 50000:
        elements = {G.identity}
        frontier = [G.identity]
        while frontier:
            new = []
            for e in frontier:
                for g in G.generators:
                    h = e * g
                    if h not in elements:
                        elements.add(h)
                        new.append(h)
            frontier = new
        result.check("group enumerated by closure under the generators", len(elements) == order,
                     f"{len(elements)} elements")
        if G.is_abelian:
            result.check("every pair of generators commutes", all(a * b == b * a for a in G.generators
                                                                  for b in G.generators), "commutation")
    else:
        result.check("enumeration", None, "group too large to enumerate (> 50000)")
    result.notes.append("permutations act on points 0..n-1; for presentations and larger structure use GAP (math_cas)")
    return result


@operation("algebra", "finite field GF(p^n): irreducibility of the modulus, element sum / product / inverse / power "
                      "/ multiplicative order; inverses multiplied back, orders checked by Lagrange")
def finite_field(args: dict, ctx) -> Result:
    """p (prime), modulus (irreducible polynomial in 'x' of degree n; omit for GF(p)), a, b (elements as
    polynomials in x or integers), kind ('add' | 'mul' | 'inverse' | 'power' | 'order'), exponent"""
    sp = sympy()
    p = int(args.get("p") or 0)
    if not sp.isprime(p):
        raise MathLabError("p must be a prime")
    x = sp.Symbol("x")
    modulus = sp.Poly(expr(args.get("modulus") or "x"), x, modulus=p)
    n = modulus.degree()
    irreducible = modulus.is_irreducible
    if not irreducible:
        raise MathLabError(f"the modulus is reducible over GF({p}): {sp.factor(modulus.as_expr(), modulus=p)}")

    def element(value):
        return sp.Poly(expr(value if value is not None else 0), x, modulus=p).rem(modulus)

    a, b = element(args.get("a")), element(args.get("b") if args.get("b") is not None else 0)
    kind = str(args.get("kind") or "mul")
    size = p ** n
    result = Result(method="SymPy polynomial arithmetic modulo p and the modulus",
                    assumptions=[f"GF({p}^{n}) = GF({p})[x] / ({modulus.as_expr()})"])
    one = sp.Poly(1, x, modulus=p)
    if kind == "add":
        value = (a + b).rem(modulus)
        result.check("(a + b) - b = a", ((value - b).rem(modulus) - a).is_zero, "subtracted back")
    elif kind == "mul":
        value = (a * b).rem(modulus)
        if not b.is_zero:
            inv_b = _field_power(b, size - 2, modulus)
            result.check("(a * b) * b^-1 = a", ((value * inv_b).rem(modulus) - a).is_zero, "divided back")
    elif kind == "inverse":
        if a.is_zero:
            raise MathLabError("0 has no inverse")
        if n == 1:
            value = sp.Poly(sp.mod_inverse(int(a.as_expr()) % p, p), x, modulus=p)
        else:
            value = sp.Poly(sp.invert(a.as_expr(), modulus.as_expr(), modulus=p), x, modulus=p)
        result.check("a * a^-1 = 1", ((a * value).rem(modulus) - one).is_zero, "multiplied back")
        result.check("a^(p^n - 2) (Fermat) gives the same inverse", (_field_power(a, size - 2, modulus) - value).is_zero,
                     "independent method")
    elif kind == "power":
        e = int(given(args, "exponent", 1))
        if e < 0 and a.is_zero:
            raise MathLabError("0 has no negative powers")
        # a^-k = (a^-1)^k with a^-1 = a^(p^n - 2); the square-and-multiply loop alone would return 1 for e < 0
        value = _field_power(_field_power(a, size - 2, modulus), -e, modulus) if e < 0 else _field_power(a, e, modulus)
        if a.is_zero:
            reduced = one if e == 0 else a
        else:
            reduced = _field_power(a, e % (size - 1), modulus)
        result.check("exponent reduced modulo p^n - 1 (Lagrange)", (value - reduced).is_zero, "same power")
    elif kind == "order":
        if a.is_zero:
            raise MathLabError("0 has no multiplicative order")
        order = next(d for d in sorted(sp.divisors(size - 1)) if (_field_power(a, d, modulus) - one).is_zero)
        value = order
        result.check("the order divides p^n - 1 (Lagrange)", (size - 1) % order == 0, f"{size - 1} / {order}")
        result.notes.append("primitive element (generator)" if order == size - 1 else "not a primitive element")
    else:
        raise MathLabError("kind: add, mul, inverse, power or order")
    result.value = {"value": _canonical(value, p) if hasattr(value, "as_expr") else value, "field_size": size}
    return result


def _canonical(poly, p: int):
    """An element with coefficients 0..p-1 (SymPy prints the symmetric range -p/2..p/2)."""
    sp = sympy()
    coefficients = [int(c) % p for c in poly.all_coeffs()]
    degree = len(coefficients) - 1
    return sum((c * poly.gen ** (degree - k) for k, c in enumerate(coefficients)), sp.Integer(0))


def _field_power(a, e: int, modulus):
    sp = sympy()
    result = sp.Poly(1, modulus.gen, modulus=modulus.get_modulus())
    base = a.rem(modulus)
    while e > 0:
        if e & 1:
            result = (result * base).rem(modulus)
        base = (base * base).rem(modulus)
        e >>= 1
    return result


@operation("algebra", "Galois group of an irreducible polynomial over Q (degree up to 6), checked against the "
                      "discriminant (square <=> even permutations only)")
def galois_group(args: dict, ctx) -> Result:
    """expression (polynomial), variable"""
    sp = sympy()
    from sympy.polys.numberfields.galoisgroups import galois_group as compute

    f = expr(args.get("expression"))
    x = symbols_of(args.get("variable"))[0] if args.get("variable") else free_symbols(f)[0]
    poly = sp.Poly(f, x)
    if not poly.is_irreducible:
        raise MathLabError(f"the polynomial is reducible over Q: {sp.factor(f)}; give an irreducible factor")
    G, alternating = compute(poly, by_name=True)
    discriminant = sp.discriminant(poly)
    square = sp.sqrt(discriminant).is_rational
    result = Result(value={"group": str(G), "contained_in_alternating_group": alternating,
                           "discriminant": discriminant, "degree": poly.degree()},
                    method="SymPy galois_group (resolvents, Stauduhar)")
    result.check("discriminant is a square <=> group inside A_n", bool(square) == bool(alternating),
                 f"discriminant {discriminant} {'is' if square else 'is not'} a rational square")
    return result

