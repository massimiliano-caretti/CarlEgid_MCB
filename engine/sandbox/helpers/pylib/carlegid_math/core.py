"""
Shared machinery of carlegid_math: parsing formulas into SymPy, the result record every operation returns, and the
independent checks (exact / numeric equality, values compared with mpmath at the requested precision).

Every operation returns a Result: the computed value (JSON-ready), LaTeX, the steps, the CHECKS (each one a second,
independent way to reach or test the value: a symbolic result checked numerically, a numeric one by another method or
another library; a result with free symbols is compared at random rational points of them by compare_at_points, fixed
seed, poles and domain errors skipped, exact rationals where possible, else a relative tolerance, the first differing
point reported as the counterexample), the assumptions and domain, and notes. Result.status() is "verified" when every check agrees,
"DISAGREEMENT" when one does not (the caller must say so and never present the value as verified), "unverified" when
no independent check could be made.
"""

from __future__ import annotations

import random
import re
from itertools import islice
from dataclasses import dataclass, field
from typing import Any

from carlegid_sampling import SEED, sample_points

MAX_EXPRESSION_CHARS = 6000
# Words that have no place in a formula: the sandbox is the real protection, this keeps the errors readable
FORBIDDEN = re.compile(r"__|\b(import|lambda|exec|eval|open|getattr|setattr|globals|locals|compile|input|os|sys|"
                       r"subprocess|builtins)\b")
UNICODE = {"−": "-", "×": "*", "·": "*", "÷": "/", "π": "pi", "√": "sqrt", "²": "**2", "³": "**3", "∞": "oo",
           "≤": "<=", "≥": ">=", "≠": "!=", "^": "**", "θ": "theta", "φ": "phi", "α": "alpha", "β": "beta",
           "γ": "gamma_", "λ": "lamda", "μ": "mu", "σ": "sigma", "ω": "omega", "ρ": "rho", "τ": "tau"}
ABSOLUTE = re.compile(r"\|([^|]+)\|")
RELATION = re.compile(r"(<=|>=|!=|==|=|<|>)")


class MathLabError(ValueError):
    """A request that cannot be computed (bad expression, unsupported case...): the message says why."""


# --------------------------------------------------------------------------- #
# Results
# --------------------------------------------------------------------------- #

@dataclass
class Result:
    value: Any = None
    latex: str = ""
    steps: list[dict] = field(default_factory=list)
    checks: list[dict] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    space: dict | None = None                  # non-Euclidean / Riemannian work: the declared space, model, curvature
    method: str = ""                           # which library / algorithm computed the value

    def step(self, text: str, latex: str = "") -> None:
        self.steps.append({"text": text, "latex": latex})

    def check(self, method: str, agrees: bool | None, detail: str = "") -> None:
        """A second, independent way: agrees True / False, or None when it could not be decided."""
        self.checks.append({"method": method, "agrees": None if agrees is None else bool(agrees), "detail": detail})

    def status(self) -> str:
        if any(c["agrees"] is False for c in self.checks):
            return "DISAGREEMENT"
        if any(c["agrees"] is True for c in self.checks):
            return "verified"
        return "unverified"

    def to_dict(self) -> dict:
        data = {"result": plain(self.value), "status": self.status(), "checks": self.checks}
        for key in ("latex", "steps", "assumptions", "notes", "files", "space", "method"):
            value = getattr(self, key)
            if value:
                data[key] = value
        return data


def plain(value: Any) -> Any:
    """JSON-ready copy: SymPy objects as strings, numpy numbers as Python numbers."""
    if value is None or isinstance(value, (bool, int, float, str)):
        if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
            return str(value)
        return value
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        items = list(value)
        if isinstance(value, (set, frozenset)):
            try:
                items = sorted(items, key=str)
            except TypeError:
                pass
        return [plain(v) for v in items]
    module = type(value).__module__ or ""
    if module.startswith("numpy"):
        try:
            if getattr(value, "ndim", 0):
                return plain(value.tolist())
            return plain(value.item())
        except (AttributeError, ValueError):
            return str(value)
    if module.startswith("sympy"):
        sp = sympy()
        if isinstance(value, sp.MatrixBase):
            return [[plain_scalar(x) for x in value.row(i)] for i in range(value.rows)]
        return plain_scalar(value)
    if module.startswith("mpmath"):
        return str(value)
    return str(value)


def plain_scalar(value: Any) -> Any:
    sp = sympy()
    if isinstance(value, sp.Integer):
        return int(value)
    if value is sp.true or value is sp.false:
        return bool(value)
    return sp.sstr(value)


def latex(value: Any) -> str:
    sp = sympy()
    try:
        return sp.latex(value)
    except Exception:
        return str(value)


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #

def sympy():
    import sympy as sp

    return sp


def clean(text: Any, absolute_bars: bool = True) -> str:
    """The formula text normalised (Unicode operators, |x| -> Abs(x) unless the bars mean something else, as the
    'or' of logic formulas), refused when empty, too long or not a formula."""
    text = str(text if text is not None else "").strip()
    if not text:
        raise MathLabError("empty expression")
    if len(text) > MAX_EXPRESSION_CHARS:
        raise MathLabError(f"expression longer than {MAX_EXPRESSION_CHARS} characters")
    for old, new in UNICODE.items():
        text = text.replace(old, new)
    while absolute_bars and ABSOLUTE.search(text):  # |x - 1| -> Abs(x - 1), innermost first
        text = ABSOLUTE.sub(r"Abs(\1)", text)
    if FORBIDDEN.search(text):
        raise MathLabError(f"not a formula: {text[:80]}")
    return text


_TRANSFORMATIONS = None


def _transformations():
    global _TRANSFORMATIONS
    if _TRANSFORMATIONS is None:
        from sympy.parsing.sympy_parser import (convert_xor, function_exponentiation, implicit_application,
                                                implicit_multiplication, standard_transformations)

        _TRANSFORMATIONS = standard_transformations + (implicit_multiplication, implicit_application,
                                                       function_exponentiation, convert_xor)
    return _TRANSFORMATIONS


def local_names(variables: tuple[str, ...] | list[str] = (), real: bool = False) -> dict:
    sp = sympy()
    names = {"ln": sp.log, "E": sp.E, "I": sp.I, "oo": sp.oo, "pi": sp.pi, "inf": sp.oo, "infinity": sp.oo,
             "arcsin": sp.asin, "arccos": sp.acos, "arctan": sp.atan, "sen": sp.sin, "tg": sp.tan, "Abs": sp.Abs,
             "abs": sp.Abs, "lamda": sp.Symbol("lamda"), "gamma": sp.gamma, "zeta": sp.zeta, "binomial": sp.binomial,
             "factorial": sp.factorial, "floor": sp.floor, "ceiling": sp.ceiling, "Matrix": sp.Matrix,
             "isprime": sp.Function("isprime"),        # evaluated later (lambdify modules)
             "totient": sp.totient, "divisor_sigma": sp.divisor_sigma,
             "fibonacci": sp.fibonacci, "prime": sp.prime, "gcd": sp.gcd, "lcm": sp.lcm, "Mod": sp.Mod}
    if "e" not in variables:
        names["e"] = sp.E                       # e^x is the exponential unless "e" is a declared variable
    for name in variables:
        names[name] = sp.Symbol(name, real=True) if real else sp.Symbol(name)
    return names


def expr(text: Any, variables: tuple[str, ...] | list[str] = (), real: bool = False):
    """A SymPy expression from text (numbers pass through)."""
    sp = sympy()
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return sp.Rational(repr(text)) if isinstance(text, float) else sp.Integer(text)
    if isinstance(text, sp.Basic):
        return text
    from sympy.parsing.sympy_parser import parse_expr

    cleaned = clean(text)
    try:
        return parse_expr(cleaned, local_dict=local_names(variables, real), transformations=_transformations(),
                          evaluate=True)
    except Exception as exc:                    # SyntaxError, TokenError, TypeError of a bad formula
        raise MathLabError(f"cannot read '{text}': {type(exc).__name__}: {exc}") from exc


def relation(text: Any, variables: tuple[str, ...] | list[str] = (), real: bool = False):
    """An equation (=, ==), an inequality, or a bare expression (meaning expression = 0)."""
    sp = sympy()
    cleaned = clean(text)
    parts = RELATION.split(cleaned)
    if len(parts) == 1:
        return sp.Eq(expr(cleaned, variables, real), 0)
    if len(parts) != 3:
        raise MathLabError(f"one relation per equation please (=, <, <=, >, >=, !=): {text}")
    left, operator, right = parts
    left, right = expr(left, variables, real), expr(right, variables, real)
    return {"=": sp.Eq, "==": sp.Eq, "<": sp.Lt, "<=": sp.Le, ">": sp.Gt, ">=": sp.Ge,
            "!=": sp.Ne}[operator](left, right, evaluate=False)


def symbols_of(names: Any, default=None, real: bool = False) -> list:
    """Symbols from a name, a list of names or "x, y"; default when nothing is given."""
    sp = sympy()
    if names in (None, "", []):
        return list(default or [])
    if isinstance(names, str):
        names = [n for n in re.split(r"[\s,]+", names) if n]
    return [sp.Symbol(str(n), real=True) if real else sp.Symbol(str(n)) for n in names]


def free_symbols(*expressions) -> list:
    found = set()
    for item in expressions:
        found |= getattr(item, "free_symbols", set())
    return sorted(found, key=lambda s: s.name)


def matrix(data: Any, variables: tuple[str, ...] | list[str] = ()):
    """A SymPy Matrix from a list of rows (numbers or formulas) or from text such as "[[1,2],[3,4]]"."""
    sp = sympy()
    if isinstance(data, str):
        import json

        try:
            data = json.loads(data.replace("'", '"'))
        except ValueError:
            raise MathLabError("give the matrix as a list of rows, e.g. [[1, 2], [3, 4]]") from None
    if not isinstance(data, list) or not data:
        raise MathLabError("give the matrix as a list of rows, e.g. [[1, 2], [3, 4]]")
    if not isinstance(data[0], list):
        data = [[v] for v in data]              # a plain list is a column vector
    width = len(data[0])
    if any(len(row) != width for row in data):
        raise MathLabError("every row of the matrix needs the same number of entries")
    return sp.Matrix([[expr(v, variables) for v in row] for row in data])


def given(args: dict, key: str, default: Any) -> Any:
    """args[key], or default when it is missing or empty: unlike `args.get(key) or default`, 0 is kept."""
    value = args.get(key)
    return default if value is None or value == "" else value


def number(value: Any, name: str = "value") -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        try:
            return float(sympy().N(expr(value)))
        except (TypeError, ValueError, MathLabError):
            raise MathLabError(f"{name} must be a number, got {value!r}") from None


def integer(value: Any, name: str = "value") -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        pass
    try:
        exact = expr(value)
    except MathLabError:
        exact = None
    sp = sympy()
    # "3.0" or "2*3" are integers; None, "abc" or 2.5 are not (parse_expr("None") is the Python None)
    if (not isinstance(exact, sp.Basic) or not exact.is_number or exact.is_real is not True or not exact.is_finite
            or not (exact - sp.floor(exact)).is_zero):
        raise MathLabError(f"{name} must be an integer, got {value!r}")
    return int(sp.floor(exact))


def numbers(values: Any, name: str = "values") -> list[float]:
    if isinstance(values, str):
        values = [v for v in re.split(r"[\s,;]+", values) if v]
    if not isinstance(values, (list, tuple)) or not values:
        raise MathLabError(f"{name}: give a list of numbers")
    return [number(v, name) for v in values]


# --------------------------------------------------------------------------- #
# Checks
# --------------------------------------------------------------------------- #

def tolerance(digits: int) -> float:
    return 10.0 ** (-max(6, min(int(digits), 30) - 5))


def close(a: Any, b: Any, digits: int = 15, rel: float | None = None) -> bool:
    """Two numbers (real or complex) agree within the tolerance of `digits` (relative, absolute near 0)."""
    try:
        x, y = complex(a), complex(b)
    except (TypeError, ValueError):
        sp = sympy()
        x, y = complex(sp.N(a, 30)), complex(sp.N(b, 30))
    limit = rel if rel is not None else tolerance(digits)
    return abs(x - y) <= limit * max(1.0, abs(x), abs(y))


def roots_match(exact: list[tuple[complex, int]], numeric: list[complex]) -> bool:
    """
    Every exact root (or eigenvalue) of multiplicity m has m numeric ones near it. Each is paired with its nearest
    unused numeric values (sorting both lists pairs the wrong ones when they are close); an eigenvalue method finds a
    root of multiplicity m only to about eps^(1/m), so the tolerance widens with m.
    """
    unused = list(numeric)
    for root, multiplicity in exact:
        tolerance = (1e-6 if multiplicity == 1 else 100 * 1e-15 ** (1 / multiplicity)) * max(1.0, abs(root))
        for _ in range(multiplicity):
            if not unused:
                return False
            nearest = min(unused, key=lambda z: abs(z - root))
            if abs(nearest - root) > tolerance:
                return False
            unused.remove(nearest)
    return not unused


SAMPLE_SEED = SEED                             # fixed: the same points on every run, so a verdict is reproducible
SAMPLE_POINTS = 6
MIN_SAMPLE_POINTS = 3                           # fewer evaluable points than this: undecided, never "verified"


@dataclass
class Sampling:
    """The outcome of comparing two expressions at random rational points."""
    verdict: bool | None
    detail: str
    agreed: int = 0                             # points where both sides agree
    exact: int = 0                              # ... of which compared exactly, as rationals
    counterexample: dict | None = None          # {"point": {name: "p/q"}, "first": str, "second": str}


def evaluate_at(expression, values: dict, digits: int = 15):
    """(exact rational or None, complex value) of the expression at the point. ArithmeticError for a pole or a point
    outside the domain (infinite, NaN, a symbol left over, an evaluation error)."""
    sp = sympy()
    try:
        exact = sp.sympify(expression).subs(values)
        if exact.has(sp.zoo, sp.nan, sp.oo, -sp.oo) or exact.free_symbols:
            raise ArithmeticError("pole or undefined")
        if exact.is_Rational:
            return exact, complex(exact)
        number = complex(sp.N(exact, max(30, digits + 15)))
    except (TypeError, ValueError, ZeroDivisionError, AttributeError, OverflowError, RecursionError,
            sp.SympifyError) as exc:
        raise ArithmeticError(str(exc)) from exc
    if number != number or abs(number) == float("inf"):
        raise ArithmeticError("not finite")
    return None, number


def compare_at_points(first, second, symbols=None, digits: int = 15, points: int = SAMPLE_POINTS,
                      seed: int = SAMPLE_SEED, real_where=None) -> Sampling:
    """
    Compares two expressions at `points` random rational points of their free symbols (fixed seed, assumptions
    respected). A point where either side has a pole or leaves its domain is skipped and another one drawn, and so is
    one where `real_where` (when given: the expression whose real domain counts) is not real. Where both
    sides are exact rationals they are compared exactly, otherwise numerically (30+ digits) within the relative
    tolerance of `digits`. The first point where they differ is the counterexample (verdict False); every point
    agreeing gives True; fewer than MIN_SAMPLE_POINTS evaluable points, None.
    """
    sp = sympy()
    symbols = list(symbols or [])
    symbols += [s for s in free_symbols(first, second) if s not in symbols]    # every symbol gets a value
    limit = tolerance(digits)
    agreed = exact = 0
    worst = 0.0
    for values in sample_points(sp, symbols, points, seed=seed):
        try:
            a_exact, a = evaluate_at(first, values, digits)
            b_exact, b = evaluate_at(second, values, digits)
            if real_where is not None and abs(evaluate_at(real_where, values, digits)[1].imag) > limit:
                continue
        except ArithmeticError:
            continue
        both_exact = a_exact is not None and b_exact is not None
        difference = abs(a - b) / max(1.0, abs(a), abs(b))
        same = a_exact == b_exact if both_exact else difference <= limit
        if not same:
            first_text = sp.sstr(a_exact) if a_exact is not None else decimal(sp.sympify(first).subs(values), 12)
            second_text = sp.sstr(b_exact) if b_exact is not None else decimal(sp.sympify(second).subs(values), 12)
            where = ", ".join(f"{s} = {v}" for s, v in values.items()) or "the point"
            return Sampling(False, f"different at {where}: {first_text} vs {second_text} (relative difference "
                                   f"{difference:.1e}; random rational points, seed {seed})", agreed, exact,
                            {"point": {str(s): str(v) for s, v in values.items()}, "first": first_text,
                             "second": second_text})
        worst = max(worst, 0.0 if both_exact else difference)
        agreed += 1
        exact += both_exact
        if agreed >= points:
            break
    if agreed < min(points, MIN_SAMPLE_POINTS):
        return Sampling(None, f"could not be compared at random points ({agreed} evaluable: poles or outside the "
                              "domain)", agreed, exact)
    if exact == agreed:
        how = "every one compared exactly, as rationals"
    else:
        how = (f"{exact} compared exactly, " if exact else "") + f"within relative {limit:.0e} (worst {worst:.1e})"
    return Sampling(True, f"numeric: equal at {agreed} random rational points (seed {seed}; {how})", agreed, exact)


def parameter_points(parameters, points: int = SAMPLE_POINTS, seed: int = SAMPLE_SEED):
    """Random rational values of the parameters ({symbol: Rational}), drawn like compare_at_points (the shared
    sampler: fixed seed, assumptions respected, either sign): up to points * ATTEMPTS of them, the caller skips the
    poles and stops once `points` were usable."""
    yield from sample_points(sympy(), parameters, points, seed=seed)


def finite_members(value, digits: int = 15) -> list[complex] | None:
    """The members of a concrete finite set as numbers, or None when the set is not finite or not numeric."""
    sp = sympy()
    if isinstance(value, sp.ImageSet):          # an instantiated image of a finite set stays unevaluated by subs
        try:
            value = sp.imageset(value.lamda, *value.base_sets)
        except (TypeError, ValueError, NotImplementedError):
            return None
    if value == sp.S.EmptySet:
        return []
    if not isinstance(value, sp.FiniteSet):
        return None
    numbers = []
    for member in value:
        try:
            numbers.append(evaluate_at(member, {}, digits)[1])
        except ArithmeticError:
            return None
    return numbers


def same_members(first: list[complex], second: list[complex], digits: int = 15) -> bool:
    """Two lists of numbers hold the same values (each paired with a close, unused one)."""
    if len(first) != len(second):
        return False
    unused = list(second)
    for value in first:
        match = next((other for other in unused if close(value, other, digits)), None)
        if match is None:
            return False
        unused.remove(match)
    return True


def same_function(first, second, symbols=None, digits: int = 15,
                  points: int = SAMPLE_POINTS) -> tuple[bool | None, str]:
    """Two expressions are the same function: the difference simplifies to 0 (exact) or they agree at random rational
    points (compare_at_points), the first point where they differ named as the counterexample."""
    sp = sympy()
    try:
        if sp.simplify(first - second) == 0:
            return True, "exact: the difference simplifies to 0"
    except Exception:
        pass
    sampled = compare_at_points(first, second, symbols, digits, points)
    return sampled.verdict, sampled.detail


def is_zero(value, digits: int = 15) -> tuple[bool | None, str]:
    """A residual that should vanish: simplifies to 0, or is numerically 0 at the precision."""
    sp = sympy()
    try:
        simplified = sp.simplify(value)
    except Exception:
        simplified = value
    if simplified == 0:
        return True, "exact: 0"
    if getattr(simplified, "free_symbols", None):
        return same_function(simplified, sp.Integer(0), digits=digits)
    try:
        size = abs(complex(sp.N(simplified, max(30, digits + 5))))
    except (TypeError, ValueError):
        return None, f"undecided: {sp.sstr(simplified)[:120]}"
    if size <= tolerance(digits):
        return True, f"numeric: |residual| = {size:.1e}"
    return False, f"residual = {sp.sstr(sp.N(simplified, 8))}"


PARAMETER_POINTS = 3                         # random parameter values a symbolic result is checked at


def positive_parameter_values(symbols, count: int = PARAMETER_POINTS, seed: int = SAMPLE_SEED) -> list[dict]:
    """
    The first `count` random values of the free symbols a result still has (its parameters), from the shared
    sampler: exact rationals, positive unless the symbol is declared negative or non-positive (parameters are mostly
    lengths, rates, masses, and a negative value would put many closed forms on another branch), small integers for
    integer symbols. Fixed seed: reproducible.
    """
    return list(islice(sample_points(sympy(), symbols, count, positive=True, seed=seed), count))


def at_parameter_points(check, parameters, count: int = PARAMETER_POINTS) -> tuple[bool | None, str]:
    """
    A numeric check of a symbolic result made at random rational values of its parameters (positive_parameter_values'
    policy): check(values) returns (agrees, detail) for one assignment. A point where the check cannot be evaluated
    (a pole, outside the domain: an exception or agrees None) is skipped and another one drawn, until `count` were
    evaluated. Any disagreement -> False; at least two agreeing assignments and no disagreement -> True; otherwise
    None (not evaluable there).
    """
    passed, skipped = [], []
    for values in sample_points(sympy(), parameters, count, positive=True):
        try:
            agrees, detail = check(values)
        except (TypeError, ValueError, ArithmeticError) as exc:
            agrees, detail = None, f"not evaluable: {exc}"
        where = ", ".join(f"{s} = {v}" for s, v in values.items())
        if agrees is False:
            return False, f"at {where}: {detail}"
        if agrees is None:
            skipped.append(detail)
            continue
        passed.append((detail, where))
        if len(passed) >= count:
            break
    if len(passed) >= min(2, count):
        return True, f"at {len(passed)} random rational parameter values (e.g. {passed[0][1]}: {passed[0][0]})"
    return None, "not evaluable at the random parameter values" + (f" ({skipped[0]})" if skipped else "")


def lambdify(expression, symbols):
    """A numeric function (mpmath) of the expression, for independent numeric checks."""
    sp = sympy()
    return sp.lambdify(symbols, expression, modules=["mpmath"])


def decimal(value, digits: int = 15) -> str:
    sp = sympy()
    try:
        return sp.sstr(sp.N(value, digits))
    except (TypeError, ValueError):
        return str(value)


def rng(seed: Any = None) -> random.Random:
    return random.Random(0 if seed in (None, "") else int(seed))


def tidy(value):
    """The shortest of a few simplifications (simplify alone leaves trigonometric products unsimplified)."""
    sp = sympy()
    candidates = [value]
    for attempt in (sp.simplify, lambda e: sp.trigsimp(sp.expand_trig(e)), lambda e: sp.simplify(sp.expand_trig(e))):
        try:
            candidates.append(attempt(value))
        except Exception:                       # a simplification that fails on this expression is skipped
            continue
    return min(candidates, key=sp.count_ops)
