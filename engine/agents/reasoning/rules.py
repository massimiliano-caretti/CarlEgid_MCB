"""
Rules from examples (RSN-4, switch reasoning.rule_induction, OFF; needs problem_structure): when the Intent Contract
carries input -> output examples (detectors.examples_of: "f(2) = 5", "with input [3, 1] returns [1, 3]"), a BOUNDED
enumerator over a small DSL (arithmetic, string and list operations, and their two-step compositions) plus the
model's own candidate programs (an optional RULE line of the same intent side question: no extra call) are all
VERIFIED on every example; the simplest consistent program wins (fewest DSL nodes, then its text) and is reported as
a HYPOTHESIS with its support ("fits 3/3") and the others that fit as well. It takes the single hint slot (slot.py).

The model's candidates are evaluated by a whitelisting evaluator (expressions only: arithmetic, comparisons,
subscripts, comprehensions, the SAFE functions and string / list methods; no attribute but those, no dunder, no
import, bounded powers and constants); one that does not parse or is refused counts as not consistent. The search
stops at MAX_PROGRAMS or BUDGET_S, whichever comes first (measured: tests/unit/agents/reasoning/test_rules.py).
"""

from __future__ import annotations

import ast
import itertools
import math
import re
import time
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Callable

DSL_VERSION = 1
BUDGET_S = 0.15                    # of this thread's own work: a busy computer does not find fewer rules
WAIT_FACTOR = 4                    # ...and never more than this many budgets of waiting
MAX_PROGRAMS = 4000
MAX_CANDIDATES = 3
RULE_ANSWER_TOKENS = 80
REQUEST_LINE = ("RULE: <only when the request gives input -> output examples> up to 3 Python expressions of x (the "
                "input; a, b for two inputs) mapping every example's input to its output, separated by ' || '.\n")
LINE = re.compile(r"^\s*(?:[-*•]\s*)?\**\s*RULE\s*\**\s*:\s*\**\s*(.*?)\s*$", re.IGNORECASE)


def split_line(answer: str) -> tuple[str, str | None]:
    """The side question's answer without its RULE line, and that line's value (None when absent)."""
    kept, found = [], None
    for line in (answer or "").splitlines():
        match = LINE.match(line)
        if match and found is None:
            found = match.group(1)
            continue
        kept.append(line)
    return "\n".join(kept), found


# --------------------------------------------------------------------------- #
# Examples
# --------------------------------------------------------------------------- #

def _value(text: str) -> Any:
    text = str(text or "").strip().rstrip(".")
    try:
        return ast.literal_eval(text)
    except (ValueError, SyntaxError, MemoryError, RecursionError):
        return text.strip("'\"")


def parse_examples(examples: list[dict]) -> list[tuple[tuple, Any]] | None:
    """[(args, output)] of the contract's examples; None when they disagree in arity or cannot be read."""
    parsed = []
    for example in examples:
        source = str(example.get("input") or "").strip()
        try:
            node = ast.parse(source, mode="eval").body
        except SyntaxError:
            node = None
        if isinstance(node, ast.Call) and not node.keywords:
            try:
                args = tuple(ast.literal_eval(arg) for arg in node.args)
            except (ValueError, SyntaxError):
                return None
        else:
            args = (_value(source),)
        parsed.append((args, _value(example.get("output"))))
    if len(parsed) < 2 or len({len(args) for args, _ in parsed}) != 1 or not parsed[0][0]:
        return None
    return parsed


# --------------------------------------------------------------------------- #
# The DSL
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Program:
    text: str                                    # a Python expression of x (a, b)
    size: int                                    # its syntax nodes: the simplicity order, the same for every source
    run: Callable[..., Any] = field(compare=False, repr=False)


def size_of(text: str) -> int:
    """The expression's syntax nodes (contexts and the wrapper left out): "x" 1, "sorted(x)" 3, "2 * x + 1" 7."""
    tree = ast.parse(text, mode="eval")
    return sum(1 for node in ast.walk(tree) if not isinstance(node, (ast.Expression, ast.expr_context)))


def program(text: str, run: Callable[..., Any]) -> Program:
    return Program(text, size_of(text), run)


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _ints(v: Any) -> bool:
    return isinstance(v, list) and all(isinstance(i, int) and not isinstance(i, bool) for i in v)


UNARY: list[tuple[str, Callable[[Any], bool], Callable[[Any], Any]]] = [
    ("abs({})", _num, abs), ("-{}", _num, lambda x: -x), ("{} * {}", _num, lambda x: x * x),
    ("{} ** 3", _num, lambda x: x ** 3), ("2 ** {}", lambda x: isinstance(x, int) and 0 <= x <= 64, lambda x: 2 ** x),
    ("math.factorial({})", lambda x: isinstance(x, int) and 0 <= x <= 20, math.factorial),
    ("sum(map(int, str({})))", lambda x: isinstance(x, int) and x >= 0, lambda x: sum(map(int, str(x)))),
    ("int(str({})[::-1])", lambda x: isinstance(x, int) and x >= 0, lambda x: int(str(x)[::-1])),
    ("str({})", _num, str), ("len({})", lambda x: isinstance(x, (str, list)), len),
    ("{}.lower()", lambda x: isinstance(x, str), str.lower), ("{}.upper()", lambda x: isinstance(x, str), str.upper),
    ("{}.title()", lambda x: isinstance(x, str), str.title), ("{}.strip()", lambda x: isinstance(x, str), str.strip),
    ("{}.capitalize()", lambda x: isinstance(x, str), str.capitalize),
    ("{}.swapcase()", lambda x: isinstance(x, str), str.swapcase),
    ("{}[::-1]", lambda x: isinstance(x, (str, list)), lambda x: x[::-1]),
    ("{}.split()", lambda x: isinstance(x, str), str.split),
    ("'-'.join({}.split())", lambda x: isinstance(x, str), lambda x: "-".join(x.split())),
    ("'_'.join({}.split())", lambda x: isinstance(x, str), lambda x: "_".join(x.split())),
    ("{}.replace(' ', '')", lambda x: isinstance(x, str), lambda x: x.replace(" ", "")),
    ("''.join(sorted({}))", lambda x: isinstance(x, str), lambda x: "".join(sorted(x))),
    ("sorted({})", lambda x: isinstance(x, (list, str)), sorted),
    ("sorted({}, reverse=True)", lambda x: isinstance(x, (list, str)), lambda x: sorted(x, reverse=True)),
    ("sum({})", _ints, sum), ("max({})", lambda x: isinstance(x, list) and bool(x), max),
    ("min({})", lambda x: isinstance(x, list) and bool(x), min), ("math.prod({})", _ints, math.prod),
    ("max({}) - min({})", lambda x: _ints(x) and bool(x), lambda x: max(x) - min(x)),
    ("sum({}) / len({})", lambda x: _ints(x) and bool(x), lambda x: sum(x) / len(x)),
    ("list(dict.fromkeys({}))", lambda x: isinstance(x, list), lambda x: list(dict.fromkeys(x))),
    ("sorted(set({}))", lambda x: isinstance(x, list), lambda x: sorted(set(x))),
    ("len(set({}))", lambda x: isinstance(x, (list, str)), lambda x: len(set(x))),
    ("[v for v in {} if v % 2 == 0]", _ints, lambda x: [v for v in x if v % 2 == 0]),
    ("[v for v in {} if v % 2]", _ints, lambda x: [v for v in x if v % 2]),
    ("[v for v in {} if v > 0]", _ints, lambda x: [v for v in x if v > 0]),
    ("list(itertools.accumulate({}))", _ints, lambda x: list(itertools.accumulate(x))),
    ("{}[0]", lambda x: isinstance(x, (str, list)) and bool(x), lambda x: x[0]),
    ("{}[-1]", lambda x: isinstance(x, (str, list)) and bool(x), lambda x: x[-1]),
]
BINARY: list[tuple[str, Callable[[Any, Any], Any]]] = [
    ("a + b", lambda a, b: a + b), ("a - b", lambda a, b: a - b), ("a * b", lambda a, b: a * b),
    ("a // b", lambda a, b: a // b), ("a % b", lambda a, b: a % b), ("a / b", lambda a, b: a / b),
    ("max(a, b)", max), ("min(a, b)", min), ("abs(a - b)", lambda a, b: abs(a - b)),
    ("math.gcd(a, b)", math.gcd), ("a ** b", lambda a, b: a ** b if abs(b) <= 64 else None),
    ("b + a", lambda a, b: b + a), ("a.count(b)", lambda a, b: a.count(b)), ("b in a", lambda a, b: b in a),
]


def _parametric(xs: list[Any], ys: list[Any]) -> list[Program]:
    """y = p*x + q and y = k*x*x + p*x + q with small rational coefficients, solved on the examples (then checked)."""
    if not all(_num(v) for v in xs + ys) or len(set(xs)) < 2:
        return []
    found = []
    pairs = [(Fraction(x).limit_denominator(1000), Fraction(y).limit_denominator(1000)) for x, y in zip(xs, ys)]
    distinct = list(dict(pairs).items())                    # one output per distinct input
    if len(distinct) < 2:
        return []
    (x0, y0), (x1, y1) = distinct[0], distinct[1]
    p = (y1 - y0) / (x1 - x0)
    q = y0 - p * x0
    found.append(_affine(p, q))
    if len(distinct) >= 3:
        (x2, y2) = distinct[2]
        denominator = (x0 - x1) * (x0 - x2) * (x1 - x2)
        k = (x2 * (y1 - y0) + x1 * (y0 - y2) + x0 * (y2 - y1)) / denominator
        if k:
            p2 = (x2 * x2 * (y0 - y1) + x1 * x1 * (y2 - y0) + x0 * x0 * (y1 - y2)) / denominator
            q2 = (x1 * x2 * (x1 - x2) * y0 + x2 * x0 * (x2 - x0) * y1 + x0 * x1 * (x0 - x1) * y2) / denominator
            found.append(_quadratic(k, p2, q2))
    return [program for program in found if program is not None]


def _coef(value: Fraction) -> str:
    return str(value.numerator) if value.denominator == 1 else f"({value.numerator}/{value.denominator})"


def _affine(p: Fraction, q: Fraction) -> Program | None:
    if p.denominator > 12 or q.denominator > 12:
        return None
    head = "x" if p == 1 else f"{_coef(p)} * x"
    text = head if q == 0 else f"{head} {'+' if q > 0 else '-'} {_coef(abs(q))}"
    return program(text, lambda x, p=p, q=q: _plain(p * Fraction(x) + q))


def _quadratic(k: Fraction, p: Fraction, q: Fraction) -> Program | None:
    if max(k.denominator, p.denominator, q.denominator) > 12:
        return None
    text = ("x * x" if k == 1 else f"{_coef(k)} * x * x") + (f" + {_coef(p)} * x" if p else "") + (f" + {_coef(q)}" if q else "")
    return program(text.replace("+ -", "- "), lambda x, k=k, p=p, q=q: _plain(k * Fraction(x) ** 2 + p * Fraction(x) + q))


def _plain(value: Fraction) -> Any:
    return int(value) if value.denominator == 1 else float(value)


# --------------------------------------------------------------------------- #
# The model's candidates: a whitelisting evaluator
# --------------------------------------------------------------------------- #

SAFE_FUNCTIONS = {"abs": abs, "len": len, "sum": sum, "min": min, "max": max, "sorted": sorted, "reversed": reversed,
                  "list": list, "set": set, "tuple": tuple, "str": str, "int": int, "float": float, "round": round,
                  "map": map, "filter": filter, "enumerate": enumerate, "zip": zip, "any": any, "all": all,
                  "bool": bool, "dict": dict, "math": math, "itertools": itertools}
SAFE_METHODS = {"lower", "upper", "title", "strip", "lstrip", "rstrip", "split", "join", "replace", "capitalize",
                "swapcase", "count", "startswith", "endswith", "find", "index", "isdigit", "isalpha", "fromkeys",
                "factorial", "prod", "gcd", "isqrt", "sqrt", "floor", "ceil", "accumulate", "get", "keys", "values",
                "items"}
SAFE_NODES = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare, ast.IfExp, ast.Call, ast.Name,
              ast.Constant, ast.List, ast.Tuple, ast.Set, ast.Dict, ast.Subscript, ast.Slice, ast.ListComp,
              ast.GeneratorExp, ast.SetComp, ast.comprehension, ast.Attribute, ast.keyword, ast.Load, ast.Store,
              ast.operator, ast.unaryop, ast.boolop, ast.cmpop, ast.expr_context)
MAX_CONSTANT = 10_000
MAX_EXPRESSION_CHARS = 200


def safe_program(text: str, arity: int) -> Program | None:
    """The model's candidate as a Program, or None when it is not a plain, bounded expression of x (a, b)."""
    text = " ".join(str(text or "").split()).strip("`").removeprefix("lambda x:").strip()
    if not text or len(text) > MAX_EXPRESSION_CHARS:
        return None
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError:
        return None
    names = ("x",) if arity == 1 else ("a", "b", "c", "d")[:arity]
    bound = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    for node in ast.walk(tree):
        if not isinstance(node, SAFE_NODES):
            return None
        if isinstance(node, ast.Attribute) and (node.attr not in SAFE_METHODS or node.attr.startswith("_")):
            return None
        if isinstance(node, ast.Name) and node.id not in SAFE_FUNCTIONS and node.id not in names \
                and node.id not in bound:
            return None
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and abs(node.value) > MAX_CONSTANT:
            return None
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and len(node.value) > 40:
            return None
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Pow) and not (
                isinstance(node.right, ast.Constant) and isinstance(node.right.value, int) and abs(node.right.value) <= 16):
            return None
    code = compile(tree, "<rule>", "eval")

    def run(*args: Any) -> Any:
        return eval(code, {"__builtins__": {}}, {**SAFE_FUNCTIONS, **dict(zip(names, args))})   # noqa: S307
    return program(ast.unparse(tree), run)


# --------------------------------------------------------------------------- #
# The search
# --------------------------------------------------------------------------- #

@dataclass
class Induction:
    examples: int = 0
    arity: int = 0
    searched: int = 0
    seconds: float = 0.0
    consistent: list[Program] = field(default_factory=list)
    model_given: int = 0
    model_consistent: list[str] = field(default_factory=list)
    stopped: str = ""                            # "" | budget | cap

    @property
    def chosen(self) -> Program | None:
        return min(self.consistent, key=lambda p: (p.size, p.text)) if self.consistent else None

    def record(self) -> dict[str, Any]:
        chosen = self.chosen
        return {"dsl_version": DSL_VERSION, "examples": self.examples, "arity": self.arity, "searched": self.searched,
                "ms": round(self.seconds * 1000, 3), "consistent": len(self.consistent), "stopped": self.stopped,
                "chosen": chosen.text if chosen else "", "support": f"{self.examples}/{self.examples}" if chosen else "",
                "alternatives": [p.text for p in sorted(self.consistent, key=lambda p: (p.size, p.text))[1:4]],
                "model_given": self.model_given, "model_consistent": self.model_consistent,
                "source": "model" if chosen and chosen.text in self.model_consistent else ("enumerator" if chosen else "")}


def _fits(program: Program, examples: list[tuple[tuple, Any]]) -> bool:
    for args, output in examples:
        try:
            value = program.run(*args)
            if isinstance(value, (map, filter, reversed, zip, enumerate)):
                value = list(value)
        except Exception:
            return False
        if isinstance(output, float) or isinstance(value, float):
            if not (_num(value) and _num(output) and math.isclose(value, output, rel_tol=1e-9, abs_tol=1e-9)):
                return False
        elif value != output or type(value) is not type(output) and not (_num(value) and _num(output)):
            return False
    return True


def _slots(form: str) -> list[int]:
    return [match.start() for match in re.finditer(r"\{\}", form)]


def _unary_programs(xs: list[Any]) -> list[Program]:
    usable = [(form, function) for form, test, function in UNARY if all(test(x) for x in xs)]
    found = [program(form.format("x", "x"), function) for form, function in usable]
    for (outer, outer_test, outer_fn), (inner, inner_fn) in itertools.product(UNARY, usable):
        inside = inner.format("x", "x")
        enclosed = all(outer[i - 1:i] in ("(", ", ") or outer[i - 2:i] == ", " for i in _slots(outer)) and \
            all(outer[i + 2:i + 3] in (")", ",") for i in _slots(outer))
        if (" " in inside or inside.startswith("-")) and not enclosed:
            inside = f"({inside})"                      # "(x * x).bit" never "x * x.bit"
        found.append(program(outer.format(inside, inside), lambda x, o=outer_fn, i=inner_fn, t=outer_test:
                             o(i(x)) if t(i(x)) else None))
    return found


def induce(examples: list[dict], candidates: list[str] | None = None, budget_s: float = BUDGET_S) -> Induction:
    """Every DSL program and model candidate verified on every example (module docstring)."""
    started, worked = time.perf_counter(), time.thread_time()
    found = Induction()
    parsed = parse_examples(examples)
    if parsed is None:
        found.examples = len(examples)
        return found
    found.examples, found.arity = len(parsed), len(parsed[0][0])
    model = [p for p in (safe_program(c, found.arity) for c in (candidates or [])[:MAX_CANDIDATES]) if p is not None]
    found.model_given = len(candidates or [])
    if found.arity == 1:
        xs, ys = [args[0] for args, _ in parsed], [out for _, out in parsed]
        pool = itertools.chain(model, _parametric(xs, ys), _unary_programs(xs))
    else:
        binary = [program(text, function) for text, function in BINARY] if found.arity == 2 else []
        pool = itertools.chain(model, binary)
    seen: set[str] = set()
    for candidate in pool:
        if candidate.text in seen:                    # the same program from two sources is verified once
            continue
        seen.add(candidate.text)
        if found.searched >= MAX_PROGRAMS:
            found.stopped = "cap"
            break
        if time.thread_time() - worked > budget_s or time.perf_counter() - started > WAIT_FACTOR * budget_s:
            found.stopped = "budget"
            break
        found.searched += 1
        if _fits(candidate, parsed):
            found.consistent.append(candidate)
            if candidate in model:
                found.model_consistent.append(candidate.text)
    found.seconds = time.perf_counter() - started
    return found


def hint_text(found: Induction) -> str:
    chosen = found.chosen
    others = len(found.consistent) - 1
    tail = f"; {others} other rule(s) fit as well, e.g. {found.record()['alternatives'][0]}" if others > 0 else ""
    head = "f(x)" if found.arity == 1 else f"f({', '.join(('a', 'b', 'c', 'd')[:found.arity])})"
    return (f"Rule from the examples (a hypothesis, fits {found.examples}/{found.examples}): {head} = {chosen.text}"
            f"{tail}. Check it on cases beyond the examples.")


def apply(contract: Any, raw: str | None, exposure: Any) -> Induction:
    """Induce, record, and offer the simplest consistent rule to the single hint slot."""
    from engine.agents.reasoning import slot

    candidates = [c.strip() for c in str(raw or "").split("||") if c.strip()]
    found = induce(list(getattr(contract, "examples", None) or []), candidates)
    exposure.rule = found.record()
    if found.chosen is not None:
        slot.place(contract, exposure, slot.INDUCED, f"rule@{DSL_VERSION}:{found.chosen.text}", hint_text(found))
    return found
