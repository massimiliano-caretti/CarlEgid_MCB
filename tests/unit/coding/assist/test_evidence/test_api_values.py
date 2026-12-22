"""
agent.test_evidence, the static part (engine/coding/assist/test_evidence/api.py, values.py, plan.py):

  - Python: public functions and classes with their parameters, the comparisons' boundaries (constants resolved,
    len(...) and Decimal exponents), the dotted import path; private names and exception classes are left out
  - JavaScript: exported functions, arrows and classes (ESM and CommonJS), destructured options, the keys read from
    a parameter and the comparisons, with strings, comments and regular expressions blanked first
  - samples: both sides of every boundary, a palette by parameter name first, long strings written as a repetition
  - the plan: one target per function / class, each case with the parameter it varies; a literal default is passed
"""

from __future__ import annotations

from engine.coding.assist.test_evidence import api as A
from engine.coding.assist.test_evidence import values as V
from engine.coding.assist.test_evidence.plan import module_plan

PY_SOURCE = '''
from decimal import Decimal

LIMIT = 1000


class Overdrawn(Exception):
    pass


class Wallet:
    FEE_FROM = Decimal("500.00")

    def __init__(self, owner):
        self.owner = owner
        self.balance = Decimal("0")

    def deposit(self, amount):
        if amount <= 0:
            raise ValueError("amount must be positive")
        self.balance += amount

    def withdraw(self, amount):
        if amount > self.FEE_FROM:
            amount = amount + Decimal("1.00")
        if amount > self.balance:
            raise Overdrawn(f"needs {amount}")
        self.balance -= amount
        return amount

    def _private(self):
        return 1


def grade(score, strict=False):
    if score >= LIMIT:
        return "top"
    return "low"


def label(title):
    if len(title) > 3:
        return title[:3]
    return title


def _hidden():
    return 0
'''

JS_SOURCE = '''
// a comment with a > 3 comparison that is not code
const MIN_AGE = 18;
const PATTERN = /a>b/;

export function validateAge(age) {
  if (age < MIN_AGE) return ["too young"];
  return [];
}

export const shout = (text, { suffix = "!" } = {}) => text.toUpperCase() + suffix;

export function describe(user) {
  return `${user.name} (${user.email})`;
}

function internal() { return "x > 1"; }

export class Counter {
  constructor(start = 0) { this.value = start; }
  add(step) { if (step > 10) throw new RangeError("step too big"); this.value += step; return this.value; }
}
'''


def test_python_api_reads_public_names_parameters_and_boundaries():
    api = A.python_api("wallet/core.py", PY_SOURCE)
    assert api is not None and api.language == V.PY and api.module == "wallet.core"
    assert api.names == ["grade", "label", "Overdrawn", "Wallet"]
    grade = api.functions[0]
    assert [p.name for p in grade.params] == ["score", "strict"] and grade.params[1].has_default
    wallet = api.classes[1]
    assert wallet.init is not None and [m.name for m in wallet.methods] == ["deposit", "withdraw"]
    values = {(b.subject, b.value) for b in api.boundaries}
    assert ("score", "1000") in values and ("amount", "500.00") in values and ("amount", "0") in values
    assert V.Boundary("title", "3", "length") in api.boundaries
    assert api.decimal


def test_python_api_skips_unparsable_files_and_other_languages(tmp_path):
    assert A.python_api("broken.py", "def f(:\n") is None
    (tmp_path / "notes.txt").write_text("x")
    assert A.read_module(tmp_path, "notes.txt") is None and A.read_module(tmp_path, "missing.py") is None


def test_javascript_api_reads_exports_options_keys_and_comparisons():
    api = A.javascript_api("src/check.js", JS_SOURCE)
    assert api is not None and api.language == V.JS and not api.commonjs
    assert set(api.names) == {"validateAge", "shout", "describe", "Counter"}
    shout = next(f for f in api.functions if f.name == "shout")
    assert shout.params[1].options == {"suffix": "!"}
    describe = next(f for f in api.functions if f.name == "describe")
    assert set(describe.params[0].keys) == {"name", "email"}
    values = {(b.subject, b.value) for b in api.boundaries}
    assert ("age", "18") in values and ("step", "10") in values
    assert not any(b.value == "3" for b in api.boundaries)         # the comment's "a > 3" is not code
    counter = next(k for k in api.classes if k.name == "Counter")
    assert [m.name for m in counter.methods] == ["add"]


def test_javascript_api_knows_commonjs_exports():
    api = A.javascript_api("lib/sum.js", "function sum(a, b) { return a + b; }\nmodule.exports = { sum };\n")
    assert api is not None and api.commonjs and api.names == ["sum"]


def test_blank_js_hides_strings_comments_and_regular_expressions_but_keeps_offsets():
    text = 'const a = "x > 1"; // b < 2\nconst r = /c>d/g; const t = `e ${f > 3}`;'
    blank = A.blank_js(text)
    assert len(blank) == len(text)
    assert "x > 1" not in blank and "b < 2" not in blank and "c>d" not in blank


def test_samples_cover_both_sides_of_every_boundary_and_render_per_language():
    style = V.NumberStyle(decimal=True, scale="0.01")
    numbers = V.boundary_numbers([V.Boundary("amount", "500.00")], style)
    rendered = [V.render(n) for n in numbers]
    assert "Decimal('499.99')" in rendered and "Decimal('500.00')" in rendered and "Decimal('500.01')" in rendered
    assert V.render(V.dec("1.50"), V.JS) == "1.50" and V.render(None, V.JS) == "null" and V.render(None) == "None"
    long = "a" * 243 + "@example.com"
    assert V.render(long) == "'a' * 243 + '@example.com'"
    assert V.render(long, V.JS) == '"a".repeat(243) + "@example.com"'


def test_string_samples_put_the_name_palette_first_then_the_length_edges():
    marked = V.string_samples_marked("email", [V.Boundary("email", "254", "length")])
    texts = [text for text, _ in marked]
    assert any("@" in text for text, edge in marked if not edge)          # the e-mail palette
    edges = [text for text, edge in marked if edge]
    assert {len(t) for t in edges} >= {253, 254, 255}
    assert texts.index(next(t for t, e in marked if not e)) < texts.index(edges[0])


def test_kind_of_reads_annotations_defaults_then_names_in_their_case():
    assert V.kind_of("amount") == V.kind_of("itemCount") == V.kind_of("discount") == V.kind_of("x", "int") == "number"
    assert V.kind_of("account") == V.kind_of("user") == V.kind_of("userId") == V.kind_of("email") == "str"
    assert V.kind_of("useCache") == V.kind_of("strict") == V.kind_of("flag", "", True) == "bool"
    assert V.kind_of("onChange") == "str" and V.kind_of("callback") == "callable" and V.kind_of("options") == "dict"


def test_module_plan_has_a_target_per_function_and_class_and_varies_one_parameter_per_case():
    api = A.python_api("wallet/core.py", PY_SOURCE)
    plan = module_plan(api)
    names = [t["name"] for t in plan["targets"]]
    assert names == ["grade", "label", "Wallet"]                                    # the exception class is not probed
    grade = plan["targets"][0]
    assert len(grade["cases"]) == len(grade["varied"]) <= 14
    scores = {V.render(case[0]) for case in grade["cases"]}                # a Decimal module: Decimal samples
    assert {"Decimal('999.99')", "Decimal('1000')", "Decimal('1000.01')"} <= scores
    assert any(len(case) == 2 and case[1] is False for case in grade["cases"])  # the literal default passed
    plain = module_plan(A.python_api("grades.py", "LIMIT = 10\n\ndef grade(score):\n    return score >= LIMIT\n"))
    assert {9, 10, 11} <= {case[0] for case in plain["targets"][0]["cases"]}   # compared with a number: a number
    titles = [case[0] for case in plan["targets"][1]["cases"]]
    assert {len(t) for t in titles} >= {2, 3, 4}                           # both sides of len(title) > 3
    wallet = plan["targets"][2]
    assert {m["name"] for m in wallet["methods"]} == {"deposit", "withdraw"}
