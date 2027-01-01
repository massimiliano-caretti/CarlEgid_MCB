"""
Helper run in the agent's Python environment (not in the engine): the computations of the `math` tool.

SymPy (and pint for units) live in the agent environment only, so the engine runs this script in the task sandbox
(network off, nothing of the user's readable) with one JSON request and reads one JSON answer back.

Operations
  solve           equations / inequalities / systems: exact first (solveset / solve), numeric (nsolve from several
                  starting points) when no closed form exists or when numeric=true. EVERY solution is substituted back
                  into EVERY equation: kept only when the residual simplifies to 0 (exact check) or is numerically
                  zero (numeric check); a solution that fails the check (an extraneous root) is reported and dropped.
                  Infinite families (e.g. 2*n*pi) are checked on some of their members; inequality sets on sample points.
  evaluate        an expression, optionally with values substituted: exact value + decimal value
  simplify, expand, factor
                  the rewritten form, checked equal to the original (difference simplifies to 0, or random points)
  differentiate   derivative (order n, one or more variables), checked against a numeric derivative when univariate
  integrate       indefinite (checked by differentiating the result) or definite (checked by numeric quadrature)
  limit           one-sided or two-sided, checked by evaluating close to the point
  series          Taylor / Laurent expansion around a point to order n, checked close to the point
  convert_units   a quantity with units converted with pint (dimension check; offset units like degC handled)

Every step carries a LaTeX formula so the model can show it rendered (KaTeX in the interface).

Usage:
    python math_engine.py '<json request>'
The answer is the last stdout line: "CARLEGID_MATH_RESULT {json}".
"""

from __future__ import annotations

import json
import os
import random
import re
import sys

# The random-rational sampler shared with the mathematical laboratory (pylib/carlegid_sampling.py): this script runs
# with -I (its own folder is not on the path), so the library folder is added explicitly.
PYLIB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pylib")
if PYLIB not in sys.path:
    sys.path.insert(0, PYLIB)

from carlegid_sampling import sample_points  # noqa: E402

MARKER = "CARLEGID_MATH_RESULT "
MAX_EXPRESSION_CHARS = 4000
MAX_EQUATIONS = 12
MAX_NUMERIC_STARTS = 41
FAMILY_MEMBERS = (0, 1, -1, 2)             # members of an infinite solution family that are checked
# Words that have no place in a formula: the sandbox is the real protection, this keeps the errors readable
FORBIDDEN = re.compile(r"__|\b(import|lambda|exec|eval|open|getattr|setattr|globals|locals|compile|input|os|sys)\b")
UNICODE = {"−": "-", "×": "*", "·": "*", "÷": "/", "π": "pi", "√": "sqrt", "²": "**2", "³": "**3", "∞": "oo",
           "≤": "<=", "≥": ">=", "≠": "!=", "^": "**"}
RELATION = re.compile(r"(<=|>=|!=|==|=|<|>)")


class MathError(ValueError):
    """A request the helper cannot compute (bad expression, unsupported operation...)."""


def reply(payload: dict) -> None:
    print(MARKER + json.dumps(payload, ensure_ascii=False, default=str))


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #

def _clean(text: str) -> str:
    text = str(text or "").strip()
    if not text:
        raise MathError("empty expression")
    if len(text) > MAX_EXPRESSION_CHARS:
        raise MathError(f"expression longer than {MAX_EXPRESSION_CHARS} characters")
    for old, new in UNICODE.items():
        text = text.replace(old, new)
    if FORBIDDEN.search(text):
        raise MathError(f"not a formula: {text[:80]}")
    return text


class Parser:
    def __init__(self, sp, variables: list[str]):
        from sympy.parsing.sympy_parser import (convert_xor, function_exponentiation, implicit_application,
                                                implicit_multiplication, standard_transformations)

        self.sp = sp
        self.transformations = standard_transformations + (implicit_multiplication, implicit_application,
                                                           function_exponentiation, convert_xor)
        self.local = {"ln": sp.log, "E": sp.E, "I": sp.I, "oo": sp.oo, "pi": sp.pi}
        if "e" not in variables:
            self.local["e"] = sp.E                    # e^x means the exponential unless "e" is a declared variable
        for name in variables:
            self.local[name] = sp.Symbol(name)

    def expr(self, text: str):
        from sympy.parsing.sympy_parser import parse_expr

        cleaned = _clean(text)
        try:
            return parse_expr(cleaned, local_dict=dict(self.local), transformations=self.transformations,
                              evaluate=True)
        except Exception as exc:                      # SyntaxError, TokenError, TypeError of a bad formula
            raise MathError(f"cannot read '{text}': {type(exc).__name__}: {exc}") from exc

    def relation(self, text: str):
        """An equation (=, ==), an inequality or a bare expression (meaning expression = 0)."""
        sp = self.sp
        cleaned = _clean(text)
        parts = RELATION.split(cleaned)
        if len(parts) == 1:
            return sp.Eq(self.expr(cleaned), 0)
        if len(parts) != 3:
            raise MathError(f"one relation per equation please (=, <, <=, >, >=, !=): {text}")
        left, operator, right = parts
        left, right = self.expr(left), self.expr(right)
        return {"=": sp.Eq, "==": sp.Eq, "<": sp.Lt, "<=": sp.Le, ">": sp.Gt, ">=": sp.Ge,
                "!=": sp.Ne}[operator](left, right, evaluate=False)


# --------------------------------------------------------------------------- #
# Checks
# --------------------------------------------------------------------------- #

def _tolerance(digits: int) -> float:
    return 10.0 ** (-max(6, min(digits, 30) - 5))


def residual_check(sp, residual, digits: int) -> tuple[str, str]:
    """("exact" | "numeric" | "failed" | "unknown", detail) for a residual that should be 0."""
    try:
        simplified = sp.simplify(residual)
    except Exception:
        simplified = residual
    if simplified == 0:
        return "exact", "0"
    if getattr(simplified, "free_symbols", None):
        return residual_at_points(sp, simplified, digits)
    try:
        value = complex(sp.N(simplified, max(digits, 30)))
    except (TypeError, ValueError):
        return "unknown", sp.sstr(simplified)
    size = abs(value)
    if size <= _tolerance(digits):
        return "numeric", f"|residual| = {size:.2e}"
    return "failed", f"residual = {sp.sstr(sp.N(simplified, 8))}"


PARAMETER_POINTS = 3                       # random parameter values a symbolic result is checked at


def parameter_points(sp, symbols, count: int = PARAMETER_POINTS):
    """
    Random values for the free symbols a result still has (its parameters), so that a symbolic result can be
    checked numerically: the shared sampler (pylib/carlegid_sampling.py, also used by the mathematical laboratory)
    with its fixed seed, exact rationals, positive unless the symbol is declared negative or non-positive (parameters
    are mostly lengths, rates, masses, and a negative value would put many closed forms on another branch), small
    integers for integer symbols. Up to count * ATTEMPTS points: the caller skips the poles and stops at `count`.
    """
    return sample_points(sp, symbols, count, positive=True)


def _shown(sp, values: dict) -> str:
    return ", ".join(f"{symbol} = {sp.sstr(value)}" for symbol, value in values.items())


def residual_at_points(sp, residual, digits: int) -> tuple[str, str]:
    """
    A residual that still has free symbols (parameters, free unknowns of a family) and did not simplify to 0: it is
    substituted with random rational values (exact arithmetic first, then numeric within the tolerance). Zero at
    every evaluable point (at least two) -> "numeric"; a point where it is not zero -> "unknown" (the result may
    hold only for some parameter values: never a rejection on samples alone).
    """
    zeros, exact = 0, 0
    for values in parameter_points(sp, residual.free_symbols):
        try:
            at = residual.subs(values)
            if at.has(sp.zoo, sp.nan, sp.oo, -sp.oo):
                continue                                    # a pole of the residual: skipped, another point drawn
            if sp.simplify(at) == 0:
                zeros, exact = zeros + 1, exact + 1
            else:
                size = abs(complex(sp.N(at, max(digits, 30))))
                if size != size or size == float("inf"):
                    continue
                if size > _tolerance(digits):
                    return "unknown", f"not zero at {_shown(sp, values)} (|residual| = {size:.2e})"
                zeros += 1
        except (TypeError, ValueError, ArithmeticError):
            continue
        if zeros >= PARAMETER_POINTS:
            break
    if zeros >= 2:
        return "numeric", f"zero at {zeros} random rational values of the free symbols ({exact} exactly)"
    return "unknown", sp.sstr(residual)


def check_at_points(sp, parameters, check, digits: int) -> tuple[str, str]:
    """
    check(values) -> (outcome, detail) at random rational parameter values; the worst outcome decides, but a
    disagreement on samples is reported as "unknown" when another sample agreed (a branch of the parameters). A
    point where the check cannot be evaluated (an exception: a pole, outside the domain) is skipped and another one
    drawn.
    """
    rank = {"exact": 0, "numeric": 1, "unknown": 2, "failed": 3}
    outcomes, skipped = [], []
    for values in parameter_points(sp, parameters):
        try:
            outcome, detail = check(values)
        except (TypeError, ValueError, ArithmeticError) as exc:
            skipped.append(f"{_shown(sp, values)}: not evaluable: {exc}")
            continue
        outcomes.append((outcome, f"{_shown(sp, values)}: {detail}"))
        if len(outcomes) >= PARAMETER_POINTS:
            break
    if not outcomes:
        return "unknown", skipped[0] if skipped else "no points"
    good = [o for o in outcomes if o[0] in ("exact", "numeric")]
    worst = max(outcomes, key=lambda o: rank[o[0]])
    if worst[0] in ("exact", "numeric") and len(good) >= 2:
        return "numeric", f"at {len(good)} random rational parameter values (e.g. {good[0][1]})"
    if worst[0] == "failed" and len(good) == 0:
        return "failed", worst[1]
    return "unknown", worst[1]


def _residuals(sp, equations, solution: dict):
    return [(eq.lhs - eq.rhs).subs(solution) for eq in equations]


def check_solution(sp, equations, solution: dict, digits: int) -> dict:
    """Substitutes one solution into every equation: the worst outcome decides."""
    rank = {"exact": 0, "numeric": 1, "unknown": 2, "failed": 3}
    worst, details = "exact", []
    approximate = any(getattr(value, "has", lambda *_: False)(sp.Float) for value in solution.values())
    for residual in _residuals(sp, equations, solution):
        outcome, detail = residual_check(sp, residual, digits)
        if outcome == "exact" and approximate:       # a decimal root is never more than numerically verified
            outcome, detail = "numeric", f"|residual| < {_tolerance(digits):.0e}"
        details.append(detail)
        if rank[outcome] > rank[worst]:
            worst = outcome
    return {"outcome": worst, "details": details}


def numbers_equal(sp, first, second, symbols, digits: int, points: int = 4) -> tuple[str, str]:
    """Two expressions are the same function: the difference simplifies to 0, or vanishes at random points."""
    try:
        if sp.simplify(first - second) == 0:
            return "exact", "the difference simplifies to 0"
    except Exception:
        pass
    worst = 0.0
    tried = 0
    for values in sample_points(sp, symbols, points):     # the shared sampler, either sign
        try:
            a, b = complex(sp.N(first.subs(values), 30)), complex(sp.N(second.subs(values), 30))
        except (TypeError, ValueError, ZeroDivisionError):
            continue
        if any(v != v or abs(v) == float("inf") for v in (a, b)):
            continue
        worst = max(worst, abs(a - b) / max(1.0, abs(a)))
        tried += 1
        if tried >= points:
            break
    if not tried:
        return "unknown", "could not be compared"
    if worst <= _tolerance(digits):
        return "numeric", f"equal at {tried} random points (relative difference {worst:.1e})"
    return "failed", f"different at random points (relative difference {worst:.1e})"


# --------------------------------------------------------------------------- #
# Operations
# --------------------------------------------------------------------------- #

class Engine:
    def __init__(self, sp, request: dict):
        self.sp = sp
        self.request = request
        self.digits = max(5, min(int(request.get("digits") or 15), 50))
        self.variables = [str(v).strip() for v in (request.get("variables") or []) if str(v).strip()]
        single = str(request.get("variable") or "").strip()
        if single and single not in self.variables:
            self.variables.insert(0, single)
        self.parser = Parser(sp, self.variables)
        self.steps: list[dict] = []
        self.checks: list[dict] = []
        self.warnings: list[str] = []

    # -- helpers -------------------------------------------------------- #
    def latex(self, value) -> str:
        try:
            return self.sp.latex(value)
        except Exception:
            return self.sp.sstr(value)

    def step(self, text: str, value=None, latex: str | None = None) -> None:
        self.steps.append({"text": text, "latex": latex if latex is not None else
                           (self.latex(value) if value is not None else "")})

    def decimal(self, value) -> str:
        try:
            return self.sp.sstr(self.sp.N(value, self.digits))
        except Exception:
            return ""

    def symbols_of(self, *exprs) -> list:
        found = set()
        for expr in exprs:
            found |= getattr(expr, "free_symbols", set())
        return sorted(found, key=lambda s: s.name)

    def main_variable(self, expr):
        if self.variables:
            return self.sp.Symbol(self.variables[0])
        symbols = self.symbols_of(expr)
        if len(symbols) == 1:
            return symbols[0]
        if not symbols:
            raise MathError("the expression has no variable")
        names = ", ".join(s.name for s in symbols)
        raise MathError(f"several variables ({names}): say which one with 'variable'")

    def point(self, key: str, default: str | None = None):
        raw = self.request.get(key)
        if raw is None or str(raw).strip() == "":
            if default is None:
                raise MathError(f"'{key}' is needed for this operation")
            raw = default
        return self.parser.expr(str(raw))

    def result(self, status: str, result_latex: str, result_text: str, **extra) -> dict:
        return {"ok": True, "status": status, "result_latex": result_latex, "result_text": result_text,
                "steps": self.steps, "checks": self.checks, "warnings": self.warnings, **extra}

    # -- solve ---------------------------------------------------------- #
    def solve(self) -> dict:
        sp = self.sp
        texts = self.request.get("equations") or ([self.request["expression"]] if self.request.get("expression") else [])
        if isinstance(texts, str):
            texts = [texts]
        texts = [str(t) for t in texts if str(t).strip()]
        if not texts:
            raise MathError("give the equation(s) in 'equations' (or 'expression')")
        if len(texts) > MAX_EQUATIONS:
            raise MathError(f"at most {MAX_EQUATIONS} equations")
        relations = [self.parser.relation(text) for text in texts]
        unknowns = [sp.Symbol(name) for name in self.variables] or self.symbols_of(*relations)
        if not unknowns:
            raise MathError("no unknown to solve for")
        domain = sp.S.Complexes if str(self.request.get("domain") or "real").lower() == "complex" else sp.S.Reals
        self.step("Problem" if len(relations) == 1 else f"System of {len(relations)} equations",
                  latex=r" \\ ".join(self.latex(r) for r in relations) if len(relations) > 1
                  else self.latex(relations[0]))
        inequalities = [r for r in relations if not isinstance(r, sp.Equality)]
        if inequalities:
            return self._solve_inequality(relations, unknowns)
        equations = relations
        if not self.request.get("numeric"):
            exact = self._solve_exact(equations, unknowns, domain)
            if exact is not None:
                return exact
        return self._solve_numeric(equations, unknowns, domain)

    def _solve_inequality(self, relations, unknowns) -> dict:
        sp = self.sp
        if len(relations) != 1 or len(unknowns) != 1:
            raise MathError("inequalities: one inequality in one variable")
        relation, x = relations[0], unknowns[0]
        solution = sp.solveset(relation, x, domain=sp.S.Reals)
        self.step("Solution set", solution)
        samples = self._set_samples(solution)
        for value in samples:
            holds = relation.subs(x, value)
            outcome = "exact" if holds is sp.true else ("failed" if holds is sp.false else "unknown")
            self.checks.append({"solution": f"{x} = {sp.sstr(value)}", "outcome": outcome,
                                "details": ["the inequality holds" if outcome == "exact" else sp.sstr(holds)]})
        text = f"{x} ∈ {sp.sstr(solution)}"
        return self.result("solved", f"{self.latex(x)} \\in {self.latex(solution)}", text)

    def _set_samples(self, solution) -> list:
        sp = self.sp
        samples = []
        intervals = solution.args if isinstance(solution, sp.Union) else [solution]
        for part in intervals:
            if isinstance(part, sp.Interval):
                low, high = part.start, part.end
                if low.is_finite and high.is_finite:
                    samples.append((low + high) / 2)
                elif low.is_finite:
                    samples.append(low + 1)
                elif high.is_finite:
                    samples.append(high - 1)
                else:
                    samples.append(sp.Integer(0))
            elif isinstance(part, sp.FiniteSet):
                samples += list(part.args)[:3]
        return samples[:6]

    def _solve_exact(self, equations, unknowns, domain):
        """Closed-form solutions (None when there is none and the numeric path must take over)."""
        sp = self.sp
        candidates: list[dict] = []
        families: list = []
        try:
            if len(equations) == 1 and len(unknowns) == 1:
                x = unknowns[0]
                found = sp.solveset(equations[0], x, domain=domain)
                if isinstance(found, sp.FiniteSet):
                    candidates = [{x: value} for value in found]
                elif found is sp.S.EmptySet:
                    candidates = []
                elif isinstance(found, (sp.ImageSet, sp.Union)) and all(
                        isinstance(part, (sp.ImageSet, sp.FiniteSet)) for part in
                        (found.args if isinstance(found, sp.Union) else [found])):
                    families = list(found.args if isinstance(found, sp.Union) else [found])
                else:
                    candidates = [dict(item) for item in sp.solve(equations[0], x, dict=True)]
                    if not candidates:
                        return None
                    if found is not None and isinstance(found, sp.ConditionSet):
                        self.warnings.append("solveset found no complete closed form: solutions from solve()")
            else:
                candidates = [dict(item) for item in sp.solve(equations, unknowns, dict=True)]
                if not candidates:
                    return None
        except NotImplementedError:
            return None
        if domain == sp.S.Reals:
            candidates = [c for c in candidates if all(self._maybe_real(v) for v in c.values())]
        if families:
            return self._family_result(equations, unknowns[0], families)
        if not candidates:
            self.step("No solution in the chosen domain", latex=r"\varnothing")
            return self.result("no_solution", r"\varnothing", "no solution" +
                               (" in the real numbers (try domain=complex)" if domain == sp.S.Reals else ""))
        return self._checked_result(equations, unknowns, candidates, "exact")

    def _maybe_real(self, value) -> bool:
        if value.is_real is not None:
            return bool(value.is_real)
        try:
            number = complex(self.sp.N(value, 30))
        except (TypeError, ValueError):
            return True                                # symbolic (a parameter): kept
        return abs(number.imag) <= _tolerance(self.digits) * max(1.0, abs(number))

    def _family_result(self, equations, x, families) -> dict:
        sp = self.sp
        for family in families:
            members = []
            if isinstance(family, sp.ImageSet):
                variable = family.lamda.variables[0]
                members = [family.lamda.expr.subs(variable, n) for n in FAMILY_MEMBERS]
            else:
                members = list(family.args)
            for value in members:
                check = check_solution(sp, equations, {x: value}, self.digits)
                self.checks.append({"solution": f"{x} = {sp.sstr(value)}", **check})
        union = sp.Union(*families)
        self.step("General solution (n is any integer)", union)
        failed = [c for c in self.checks if c["outcome"] == "failed"]
        status = "check_failed" if failed else "solved"
        n = sp.Symbol("n")
        forms = []
        for family in families:
            if isinstance(family, sp.ImageSet):
                forms.append(f"{x} = {sp.sstr(family.lamda.expr.subs(family.lamda.variables[0], n))}")
            else:
                forms += [f"{x} = {sp.sstr(value)}" for value in family.args]
        return self.result(status, f"{self.latex(x)} \\in {self.latex(union)}",
                           " or ".join(forms) + " (n any integer)")

    def _checked_result(self, equations, unknowns, candidates: list[dict], method: str) -> dict:
        sp = self.sp
        kept, rejected = [], []
        for candidate in candidates:
            check = check_solution(sp, equations, candidate, self.digits)
            label = ", ".join(f"{k} = {sp.sstr(v)}" for k, v in candidate.items())
            self.checks.append({"solution": label, **check})
            (rejected if check["outcome"] == "failed" else kept).append(candidate)
        for candidate in rejected:
            self.warnings.append("rejected (fails the substitution check, e.g. an extraneous root): " +
                                 ", ".join(f"{k} = {sp.sstr(v)}" for k, v in candidate.items()))
        if not kept:
            return self.result("no_solution", r"\varnothing", "no candidate passed the substitution check")
        rows_latex, rows_text, decimals = [], [], []
        for candidate in kept:
            rows_latex.append(r",\ ".join(f"{self.latex(k)} = {self.latex(v)}" for k, v in candidate.items()))
            rows_text.append(", ".join(f"{k} = {sp.sstr(v)}" for k, v in candidate.items()))
            decimals.append(", ".join(f"{k} ≈ {self.decimal(v)}" for k, v in candidate.items()))
        self.step(f"{len(kept)} solution(s) ({method})", latex=r" \quad\text{or}\quad ".join(rows_latex))
        return self.result("solved", r" \quad\text{or}\quad ".join(rows_latex), "; ".join(rows_text),
                           decimals=decimals, method=method)

    def _solve_numeric(self, equations, unknowns, domain) -> dict:
        sp = self.sp
        self.step("No closed form used: numeric solution (nsolve from several starting points)", latex="")
        functions = [eq.lhs - eq.rhs for eq in equations]
        guesses = self.request.get("guess")
        starts: list = []
        if guesses not in (None, [], ""):               # an empty list means "no guess", not an IndexError
            starts = [guesses] if not isinstance(guesses, list) or (len(unknowns) > 1 and
                                                                    not isinstance(guesses[0], list)) else guesses
        if not starts:
            grid = [-10 + 0.5 * i for i in range(MAX_NUMERIC_STARTS)]
            if len(unknowns) == 1:
                starts = grid + ([complex(v, 1) for v in grid[::4]] if domain == sp.S.Complexes else [])
            else:
                rng = random.Random(11)
                starts = [[rng.uniform(-10, 10) for _ in unknowns] for _ in range(MAX_NUMERIC_STARTS)]
        found: list[dict] = []
        seen: set = set()
        system = functions[0] if len(functions) == 1 else functions
        variables = unknowns[0] if len(unknowns) == 1 else unknowns
        for start in starts:
            try:
                root = sp.nsolve(system, variables, start, prec=self.digits, verify=True)
            except Exception:
                continue
            values = [root] if len(unknowns) == 1 else list(root)
            values = [sp.N(v, self.digits) for v in values]
            if domain == sp.S.Reals and any(abs(complex(v).imag) > _tolerance(self.digits) for v in values):
                continue
            values = [sp.re(v) if domain == sp.S.Reals else v for v in values]
            key = tuple(round(complex(v).real, 8) + 1j * round(complex(v).imag, 8) for v in values)
            if key in seen:
                continue
            seen.add(key)
            found.append(dict(zip(unknowns, values)))
        if not found:
            return self.result("no_solution", r"\varnothing",
                               "no root found from the starting points (give 'guess' close to a root)")
        if len(unknowns) == 1:
            found.sort(key=lambda c: complex(list(c.values())[0]).real)
        self.warnings.append("numeric roots: other roots may exist outside the starting points tried")
        return self._checked_result(equations, unknowns, found, "numeric")

    # -- other operations ------------------------------------------------ #
    def expression(self):
        text = self.request.get("expression")
        if not text:
            raise MathError("give the 'expression'")
        return self.parser.expr(str(text))

    def substitutions(self) -> dict:
        given = self.request.get("substitutions") or {}
        if not isinstance(given, dict):
            raise MathError("'substitutions' must be an object like {\"x\": \"2\"}")
        return {self.sp.Symbol(str(k)): self.parser.expr(str(v)) for k, v in given.items()}

    def evaluate(self) -> dict:
        sp = self.sp
        expr = self.expression()
        values = self.substitutions()
        self.step("Expression", expr)
        if values:
            self.step("Substitute " + ", ".join(f"{k} = {sp.sstr(v)}" for k, v in values.items()),
                      latex=r",\ ".join(f"{self.latex(k)} = {self.latex(v)}" for k, v in values.items()))
        value = sp.simplify(expr.subs(values))
        decimal = self.decimal(value)
        self.step("Value", value)
        latex = self.latex(value) + (f" \\approx {decimal}" if decimal and decimal != sp.sstr(value) else "")
        return self.result("computed", latex, sp.sstr(value), decimals=[decimal] if decimal else [])

    def rewrite(self, operation: str) -> dict:
        sp = self.sp
        expr = self.expression()
        function = {"simplify": sp.simplify, "expand": sp.expand, "factor": sp.factor}[operation]
        result = function(expr)
        self.step("Expression", expr)
        self.step(f"{operation.capitalize()}d", result)
        outcome, detail = numbers_equal(sp, expr, result, self.symbols_of(expr, result), self.digits)
        self.checks.append({"solution": "equal to the original", "outcome": outcome, "details": [detail]})
        return self.result("computed" if outcome != "failed" else "check_failed", self.latex(result), sp.sstr(result))

    def differentiate(self) -> dict:
        sp = self.sp
        expr = self.expression()
        order = max(1, min(int(self.request.get("order") or 1), 20))
        variables = [sp.Symbol(v) for v in self.variables] or [self.main_variable(expr)]
        spec = [(v, order) for v in variables] if len(variables) == 1 else [(v, 1) for v in variables]
        derivative = sp.Derivative(expr, *spec)
        result = sp.simplify(derivative.doit())
        self.step("Derivative", latex=f"{self.latex(derivative)} = {self.latex(result)}")
        parameters = [s for s in self.symbols_of(expr) if s not in variables]
        if len(variables) == 1 and order == 1:
            x = variables[0]

            def at(values: dict) -> tuple[str, str]:
                f, exact_form = expr.subs(values), result.subs(values)
                for point in (sp.Rational(3, 7), sp.Rational(-5, 11)):
                    try:
                        numeric = sp.N(sp.Derivative(f, x).doit_numerically(point), 20)
                        exact = sp.N(exact_form.subs(x, point), 20)
                        outcome, detail = residual_check(sp, numeric - exact, min(self.digits, 12))
                    except Exception:
                        continue
                    return outcome, f"at {x} = {point}: {detail}"
                return "unknown", "not evaluable"

            if not parameters:
                outcome, detail = at({})
                if outcome != "unknown" or detail != "not evaluable":
                    label, detail = detail.split(": ", 1)
                    self.checks.append({"solution": f"numeric derivative {label}", "outcome": outcome,
                                        "details": [detail]})
            else:
                # Parameters (other symbols): the numeric derivative at random rational values of them
                outcome, detail = check_at_points(sp, parameters, at, self.digits)
                self.checks.append({"solution": "numeric derivative at random parameter values", "outcome": outcome,
                                    "details": [detail]})
        return self.result("computed", self.latex(result), sp.sstr(result))

    def integrate(self) -> dict:
        sp = self.sp
        expr = self.expression()
        x = self.main_variable(expr) if not self.variables else sp.Symbol(self.variables[0])
        lower, upper = self.request.get("lower"), self.request.get("upper")
        definite = lower is not None and str(lower).strip() != "" and upper is not None and str(upper).strip() != ""
        if definite:
            a, b = self.point("lower"), self.point("upper")
            integral = sp.Integral(expr, (x, a, b))
            value = integral.doit()
            closed = not value.has(sp.Integral)
            decimal = self.decimal(integral.evalf(self.digits)) if not closed else self.decimal(value)
            self.step("Definite integral", latex=f"{self.latex(integral)} = "
                      f"{self.latex(value) if closed else decimal}")
            parameters = [s for s in self.symbols_of(expr, a, b) if s != x]
            if closed and parameters:
                # Quadrature at random rational values of the parameters, compared with the closed form there
                def at(values: dict) -> tuple[str, str]:
                    exact = sp.N(value.subs(values), self.digits)
                    if exact.has(sp.Integral) or not exact.is_finite:
                        return "unknown", "the closed form is not a finite number there"
                    numeric = sp.Integral(expr.subs(values), (x, a.subs(values), b.subs(values))).evalf(self.digits)
                    return residual_check(sp, numeric - exact, min(self.digits, 12))

                outcome, detail = check_at_points(sp, parameters, at, self.digits)
                self.checks.append({"solution": "numeric quadrature at random parameter values", "outcome": outcome,
                                    "details": [detail]})
            elif closed:
                try:
                    numeric = integral.evalf(self.digits)
                    outcome, detail = residual_check(sp, numeric - sp.N(value, self.digits), min(self.digits, 12))
                except Exception as exc:
                    outcome, detail = "unknown", str(exc)
                self.checks.append({"solution": "numeric quadrature", "outcome": outcome, "details": [detail]})
            if closed:
                latex = self.latex(value) + (f" \\approx {decimal}" if decimal and decimal != sp.sstr(value) else "")
                return self.result("computed", latex, sp.sstr(value), decimals=[decimal] if decimal else [])
            self.warnings.append("no closed form: the value is numeric (quadrature)")
            return self.result("numeric", decimal, decimal, decimals=[decimal])
        integral = sp.Integral(expr, x)
        antiderivative = integral.doit()
        if antiderivative.has(sp.Integral):
            self.step("No elementary antiderivative found", integral)
            return self.result("no_closed_form", self.latex(integral), sp.sstr(integral))
        self.step("Antiderivative", latex=f"{self.latex(integral)} = {self.latex(antiderivative)} + C")
        outcome, detail = numbers_equal(sp, sp.diff(antiderivative, x), expr, self.symbols_of(expr, antiderivative),
                                        self.digits)
        self.checks.append({"solution": "the derivative of the result gives back the integrand", "outcome": outcome,
                            "details": [detail]})
        status = "computed" if outcome != "failed" else "check_failed"
        return self.result(status, f"{self.latex(antiderivative)} + C", f"{sp.sstr(antiderivative)} + C")

    def limit(self) -> dict:
        sp = self.sp
        expr = self.expression()
        x = self.main_variable(expr)
        point = self.point("point")
        direction = str(self.request.get("direction") or "+-")
        if direction not in ("+", "-", "+-"):
            raise MathError("direction must be '+', '-' or '+-'")
        if point in (sp.oo, -sp.oo):
            direction = "-" if point == sp.oo else "+"
        value = sp.limit(expr, x, point, dir=direction)
        notation = sp.Limit(expr, x, point, dir=direction)
        self.step("Limit", latex=f"{self.latex(notation)} = {self.latex(value)}")
        def near_point(f, at_point, target) -> tuple[str, str]:
            # Decimal points (an exact 10**6 in a power would expand a huge rational)
            step = sp.Float("1e-6", 30)
            near = [at_point + step] if direction in ("+", "+-") else []
            near += [at_point - step] if direction in ("-", "+-") else []
            if at_point in (sp.oo, -sp.oo):
                near = [sp.Float(10**6 if at_point == sp.oo else -10**6, 30)]
            worst = max(abs(complex(sp.N(f.subs(x, p) - target, 30))) for p in near)
            outcome = "numeric" if worst < 1e-3 * max(1.0, abs(complex(sp.N(target)))) else "unknown"
            return outcome, f"largest difference {worst:.1e}"

        parameters = [s for s in self.symbols_of(expr, point) if s != x]
        if parameters and not value.has(sp.Limit):
            # A limit with parameters: evaluated close to the point at random rational values of them
            def at(values: dict) -> tuple[str, str]:
                target = value.subs(values)
                if not target.is_finite:
                    return "unknown", "the limit is not finite there"
                return near_point(expr.subs(values), point.subs(values), target)

            outcome, detail = check_at_points(sp, parameters, at, self.digits)
            self.checks.append({"solution": "evaluated close to the point at random parameter values",
                                "outcome": outcome, "details": [detail]})
        elif value.is_finite:
            try:
                outcome, detail = near_point(expr, point, value)
                self.checks.append({"solution": "evaluated close to the point", "outcome": outcome,
                                    "details": [detail]})
            except (TypeError, ValueError, ZeroDivisionError):
                pass
        return self.result("computed", self.latex(value), sp.sstr(value))

    def series(self) -> dict:
        sp = self.sp
        expr = self.expression()
        x = self.main_variable(expr)
        point = self.point("point", "0")
        order = max(1, min(int(self.request.get("order") or 6), 30))
        expansion = sp.series(expr, x, point, order)
        polynomial = expansion.removeO()
        self.step(f"Series around {x} = {sp.sstr(point)} to order {order}",
                  latex=f"{self.latex(expr)} = {self.latex(expansion)}")
        parameters = [s for s in self.symbols_of(expr, point) if s != x]
        if parameters and point.is_finite is not False:
            # With parameters the size of the remainder depends on them: the error must shrink like h^order instead
            def at(values: dict) -> tuple[str, str]:
                f, p, centre = expr.subs(values), polynomial.subs(values), point.subs(values)
                errors = [abs(complex(sp.N(f.subs(x, centre + h) - p.subs(x, centre + h), 60)))
                          for h in (sp.Rational(1, 100), sp.Rational(1, 1000))]
                shrinks = errors[1] <= max(errors[0] * 10.0 ** -(order - 1), 1e-40)
                return ("numeric" if shrinks else "unknown",
                        f"|f - T| = {errors[0]:.1e} at h = 1/100, {errors[1]:.1e} at h = 1/1000")

            outcome, detail = check_at_points(sp, parameters, at, self.digits)
            self.checks.append({"solution": "remainder shrinks like h^order at random parameter values",
                                "outcome": outcome, "details": [detail]})
        elif point.is_finite and len(self.symbols_of(expr)) == 1:
            near = point + sp.Float("0.01", 30)
            try:
                difference = abs(complex(sp.N(expr.subs(x, near) - polynomial.subs(x, near), 30)))
                self.checks.append({"solution": f"compared at {x} = {sp.sstr(sp.N(near, 4))}", "outcome":
                                    "numeric" if difference < 1e-2 ** (order - 1) * 10 else "unknown",
                                    "details": [f"difference {difference:.1e}"]})
            except (TypeError, ValueError, ZeroDivisionError):
                pass
        return self.result("computed", self.latex(expansion), sp.sstr(expansion))


def convert_units(request: dict) -> dict:
    try:
        import pint
    except Exception as exc:                          # not installed in the agent environment
        return {"ok": False, "missing": "pint", "error": f"{type(exc).__name__}: {exc}"}
    quantity_text = str(request.get("quantity") or request.get("expression") or "").strip()
    target = str(request.get("to") or "").strip()
    if not quantity_text:
        raise MathError("give the 'quantity' with its unit, e.g. '60 mile/hour'")
    for text in (quantity_text, target):
        if FORBIDDEN.search(text):
            raise MathError(f"not a quantity: {text[:80]}")
    registry = pint.UnitRegistry(autoconvert_offset_to_baseunit=True)
    try:
        quantity = registry.Quantity(quantity_text)
        converted = quantity.to(target) if target else quantity.to_base_units()
    except pint.errors.DimensionalityError as exc:
        raise MathError(f"incompatible dimensions: {exc}") from exc
    except (pint.errors.UndefinedUnitError, pint.errors.OffsetUnitCalculusError, ValueError, AttributeError,
            TypeError) as exc:
        raise MathError(f"cannot read the quantity or the unit: {exc}") from exc
    digits = max(5, min(int(request.get("digits") or 12), 30))
    magnitude = f"{converted.magnitude:.{digits}g}"
    source_latex = f"{quantity.magnitude:g}\\,{quantity.units:~L}"
    target_latex = f"{magnitude}\\,{converted.units:~L}"
    back = converted.to(quantity.units)
    error = abs(back.magnitude - quantity.magnitude) / max(1e-300, abs(quantity.magnitude)) if quantity.magnitude else \
        abs(back.magnitude)
    return {"ok": True, "status": "computed", "result_latex": f"{source_latex} = {target_latex}",
            "result_text": f"{quantity_text} = {magnitude} {converted.units:~P}",
            "steps": [{"text": f"Dimension: {quantity.dimensionality}", "latex": ""},
                      {"text": "Conversion", "latex": f"{source_latex} = {target_latex}"}],
            "checks": [{"solution": "converted back to the original unit", "outcome":
                        "numeric" if error < 1e-9 else "failed", "details": [f"relative difference {error:.1e}"]}],
            "warnings": []}


OPERATIONS = ("solve", "evaluate", "simplify", "expand", "factor", "differentiate", "integrate", "limit", "series",
              "convert_units")


def compute(request: dict) -> dict:
    operation = str(request.get("operation") or "").strip().lower()
    if operation not in OPERATIONS:
        raise MathError(f"unknown operation '{operation}': one of {', '.join(OPERATIONS)}")
    if operation == "convert_units":
        return convert_units(request)
    try:
        import sympy as sp
    except Exception as exc:
        return {"ok": False, "missing": "sympy", "error": f"{type(exc).__name__}: {exc}"}
    engine = Engine(sp, request)
    if operation == "solve":
        return engine.solve()
    if operation in ("simplify", "expand", "factor"):
        return engine.rewrite(operation)
    return getattr(engine, operation)()


def main() -> None:
    try:
        request = json.loads(sys.argv[1]) if len(sys.argv) > 1 else {}
        if not isinstance(request, dict):
            raise MathError("the request must be a JSON object")
        reply(compute(request))
    except MathError as exc:
        reply({"ok": False, "error": str(exc)})
    except RecursionError:
        reply({"ok": False, "error": "the expression is too deeply nested"})
    except Exception as exc:                          # SymPy's own errors on an unusual input
        reply({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


if __name__ == "__main__":
    main()
