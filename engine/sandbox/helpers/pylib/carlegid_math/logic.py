"""
Logic and sets: truth tables, satisfiability / tautology / equivalence / entailment, normal forms (CNF / DNF, minimal
forms), finite sets and relations (reflexive, symmetric, transitive, equivalence classes, partial orders), functions
between finite sets (injective / surjective / bijective), and first-order / SMT problems with Z3 when installed.

Formulas use & (and), | (or), ~ (not), >> (implies), Equivalent(a, b), Xor(a, b); "->", "<->", "and", "or", "not"
are accepted too. Checks: SymPy's SAT solver against the full truth table (up to 16 variables), simplified forms
proven equivalent to the original, relation properties recomputed from the matrix, Z3 models evaluated back.
"""

from __future__ import annotations

import itertools
import re

from carlegid_math import operation
from carlegid_math.core import MathLabError, Result, clean, sympy

MAX_TABLE_VARIABLES = 16


def formula(text: str):
    sp = sympy()
    # "|" is "or" here, not an absolute value; clean() maps ^ to **, and logic uses ^ as xor in SymPy: undo it
    t = clean(text, absolute_bars=False).replace("**", "^")
    t = re.sub(r"<->|<=>|↔", EQUIV, t)
    t = re.sub(r"->|=>|→|>>", IMPLIES, t)
    t = re.sub(r"\band\b|∧", "&", t, flags=re.I)
    t = re.sub(r"\bor\b|∨", "|", t, flags=re.I)
    t = re.sub(r"\bnot\b|¬|!", "~", t, flags=re.I)
    t = _connectives(t)
    try:
        return sp.sympify(t, locals={"Equivalent": sp.Equivalent, "Xor": sp.Xor, "Implies": sp.Implies,
                                     "true": sp.true, "false": sp.false, "T": sp.Symbol("T"), "F": sp.Symbol("F")},
                          convert_xor=False)
    except (sp.SympifyError, SyntaxError, TypeError) as exc:
        raise MathLabError(f"cannot read the formula '{text}': {exc}") from None


EQUIV, IMPLIES, GROUP = "\x01", "\x02", "\x03"   # placeholders while the precedence of <-> and -> is applied
INNERMOST = re.compile(r"\(([^()]*)\)")


def _connectives(text: str) -> str:
    """
    <-> and -> bind more loosely than & and |, as in logic books: "a -> b | c" is a -> (b | c), while Python's >>
    binds more tightly than | and gave (a -> b) | c. Each parenthesised group (innermost first, function arguments
    one by one) and then the whole text is rewritten with Equivalent(...) / Implies(...) at its top level; -> is
    right-associative.
    """
    groups: list[str] = []

    def lowest(part: str) -> str:
        if EQUIV in part:
            left, right = part.split(EQUIV, 1)
            return f"Equivalent(({lowest(left)}), ({lowest(right)}))"
        if IMPLIES in part:
            left, right = part.split(IMPLIES, 1)
            return f"Implies(({lowest(left)}), ({lowest(right)}))"
        return part

    def protect(match: re.Match) -> str:
        groups.append("(" + ", ".join(lowest(item) for item in match.group(1).split(",")) + ")")
        return f"{GROUP}{len(groups) - 1}{GROUP}"

    while INNERMOST.search(text):
        text = INNERMOST.sub(protect, text)
    text = lowest(text)
    while GROUP in text:
        text = re.sub(GROUP + r"(\d+)" + GROUP, lambda m: groups[int(m.group(1))], text)
    return text


def _rows(f, variables):
    for values in itertools.product((False, True), repeat=len(variables)):
        yield values, bool(f.subs(dict(zip(variables, values))))


@operation("logic", "truth table of a propositional formula (up to 16 variables), with its classification "
                    "(tautology / contradiction / contingent)")
def truth_table(args: dict, ctx) -> Result:
    """formula"""
    sp = sympy()
    f = formula(args.get("formula"))
    variables = sorted(f.free_symbols, key=lambda s: s.name)
    if len(variables) > MAX_TABLE_VARIABLES:
        raise MathLabError(f"more than {MAX_TABLE_VARIABLES} variables: use 'satisfiable' instead")
    rows = [{**{v.name: int(b) for v, b in zip(variables, values)}, "value": int(out)}
            for values, out in _rows(f, variables)]
    trues = sum(r["value"] for r in rows)
    kind = "tautology" if trues == len(rows) else "contradiction" if trues == 0 else "contingent"
    result = Result(value={"variables": [v.name for v in variables], "rows": rows, "classification": kind},
                    method="evaluation of every row")
    sat = sp.satisfiable(f) is not False
    valid = sp.satisfiable(~f) is False
    expected = "tautology" if valid else "contradiction" if not sat else "contingent"
    result.check("SymPy SAT solver (DPLL) classification", expected == kind, expected)
    return result


@operation("logic", "satisfiability, tautology, equivalence of two formulas or entailment premises |= conclusion; "
                    "a model or counterexample given and checked by evaluation")
def propositional(args: dict, ctx) -> Result:
    """kind ('satisfiable' | 'tautology' | 'equivalent' | 'entails'), formula, other (equivalent), premises (list),
    conclusion"""
    sp = sympy()
    kind = str(args.get("kind") or "satisfiable")
    if kind == "equivalent":
        a, b = formula(args.get("formula")), formula(args.get("other"))
        target = ~sp.Equivalent(a, b)
        question = "equivalent"
    elif kind == "entails":
        premises = [formula(p) for p in args.get("premises") or []]
        conclusion = formula(args.get("conclusion"))
        target = sp.And(*premises, ~conclusion)
        question = "entailment holds"
    elif kind == "tautology":
        target = ~formula(args.get("formula"))
        question = "tautology"
    else:
        target = formula(args.get("formula"))
        question = "satisfiable"
    model = sp.satisfiable(target)
    if kind == "satisfiable":
        answer = model is not False
    else:
        answer = model is False                 # no counterexample
    data = {"question": question, "answer": answer}
    if model:
        data["model" if kind == "satisfiable" else "counterexample"] = {str(k): bool(v) for k, v in model.items()}
    result = Result(value=data, method="SymPy SAT (DPLL)")
    if model:
        result.check("the assignment evaluated in the formula", bool(target.subs(model)), "true under the assignment")
    variables = sorted(target.free_symbols, key=lambda s: s.name)
    if len(variables) <= MAX_TABLE_VARIABLES:
        exists = any(out for _values, out in _rows(target, variables))
        result.check("truth table over every assignment", exists == (model is not False), f"{2 ** len(variables)} rows")
    return result


@operation("logic", "normal forms: CNF, DNF and a minimal equivalent formula, proven equivalent to the original")
def normal_form(args: dict, ctx) -> Result:
    """formula, form ('cnf' | 'dnf' | 'simplest')"""
    sp = sympy()
    f = formula(args.get("formula"))
    form = str(args.get("form") or "simplest").lower()
    forms = {"cnf": lambda: sp.to_cnf(f, simplify=True), "dnf": lambda: sp.to_dnf(f, simplify=True),
             "simplest": lambda: sp.simplify_logic(f)}
    if form not in forms:
        raise MathLabError(f"form: one of {', '.join(forms)}")
    converted = forms[form]()
    result = Result(value={"form": form, "formula": sp.sstr(converted)}, method="SymPy (Quine-McCluskey)")
    result.check("equivalent to the original (no assignment distinguishes them)",
                 sp.satisfiable(~sp.Equivalent(f, converted)) is False, "SAT on the negated equivalence")
    return result


@operation("logic", "a binary relation on a finite set: reflexive, symmetric, antisymmetric, transitive, equivalence "
                    "classes or partial-order extremes, transitive closure; checked through the boolean matrix")
def relation_properties(args: dict, ctx) -> Result:
    """elements (list), pairs ([[a, b], ...])"""
    import numpy as np

    elements = list(args.get("elements") or [])
    pairs = {tuple(p) for p in args.get("pairs") or []}
    if not elements:
        elements = sorted({x for p in pairs for x in p}, key=str)
    index = {e: i for i, e in enumerate(elements)}
    n = len(elements)
    M = np.zeros((n, n), dtype=bool)
    for a, b in pairs:
        if a not in index or b not in index:
            raise MathLabError(f"pair ({a}, {b}) uses an element outside the set")
        M[index[a], index[b]] = True
    reflexive = all((e, e) in pairs for e in elements)
    symmetric = all((b, a) in pairs for a, b in pairs)
    antisymmetric = all(a == b or (b, a) not in pairs for a, b in pairs)
    transitive = all((a, d) in pairs for a, b in pairs for c, d in pairs if b == c)
    data = {"reflexive": reflexive, "symmetric": symmetric, "antisymmetric": antisymmetric, "transitive": transitive,
            "equivalence": reflexive and symmetric and transitive,
            "partial_order": reflexive and antisymmetric and transitive}
    result = Result(value=data, method="definitions on the pairs")
    result.check("matrix tests: diagonal, M = M^T, M^2 <= M", (bool(M.diagonal().all()) == reflexive and
                                                                bool((M == M.T).all()) == symmetric and
                                                                bool(((M.astype(int) @ M.astype(int) > 0) <= M).all())
                                                                == transitive), "boolean matrix")
    if data["equivalence"]:
        classes = []
        for e in elements:
            cls = sorted((b for a, b in pairs if a == e), key=str)
            if cls not in classes:
                classes.append(cls)
        data["equivalence_classes"] = classes
        result.check("classes partition the set", sorted((x for c in classes for x in c), key=str) ==
                     sorted(elements, key=str), f"{len(classes)} classes")
    if data["partial_order"]:
        data["minimal"] = [e for e in elements if not any((x, e) in pairs and x != e for x in elements)]
        data["maximal"] = [e for e in elements if not any((e, x) in pairs and x != e for x in elements)]
    closure = M.copy()
    for k in range(n):
        closure |= np.outer(closure[:, k], closure[k, :])
    data["transitive_closure"] = [[elements[i], elements[j]] for i in range(n) for j in range(n) if closure[i, j]]
    return result


@operation("logic", "a function between finite sets: injective, surjective, bijective, inverse; counted two ways")
def finite_function(args: dict, ctx) -> Result:
    """mapping ({x: f(x)}), codomain (list)"""
    mapping = {str(k): str(v) for k, v in (args.get("mapping") or {}).items()}
    codomain = [str(c) for c in (args.get("codomain") or sorted(set(mapping.values())))]
    images = list(mapping.values())
    injective = len(set(images)) == len(images)
    surjective = set(codomain) <= set(images)
    data = {"injective": injective, "surjective": surjective, "bijective": injective and surjective,
            "image": sorted(set(images))}
    if injective and surjective:
        data["inverse"] = {v: k for k, v in mapping.items()}
    result = Result(value=data, method="definitions")
    preimages = {c: [k for k, v in mapping.items() if v == c] for c in codomain}
    result.check("preimage sizes (all <= 1 iff injective, all >= 1 iff surjective)",
                 all(len(p) <= 1 for p in preimages.values()) == injective and
                 all(len(p) >= 1 for p in preimages.values()) == surjective, "counted")
    return result


@operation("logic", "first-order / SMT problems with Z3 (integers, reals, booleans, quantifiers) given in SMT-LIB 2 "
                    "or as constraints; the model is evaluated back")
def smt(args: dict, ctx) -> Result:
    """smtlib (SMT-LIB 2 text) or constraints (list of Z3 Python expressions over declared variables) +
    variables ({name: 'Int' | 'Real' | 'Bool'})"""
    try:
        import z3
    except ImportError:
        raise ModuleNotFoundError("z3", name="z3") from None
    solver = z3.Solver()
    solver.set("timeout", 60000)
    if args.get("smtlib"):
        solver.from_string(str(args["smtlib"]))
        constraints = list(solver.assertions())
    else:
        sorts = {"Int": z3.Int, "Real": z3.Real, "Bool": z3.Bool}
        names = {k: sorts[v](k) for k, v in (args.get("variables") or {}).items()}
        names.update({"And": z3.And, "Or": z3.Or, "Not": z3.Not, "Implies": z3.Implies, "ForAll": z3.ForAll,
                      "Exists": z3.Exists, "If": z3.If, "Distinct": z3.Distinct, "Sum": z3.Sum})
        constraints = []
        for text in args.get("constraints") or []:
            if re.search(r"__|import|lambda|open|exec|eval", str(text)):
                raise MathLabError(f"not a constraint: {text}")
            constraints.append(eval(str(text), {"__builtins__": {}}, names))   # noqa: S307 - names only, sandboxed
        solver.add(*constraints)
    status = solver.check()
    data = {"status": str(status)}
    result = Result(value=data, method=f"Z3 {z3.get_version_string()}")
    if status == z3.sat:
        model = solver.model()
        data["model"] = {str(d): str(model[d]) for d in model.decls()}
        ok = all(z3.is_true(model.eval(c, model_completion=True)) for c in constraints)
        result.check("every constraint true under the model", ok, f"{len(constraints)} constraints")
    elif status == z3.unsat:
        result.check("unsat: no model exists", None, "Z3 proof of unsatisfiability (not re-verified)")
        data["meaning"] = "the constraints are contradictory (a negated conjecture unsat = the conjecture holds)"
    else:
        data["meaning"] = "unknown (timeout or undecidable fragment)"
    return result
