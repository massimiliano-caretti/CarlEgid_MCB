"""
Numeric checks of symbolic results that still have free symbols (parameters): the result is checked at several
random RATIONAL values of them (exact substitution; positive unless the symbol says otherwise; fixed seed), so a
correct parametric integral, limit, series, derivative or solution is "verified" / "numeric" instead of
"unverified", and a wrong one is caught. Both math helpers: engine/sandbox/helpers/math_engine.py (the `math` tool)
and pylib/carlegid_math (the mathematical laboratory). Run in a Python with SymPy (skipped when none is found).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
HELPERS = ROOT / "engine" / "sandbox" / "helpers"


def find_python(*modules: str) -> str | None:
    candidates = [os.environ.get("CARLEGID_AGENT_PYTHON"),
                  str(Path.home() / "miniforge3" / "envs" / "chatbot_agent" / "bin" / "python"), sys.executable]
    for candidate in candidates:
        if candidate and Path(candidate).exists() and subprocess.run(
                [candidate, "-c", "import " + ", ".join(modules)], capture_output=True, timeout=120).returncode == 0:
            return candidate
    return None


LAB_PY = find_python("sympy", "mpmath", "numpy", "scipy")
pytestmark = pytest.mark.skipif(LAB_PY is None, reason="no Python with sympy, mpmath, numpy, scipy")

RUNNER = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, sys.argv[1] + "/pylib")
import sympy as sp
import math_engine as me
import carlegid_math as gm
from carlegid_math import core

out = {}
calls = json.loads(sys.argv[2])
for key, kind, name, args in calls:
    try:
        if kind == "me":
            out[key] = me.compute({"operation": name, **args})
        else:
            out[key] = gm.run(name, args, gm.Context(digits=15, outputs="", seed=0))
    except Exception as exc:
        out[key] = {"error": type(exc).__name__ + ": " + str(exc)}
a, b, n = sp.Symbol("a"), sp.Symbol("b"), sp.Symbol("n", integer=True)
neg = sp.Symbol("q", negative=True)
out["residual_branch"] = me.residual_check(sp, sp.sqrt(a**2) - a, 15)
out["residual_wrong"] = me.residual_check(sp, a - 1, 15)
out["residual_constant"] = me.residual_check(sp, sp.Integer(0), 15)
points = core.positive_parameter_values([a, n, neg], count=3)
out["points"] = [[str(v[a]), str(v[n]), str(v[neg]), v[a].is_Rational, v[n].is_Integer] for v in points]
out["points_again"] = [[str(v[a]), str(v[n]), str(v[neg])] for v in core.positive_parameter_values([a, n, neg], count=3)]
print("RESULTS " + json.dumps(out, default=str))
"""

CALLS = [
    ("me_integral", "me", "integrate", {"expression": "a*x**2 + b", "variable": "x", "lower": "0", "upper": "c"}),
    ("me_derivative", "me", "differentiate", {"expression": "sin(a*x)*exp(b*x)", "variable": "x"}),
    ("me_derivative_plain", "me", "differentiate", {"expression": "sin(x)", "variable": "x"}),
    ("me_limit", "me", "limit", {"expression": "sin(a*x)/x", "variable": "x", "point": "0"}),
    ("me_series", "me", "series", {"expression": "exp(a*x)", "variable": "x", "point": "0", "order": 5}),
    ("gm_integral", "gm", "integral", {"expression": "a*x**2 + b", "variable": "x", "lower": "0", "upper": "c"}),
    ("gm_integral_plain", "gm", "integral", {"expression": "x**2", "variable": "x", "lower": "0", "upper": "1"}),
    ("gm_limit", "gm", "limit", {"expression": "sin(a*x)/x", "variable": "x", "point": "0"}),
    ("gm_limit_infinite", "gm", "limit", {"expression": "a/x**2", "variable": "x", "point": "0"}),
    ("gm_taylor", "gm", "taylor", {"expression": "exp(a*x)", "variable": "x", "point": "0", "order": 5}),
    ("gm_taylor_plain", "gm", "taylor", {"expression": "cos(x)", "variable": "x", "point": "0", "order": 6}),
]


@pytest.fixture(scope="module")
def results() -> dict:
    run = subprocess.run([LAB_PY, "-I", "-c", RUNNER, str(HELPERS), json.dumps(CALLS)], capture_output=True,
                         text=True, timeout=600)
    line = next((ln for ln in run.stdout.splitlines() if ln.startswith("RESULTS ")), None)
    assert line, run.stderr[-2000:]
    return json.loads(line[len("RESULTS "):])


def only_check(result: dict) -> dict:
    assert "error" not in result, result
    assert len(result["checks"]) == 1, result["checks"]
    return result["checks"][0]


@pytest.mark.parametrize("key", ["me_integral", "me_derivative", "me_limit", "me_series"])
def test_math_tool_checks_parametric_results_at_random_rational_points(results, key):
    check = only_check(results[key])
    assert check["outcome"] == "numeric", check
    assert "random parameter values" in check["solution"]
    assert "random rational parameter values" in check["details"][0]


def test_math_tool_results_without_parameters_are_unchanged(results):
    check = only_check(results["me_derivative_plain"])
    assert check["solution"] == "numeric derivative at x = 3/7" and check["outcome"] == "numeric"


@pytest.mark.parametrize("key", ["gm_integral", "gm_limit", "gm_taylor"])
def test_lab_marks_parametric_results_verified(results, key):
    assert results[key]["status"] == "verified", results[key]
    assert "random parameter values" in only_check(results[key])["method"]


def test_lab_results_without_parameters_keep_their_checks(results):
    assert only_check(results["gm_integral_plain"])["method"] == "numeric quadrature (mpmath tanh-sinh)"
    assert only_check(results["gm_taylor_plain"])["method"] == "polynomial vs function close to the point"
    assert results["gm_integral_plain"]["status"] == results["gm_taylor_plain"]["status"] == "verified"


def test_a_parametric_infinite_limit_is_not_a_crash(results):
    assert "error" not in results["gm_limit_infinite"], results["gm_limit_infinite"]
    assert results["gm_limit_infinite"]["status"] in ("verified", "unverified")


def test_residuals_with_free_symbols(results):
    outcome, detail = results["residual_branch"]
    assert outcome == "numeric" and "random rational values" in detail     # zero for the (positive) samples
    outcome, detail = results["residual_wrong"]
    assert outcome == "unknown" and "not zero at" in detail                 # never a rejection on samples alone
    assert results["residual_constant"][0] == "exact"


def test_parameter_points_are_exact_reproducible_and_respect_assumptions(results):
    for a, n, q, a_is_rational, n_is_integer in results["points"]:
        assert a_is_rational and n_is_integer
        assert not a.startswith("-") and not n.startswith("-") and q.startswith("-")
    assert results["points_again"] == [row[:3] for row in results["points"]]


def test_a_wrong_parametric_result_disagrees():
    """The lab's check helper: a closed form that is wrong at the sample points is a DISAGREEMENT, not verified."""
    code = (
        "import sys, json\nsys.path.insert(0, sys.argv[1])\nimport sympy as sp\nfrom carlegid_math import core\n"
        "a = sp.Symbol('a')\n"
        "good = core.at_parameter_points(lambda v: (core.close(sp.N((a / 2).subs(v)), "
        "complex(sp.N(sp.integrate(a * sp.Symbol('x'), (sp.Symbol('x'), 0, 1)).subs(v)))), 'ok'), [a])\n"
        "bad = core.at_parameter_points(lambda v: (core.close(sp.N((a / 3).subs(v)), "
        "complex(sp.N((a / 2).subs(v)))), 'differs'), [a])\n"
        "print('OUT ' + json.dumps([good[0], bad[0]]))\n")
    run = subprocess.run([LAB_PY, "-I", "-c", code, str(HELPERS / "pylib")], capture_output=True, text=True,
                         timeout=300)
    line = next(ln for ln in run.stdout.splitlines() if ln.startswith("OUT "))
    assert json.loads(line[4:]) == [True, False]
