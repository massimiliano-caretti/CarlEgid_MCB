"""
Numeric checks of results with free symbols (carlegid_math): identities, simplifications, antiderivatives and
parametric equation solutions compared at random rational points (fixed seed, poles skipped, exact rationals where
possible, else a relative tolerance). Every point agreeing marks the result verified with the method named; a mismatch
names the counterexample point. Run in the agent's Python with SymPy (skipped when none is found).
"""

from __future__ import annotations

import json
import subprocess

from tests.unit.domains.science.mathematics.test_mathematics_lab import LAB_PY, PYLIB, needs_lab, run_many

CORE_PROBE = """
import json, sys
sys.path.insert(0, sys.argv[1])
import sympy as sp
from carlegid_math.core import compare_at_points, same_function
x, y = sp.symbols("x y")
p = sp.Symbol("p", positive=True)
n = sp.Symbol("n", integer=True, positive=True)
cases = {
    "cancel": compare_at_points((x**2 - 1) / (x - 1), x + 1),
    "trig": compare_at_points(sp.sin(x)**2 + sp.cos(x)**2, sp.Integer(1)),
    "abs": compare_at_points(sp.sqrt(x**2), x),
    "pole_only": compare_at_points(1 / (x - x), sp.Integer(1)),
    "positive": compare_at_points(sp.sqrt(p**2), p),
    "integer": compare_at_points(sp.factorial(n + 1) / sp.factorial(n), n + 1),
    "again": compare_at_points(sp.sqrt(x**2), x),
}
out = {k: {"verdict": v.verdict, "detail": v.detail, "agreed": v.agreed, "exact": v.exact,
           "counterexample": v.counterexample} for k, v in cases.items()}
out["same_function"] = list(same_function(sp.atan(x) + sp.atan(1 / x), sp.pi / 2))
print("PROBE " + json.dumps(out))
"""


def probe(tmp_path) -> dict:
    script = tmp_path / "probe.py"
    script.write_text(CORE_PROBE, encoding="utf-8")
    run = subprocess.run([LAB_PY, str(script), str(PYLIB)], capture_output=True, text=True, timeout=600)
    line = next(line for line in run.stdout.splitlines() if line.startswith("PROBE "))
    return json.loads(line[len("PROBE "):])


@needs_lab
def test_random_rational_points_exact_numeric_and_counterexample(tmp_path):
    out = probe(tmp_path)
    # a rational function: compared exactly as rationals, the pole x = 1 never a problem
    assert out["cancel"]["verdict"] is True and out["cancel"]["exact"] == out["cancel"]["agreed"] == 6
    assert "random rational points" in out["cancel"]["detail"] and "seed 11" in out["cancel"]["detail"]
    # transcendental: numerically, within the relative tolerance
    assert out["trig"]["verdict"] is True and out["trig"]["exact"] == 0 and "within relative" in out["trig"]["detail"]
    # not an identity: the counterexample point is named
    wrong = out["abs"]
    assert wrong["verdict"] is False and wrong["counterexample"]["point"]["x"].startswith("-")
    assert f"x = {wrong['counterexample']['point']['x']}" in wrong["detail"]
    # every point a pole: undecided, never verified
    assert out["pole_only"]["verdict"] is None
    # assumptions respected: a positive symbol gets positive values, an integer one integers
    assert out["positive"]["verdict"] is True and out["integer"]["verdict"] is True
    # fixed seed: the same counterexample on every run
    assert out["again"]["counterexample"] == wrong["counterexample"]
    assert out["same_function"][0] is False and "different at x = " in out["same_function"][1]


@needs_lab
def test_parametric_solutions_and_steps_become_verified(tmp_path):
    results = run_many([
        ["solve", {"equation": "a*x = b", "variables": "x"}],
        ["solve", {"equation": "x^2 + p*x + q = 0", "variables": "x"}],
        ["solve", {"equation": "sqrt(x) = a", "variables": "x"}],
        ["verify_steps", {"steps": ["a*x + b = c", "a*x = c - b", "x = (c - b)/a"], "variables": ["x"]}],
        ["verify_steps", {"steps": ["a*x + b = c", "a*x = c + b"], "variables": ["x"]}],
        ["verify_steps", {"steps": ["(x + y)^2", "x^2 + 2*x*y + y^2", "x^2 + y^2"]}],
        ["rewrite", {"expression": "(x^3 - y^3)/(x - y)", "how": "cancel"}],
        ["integral", {"expression": "x*exp(a*x)", "variable": "x"}],
    ], tmp_path)
    assert all(r["ok"] for r in results), results
    linear, quadratic, root, steps_ok, steps_wrong, expansion, rewrite, antiderivative = results
    for answer in (linear, quadratic, root):
        # were "unverified" (no check at all): now checked at random parameter values
        assert answer["status"] == "verified", answer
        assert any("random rational parameter points" in c["detail"] for c in answer["checks"])
    assert steps_ok["status"] == "verified" and steps_ok["result"]["all_equivalent"] is True
    assert all("random rational parameter values" in c["detail"] for c in steps_ok["checks"])
    assert steps_wrong["status"] == "DISAGREEMENT"
    assert "different solution sets at a = " in steps_wrong["checks"][0]["detail"]
    assert expansion["result"]["first_wrong_step"] == 3
    assert "different at x = " in expansion["checks"][1]["detail"]
    assert rewrite["status"] == "verified" and antiderivative["status"] == "verified"


@needs_lab
def test_antiderivative_wrong_for_some_parameters_is_reported(tmp_path):
    # SymPy's antiderivative of sqrt(a^2 - x^2) assumes a > 0: differentiating it back gives -sqrt(a^2 - x^2) for
    # a < 0, inside the real domain of the integrand. The check says so, with the point.
    [answer] = run_many([["integral", {"expression": "sqrt(a^2 - x^2)", "variable": "x"}]], tmp_path)
    assert answer["ok"] and answer["status"] == "DISAGREEMENT"
    assert "different at a = -" in answer["checks"][0]["detail"]


@needs_lab
def test_parametric_inequalities(tmp_path):
    greater, square = run_many([["solve", {"equation": "x > a", "variables": "x"}],
                                ["solve", {"equation": "x^2 < a", "variables": "x"}]], tmp_path)
    # x > a: the parameter is taken real (it was a ConditionSet sent to a numeric root search, "no solution")
    assert greater["ok"] and greater["status"] == "verified" and "parameters real" in greater["assumptions"]
    assert greater["result"]["solution_set"] == "Interval.open(a, oo)"
    assert "concrete set agrees with the concrete inequality" in greater["checks"][0]["detail"]
    # no closed form with a parameter: undecided and said so, never an empty "solutions" list
    assert square["ok"] and square["status"] == "unverified" and "solutions" not in square["result"]
