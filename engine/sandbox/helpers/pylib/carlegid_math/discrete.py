"""
Discrete mathematics and combinatorics: counting (permutations, combinations with / without repetition,
arrangements, Stirling and Bell numbers, integer partitions, derangements, Catalan numbers, multinomials),
recurrences (closed form by SymPy rsolve), generating functions, inclusion-exclusion.

Checks: small cases enumerated by brute force with itertools; closed forms of recurrences compared with the
recurrence iterated term by term; generating-function coefficients compared with the sequence; inclusion-exclusion
compared with the union of explicit sets when they are given.
"""

from __future__ import annotations

import itertools
import math

from carlegid_math import operation
from carlegid_math.core import MathLabError, Result, expr, latex, sympy

BRUTE_FORCE_LIMIT = 200_000


def _brute(kind: str, n: int, k: int) -> int | None:
    """The count by enumeration (None when too large to enumerate)."""
    items = range(n)
    try:
        if kind == "permutations":
            total = math.perm(n, k)
            generator = itertools.permutations(items, k)
        elif kind == "combinations":
            total = math.comb(n, k)
            generator = itertools.combinations(items, k)
        elif kind == "combinations_with_repetition":
            total = math.comb(n + k - 1, k)
            generator = itertools.combinations_with_replacement(items, k)
        elif kind == "arrangements_with_repetition":
            total = n ** k
            generator = itertools.product(items, repeat=k)
        elif kind == "derangements":
            total = math.factorial(n)
            generator = (p for p in itertools.permutations(items) if all(p[i] != i for i in range(n)))
        elif kind == "partitions":
            return None if n > 60 else _partitions_count(n)
        else:
            return None
    except ValueError:
        return None
    if total > BRUTE_FORCE_LIMIT:
        return None
    return sum(1 for _ in generator)


def _partitions_count(n: int) -> int:
    ways = [1] + [0] * n
    for part in range(1, n + 1):
        for total in range(part, n + 1):
            ways[total] += ways[total - part]
    return ways[n]


@operation("discrete", "counting: permutations, combinations (also with repetition), arrangements, derangements, "
                       "Stirling (1st / 2nd kind), Bell, Catalan, integer partitions, multinomial; small cases "
                       "enumerated as a check")
def count(args: dict, ctx) -> Result:
    """kind, n, k (when needed), parts (multinomial: list of group sizes)"""
    sp = sympy()
    from sympy.functions.combinatorial.numbers import stirling

    kind = str(args.get("kind") or "")
    n = int(args.get("n") or 0)
    k = int(args.get("k") or 0)
    formulas = {
        "permutations": (lambda: sp.ff(n, k), f"n!/(n-k)! = {n}!/({n}-{k})!"),
        "combinations": (lambda: sp.binomial(n, k), f"C({n}, {k})"),
        "combinations_with_repetition": (lambda: sp.binomial(n + k - 1, k), f"C({n}+{k}-1, {k})"),
        "arrangements_with_repetition": (lambda: sp.Integer(n) ** k, f"{n}^{k}"),
        "derangements": (lambda: sp.subfactorial(n), f"!{n}"),
        "stirling2": (lambda: stirling(n, k, kind=2), f"S({n}, {k})"),
        "stirling1": (lambda: stirling(n, k, kind=1, signed=False), f"[{n}, {k}] (unsigned)"),
        "bell": (lambda: sp.bell(n), f"B_{n}"),
        "catalan": (lambda: sp.catalan(n), f"C_{n}"),
        "partitions": (lambda: sp.functions.combinatorial.numbers.partition(n), f"p({n})"),
        "multinomial": (lambda: sp.factorial(sum(args.get("parts") or [])) /
                        sp.prod([sp.factorial(p) for p in args.get("parts") or []]), "multinomial"),
    }
    if kind not in formulas:
        raise MathLabError(f"kind: one of {', '.join(formulas)}")
    function, formula = formulas[kind]
    value = sp.Integer(function())
    result = Result(value=value, latex=f"{formula} = {value}", method="SymPy combinatorial functions")
    brute = _brute(kind, n, k)
    if brute is not None:
        result.check("enumeration of every case (itertools)", brute == value, f"{brute} enumerated")
    elif kind == "stirling2" and n <= 10:
        surjections = sum((-1) ** j * math.comb(k, j) * (k - j) ** n for j in range(k + 1))
        result.check("inclusion-exclusion over surjections / k!", surjections // math.factorial(k) == value,
                     "independent formula")
    elif kind == "bell" and n <= 25:
        result.check("sum of Stirling numbers S(n, k)", sum(stirling(n, j, kind=2) for j in range(n + 1)) == value,
                     "independent formula")
    elif kind == "catalan":
        result.check("C(2n, n) / (n + 1)", math.comb(2 * n, n) // (n + 1) == value, "independent formula")
    elif kind == "multinomial":
        parts = args.get("parts") or []
        product = 1
        remaining = sum(parts)
        for p in parts:
            product *= math.comb(remaining, p)
            remaining -= p
        result.check("product of binomial coefficients", product == value, "independent formula")
    else:
        result.check("enumeration", None, "too many cases to enumerate")
    return result


@operation("discrete", "linear recurrence a(n) in closed form (SymPy rsolve), checked by iterating the recurrence")
def recurrence(args: dict, ctx) -> Result:
    """equation ('a(n) = a(n-1) + a(n-2)' or 'a(n+2) - 5*a(n+1) + 6*a(n) = 0'), initial ({"a(0)": 0, "a(1)": 1}),
    function ('a'), variable ('n')"""
    import re

    sp = sympy()
    name = str(args.get("function") or "a")
    n = sp.Symbol(str(args.get("variable") or "n"), integer=True)
    a = sp.Function(name)
    from sympy.parsing.sympy_parser import parse_expr

    local = {name: a, n.name: n}
    text = str(args.get("equation")).replace("^", "**")
    left, _, right = text.partition("=")
    equation = parse_expr(left, local_dict=local) - (parse_expr(right, local_dict=local) if right else 0)
    initial = {}
    for key, value in (args.get("initial") or {}).items():
        index = int(re.search(r"\((-?\d+)\)", str(key)).group(1))
        initial[a(index)] = expr(value)
    closed = sp.rsolve(equation, a(n), initial or None)
    if closed is None:
        raise MathLabError("no closed form found by rsolve (try generating functions or the numeric iteration)")
    closed = sp.simplify(closed)
    result = Result(value=closed, latex=f"{name}(n) = {latex(closed)}", method="SymPy rsolve (characteristic roots)")
    if initial:
        shifts = sorted({arg.args[0] - n for arg in equation.atoms(sp.Function) if arg.func == a})
        highest = shifts[-1]
        solved = sp.solve(equation, a(n + highest))[0]
        terms = {int(k.args[0]): v for k, v in initial.items()}
        start = max(terms) + 1
        for m in range(start, start + 12):
            base = m - highest
            terms[m] = solved.subs({a(n + s): terms.get(base + s) for s in shifts if s != highest}).subs(n, base)
        compared = [m for m in sorted(terms) if m >= min(terms)][:15]
        ok = all(sp.simplify(closed.subs(n, m) - terms[m]) == 0 for m in compared)
        result.check(f"closed form vs the recurrence iterated ({len(compared)} terms)", ok, "same terms")
        result.value = {"closed_form": closed, "first_terms": [terms[m] for m in compared[:10]]}
    else:
        residual = sp.simplify(equation.subs(a(n), closed).subs({f: closed.subs(n, f.args[0]) for f in
                                                                 equation.atoms(sp.Function) if f.func == a}))
        result.check("general solution substituted into the recurrence", residual == 0, "residual 0")
    return result


@operation("discrete", "generating function: coefficients of a power series (ordinary or exponential) and the "
                       "rational generating function of a sequence, cross-checked term by term")
def generating_function(args: dict, ctx) -> Result:
    """expression (generating function in x) and terms (number of coefficients), exponential (true for EGF);
    or sequence (list of first terms) to find a rational generating function"""
    sp = sympy()
    x = sp.Symbol("x")
    terms = int(args.get("terms") or 10)
    if args.get("expression"):
        f = expr(args["expression"])
        series = sp.series(f, x, 0, terms).removeO()
        coefficients = [series.coeff(x, k) for k in range(terms)]
        if args.get("exponential"):
            coefficients = [c * sp.factorial(k) for k, c in enumerate(coefficients)]
        result = Result(value={"coefficients": coefficients}, method="SymPy series", latex=latex(f))
        derivatives = [sp.diff(f, x, k).subs(x, 0) / (1 if args.get("exponential") else sp.factorial(k))
                       for k in range(min(terms, 8))]
        result.check("coefficients by repeated differentiation at 0", all(sp.simplify(c - d) == 0 for c, d in
                                                                         zip(coefficients, derivatives)), "Taylor")
        return result
    sequence = [expr(v) for v in (args.get("sequence") or [])]
    if len(sequence) < 4:
        raise MathLabError("give at least 4 terms of the sequence (or an expression)")
    coefficients = _find_recurrence(sequence)
    if not coefficients:
        raise MathLabError("no linear recurrence with constant coefficients fits these terms")
    order = len(coefficients)
    denominator = 1 - sum(c * x ** (i + 1) for i, c in enumerate(coefficients))
    numerator = sp.expand(sum(sequence[i] * x ** i for i in range(order)) * denominator)
    numerator = sum(numerator.coeff(x, i) * x ** i for i in range(order))
    gf = sp.simplify(numerator / denominator)
    result = Result(value={"recurrence": "a(n) = " + " + ".join(f"{sp.sstr(c)}*a(n-{i + 1})" for i, c in
                                                                 enumerate(coefficients)),
                           "generating_function": gf}, method="linear recurrence fitted on the terms",
                    latex=latex(gf))
    back = sp.series(gf, x, 0, len(sequence)).removeO()
    ok = all(back.coeff(x, k) == sequence[k] for k in range(len(sequence)))
    result.check("series of the generating function reproduces every given term", ok, f"{len(sequence)} terms")
    if len(sequence) < 2 * order + 2:
        result.notes.append("few terms for this order: the fit is a conjecture, give more terms to confirm it")
    return result


def _find_recurrence(sequence) -> list:
    sp = sympy()
    for order in range(1, len(sequence) // 2 + 1):
        rows = [[sequence[i + j] for j in range(order - 1, -1, -1)] for i in range(len(sequence) - order)]
        rhs = [sequence[i + order] for i in range(len(sequence) - order)]
        M, b = sp.Matrix(rows), sp.Matrix(rhs)
        try:
            solution, params = M.gauss_jordan_solve(b)
        except ValueError:
            continue
        if params.shape[0] == 0 and (M * solution - b).is_zero_matrix:
            return list(solution)
    return []


@operation("discrete", "inclusion-exclusion |A1 u ... u An| from the sizes of the intersections, or from explicit "
                       "sets (then also checked by computing the union)")
def inclusion_exclusion(args: dict, ctx) -> Result:
    """sets (explicit lists) or sizes ({"A": 10, "B": 8, "A&B": 3, ...} with every intersection)"""
    if args.get("sets"):
        sets = {k: set(v) for k, v in args["sets"].items()} if isinstance(args["sets"], dict) else \
            {f"A{i + 1}": set(v) for i, v in enumerate(args["sets"])}
        names = list(sets)
        total = 0
        terms = []
        for r in range(1, len(names) + 1):
            for group in itertools.combinations(names, r):
                size = len(set.intersection(*(sets[g] for g in group)))
                total += (-1) ** (r + 1) * size
                terms.append(f"{'+' if r % 2 else '-'}|{'&'.join(group)}| = {size}")
        result = Result(value={"union_size": total, "terms": terms}, method="inclusion-exclusion")
        union = len(set().union(*sets.values()))
        result.check("size of the union computed directly", union == total, f"{union}")
        return result
    sizes = {str(k).replace(" ", ""): int(v) for k, v in (args.get("sizes") or {}).items()}
    names = [k for k in sizes if "&" not in k]
    total, missing = 0, []
    for r in range(1, len(names) + 1):
        for group in itertools.combinations(names, r):
            key = "&".join(group)
            alternatives = ["&".join(p) for p in itertools.permutations(group)]
            found = next((sizes[a] for a in alternatives if a in sizes), None)
            if found is None:
                if r > 1:
                    missing.append(key)
                continue
            total += (-1) ** (r + 1) * found
    if missing:
        raise MathLabError(f"missing intersection sizes: {', '.join(missing)} (write 0 when empty)")
    result = Result(value={"union_size": total}, method="inclusion-exclusion")
    feasible = all(sizes[k] <= min(sizes[p] for p in k.split("&")) for k in sizes if "&" in k)
    result.check("every intersection is at most its smallest set (consistency)", feasible, "sizes consistent")
    return result
