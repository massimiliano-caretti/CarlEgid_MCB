"""
Step-by-step checking: a derivation written like a teacher (by the model or by a student) is verified step by step
by the CAS. Each step must be EQUIVALENT to the previous one:

  - expressions: the same function (difference simplifies to 0, or equal at random points);
  - equations / inequalities: the same solution set (solveset in the declared domain); an equation multiplied by an
    expression that can vanish, a squared equation, a logarithm taken... is flagged (it can add or lose solutions);
  - a step that cannot be decided is declared "unverifiable", never passed silently.

Optionally the final answer is compared with the CAS's own result for the starting problem (second check).
"""

from __future__ import annotations

from carlegid_math import operation
from carlegid_math.core import (MIN_SAMPLE_POINTS, RELATION, SAMPLE_POINTS, SAMPLE_SEED, MathLabError, Result, expr,
                                finite_members, free_symbols, parameter_points, relation, same_function, same_members,
                                sympy)


def _same_sets_at_points(before, after, x, parameters, domain, digits: int) -> tuple[bool | None, str]:
    """Two equations in x with parameters have the same solution set at random rational parameter values (fixed
    seed): the first values where the concrete sets differ are the counterexample."""
    sp = sympy()
    checked = 0
    for point in parameter_points(parameters):
        try:
            first = finite_members(sp.solveset(before.subs(point), x, domain), digits)
            second = finite_members(sp.solveset(after.subs(point), x, domain), digits)
        except (ArithmeticError, NotImplementedError, TypeError, ValueError, AttributeError):
            continue
        if first is None or second is None:
            continue                            # not a finite set at this point (or a pole): another point
        if not same_members(first, second, digits):
            where = ", ".join(f"{p} = {v}" for p, v in point.items())
            shown = [", ".join(f"{complex(v).real:.10g}" if abs(complex(v).imag) < 1e-12 else str(v) for v in s)
                     for s in (first, second)]
            return False, (f"different solution sets at {where}: {{{shown[0]}}} -> {{{shown[1]}}} (random rational "
                           f"parameter values, seed {SAMPLE_SEED})")
        checked += 1
        if checked >= SAMPLE_POINTS:
            break
    if checked < MIN_SAMPLE_POINTS:
        return None, f"solution sets not comparable at random parameter values ({checked} usable points)"
    return True, (f"numeric: the same solution set at {checked} random rational parameter values (seed "
                  f"{SAMPLE_SEED})")


def _parse(text: str, variables, real: bool):
    if RELATION.search(text.replace("**", "")):
        return relation(text, variables, real), True
    return expr(text, variables, real), False


@operation("steps", "verify a derivation step by step: each step equivalent to the previous one (same expression or "
                    "same solution set), the first wrong step pointed out, unverifiable steps declared")
def verify_steps(args: dict, ctx) -> Result:
    """steps (list of expressions or equations, in order), variables (optional), domain ('real' default | 'complex'),
    final (optional: the claimed final answer for equations, e.g. 'x = 2' or '{2, 3}')"""
    sp = sympy()
    raw = [str(s) for s in args.get("steps") or []]
    if len(raw) < 2:
        raise MathLabError("give at least two steps")
    domain = sp.S.Complexes if str(args.get("domain") or "real").startswith("c") else sp.S.Reals
    real = domain == sp.S.Reals
    names = [str(v) for v in args.get("variables") or []]
    parsed = [_parse(s, names, real) for s in raw]
    if len({kind for _e, kind in parsed}) > 1:
        raise MathLabError("mixing expressions and equations: write every step as an equation, or every step as an "
                           "expression")
    equations = parsed[0][1]
    variables = [sp.Symbol(n, real=True) if real else sp.Symbol(n) for n in names] or free_symbols(
        *[e for e, _k in parsed])
    rows = []
    result = Result(method="SymPy equivalence of consecutive steps")
    first_wrong = None
    for k in range(1, len(parsed)):
        before, after = parsed[k - 1][0], parsed[k][0]
        if equations:
            if len(variables) != 1:
                verdict, detail = None, "several unknowns: equivalence of systems is not checked step by step"
            else:
                x = variables[0]
                try:
                    s1, s2 = sp.solveset(before, x, domain), sp.solveset(after, x, domain)
                    same = s1 == s2 or sp.simplify(s1.symmetric_difference(s2)) == sp.EmptySet
                    verdict = True if same else False
                    detail = f"solution sets {sp.sstr(s1)} -> {sp.sstr(s2)}"
                    if not same:
                        extra = sp.Complement(s2, s1)
                        lost = sp.Complement(s1, s2)
                        detail += (f"; gained {sp.sstr(extra)}" if extra != sp.EmptySet else "") + \
                                  (f"; lost {sp.sstr(lost)}" if lost != sp.EmptySet else "")
                    if isinstance(s1, sp.ConditionSet) or isinstance(s2, sp.ConditionSet):
                        verdict, detail = None, "solution sets not computable in closed form"
                    parameters = [s for s in free_symbols(before, after) if s != x]
                    if parameters and not same:
                        # with parameters the symbolic sets rarely compare ({(c-b)/a} ∩ R vs {-(b-c)/a} ∩ R):
                        # compared again at random rational values of the parameters
                        verdict, detail = _same_sets_at_points(before, after, x, parameters, domain, ctx.digits)
                except (NotImplementedError, TypeError, ValueError) as exc:
                    verdict, detail = None, f"undecidable: {exc}"
        else:
            verdict, detail = same_function(before, after, variables, ctx.digits)
        status = "equivalent" if verdict else "NOT equivalent" if verdict is False else "unverifiable"
        rows.append({"step": k + 1, "from": raw[k - 1], "to": raw[k], "verdict": status, "detail": detail})
        result.check(f"step {k} -> {k + 1}", verdict, detail)
        if verdict is False and first_wrong is None:
            first_wrong = k + 1
    result.value = {"steps": rows, "first_wrong_step": first_wrong, "all_equivalent": first_wrong is None and
                    all(r["verdict"] == "equivalent" for r in rows)}
    if args.get("final") and equations and len(variables) == 1:
        x = variables[0]
        own = sp.solveset(parsed[0][0], x, domain)
        text = str(args["final"]).strip()
        if text.startswith("{"):
            claimed = sp.FiniteSet(*[expr(v, names, real) for v in text.strip("{}").split(",") if v.strip()])
        else:
            claimed = sp.solveset(relation(text, names, real), x, domain)
        result.check("the final answer = the CAS's solution of the first step", claimed == own,
                     f"claimed {sp.sstr(claimed)}, CAS {sp.sstr(own)}")
    if any(r["verdict"] == "unverifiable" for r in rows):
        result.notes.append("some steps could not be verified by the CAS: they are declared, not assumed correct")
    return result
