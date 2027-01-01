"""
The mathematical laboratory (engine/sandbox/helpers/pylib/carlegid_math) run in a Python with SymPy / SciPy (the
agent's environment; skipped when none is found): the benchmark set of problems with known answers (0 errors),
every area with values computed independently here or taken from textbooks, the independent checks agreeing on
correct results and DISAGREEING (or rejecting) on wrong ones, non-Euclidean anti-confusion rules (space declared,
model required, angle sums), files written only as new files in the outputs folder, and the helper protocol
(catalogue, missing library, bad operation).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[5]
PYLIB = ROOT / "engine" / "sandbox" / "helpers" / "pylib"
HELPER = ROOT / "engine" / "sandbox" / "helpers" / "mathlab_engine.py"


def find_python(*modules: str) -> str | None:
    candidates = [os.environ.get("CARLEGID_AGENT_PYTHON"),
                  str(Path.home() / "miniforge3" / "envs" / "chatbot_agent" / "bin" / "python"), sys.executable]
    for candidate in candidates:
        if candidate and Path(candidate).exists() and subprocess.run(
                [candidate, "-c", "import " + ", ".join(modules)], capture_output=True, timeout=120).returncode == 0:
            return candidate
    return None


LAB_PY = find_python("sympy", "mpmath", "numpy", "scipy", "networkx", "matplotlib")
needs_lab = pytest.mark.skipif(LAB_PY is None, reason="no Python with sympy, scipy, networkx, matplotlib")

RUNNER = """
import json, sys
sys.path.insert(0, sys.argv[1])
import carlegid_math as gm
calls = json.loads(open(sys.argv[2]).read())
out = []
for name, args in calls:
    try:
        out.append({"ok": True, **gm.run(name, args, gm.Context(outputs=sys.argv[3]))})
    except Exception as exc:
        out.append({"ok": False, "error": type(exc).__name__ + ": " + str(exc)})
print("RESULTS " + json.dumps(out, default=str))
"""


def run_many(calls: list, tmp_path: Path) -> list[dict]:
    script = tmp_path / "runner.py"
    script.write_text(RUNNER, encoding="utf-8")
    data = tmp_path / "calls.json"
    data.write_text(json.dumps(calls), encoding="utf-8")
    outputs = tmp_path / "outputs"
    outputs.mkdir(exist_ok=True)
    run = subprocess.run([LAB_PY, str(script), str(PYLIB), str(data), str(outputs)], capture_output=True, text=True,
                         timeout=900)
    line = next(line for line in run.stdout.splitlines() if line.startswith("RESULTS "))
    return json.loads(line[len("RESULTS "):])


def helper(request: dict) -> dict:
    run = subprocess.run([LAB_PY, "-I", str(HELPER), json.dumps(request)], capture_output=True, text=True, timeout=300)
    line = [x for x in run.stdout.splitlines() if x.startswith("CARLEGID_MATHLAB_RESULT ")][-1]
    return json.loads(line.split(" ", 1)[1])


@needs_lab
def test_benchmark_problems_have_zero_errors(tmp_path):
    from engine.domains.science.mathematics.benchmark import PROBLEMS, extract, score_answer

    answers = run_many([[p.operation, p.args] for p in PROBLEMS], tmp_path)
    misses = []
    for problem, answer in zip(PROBLEMS, answers):
        if not answer["ok"] or answer["status"] == "DISAGREEMENT":
            misses.append((problem.key, answer))
            continue
        value = extract(answer, problem.path)
        if not score_answer(json.dumps(value, default=str), problem.expected, rel=1e-8):
            misses.append((problem.key, value))
    assert misses == [], misses
    assert len(PROBLEMS) >= 20


def test_score_answer_reads_a_chat_reply():
    from engine.domains.science.mathematics.benchmark import score_answer

    assert score_answer("Le soluzioni sono x = 2 e x = 3.", "2; 3")
    assert score_answer("L'integrale vale √π ≈ 1,7724538509", "1.7724538509", rel=1e-9)
    assert not score_answer("x = 2 soltanto", "2; 3")
    assert score_answer("y(x) = cos(x)", "cos(x)") and not score_answer("y = sin x", "cos(x)")


AREA_CALLS = [
    # analysis
    ("derivative", {"expression": "x^3*sin(x)"}, lambda r: r["result"] == "x**2*(x*cos(x) + 3*sin(x))"),
    ("integral", {"expression": "x*exp(x)"}, lambda r: r["result"] == "(x - 1)*exp(x)"),
    ("residue", {"expression": "1/(z^2+1)", "variable": "z", "point": "I"}, lambda r: r["result"] == "-I/2"),
    ("surface_integral", {"field": ["x", "y", "z"], "surface": ["sin(u)*cos(v)", "sin(u)*sin(v)", "cos(u)"],
                          "u": ["u", 0, "pi"], "v": ["v", 0, "2*pi"]}, lambda r: r["result"]["value"] == "4*pi"),
    ("integral_theorem", {"theorem": "gauss", "field": ["x**2", "y", "z"],
                          "region": {"x": [0, 1], "y": [0, 2], "z": [0, 3]}}, lambda r: r["result"]["flux"] == 18),
    # algebra
    ("solve", {"equation": "|x-1| < 3"}, lambda r: r["result"]["solution_set"] == "Interval.open(-2, 4)"),
    ("groebner", {"polynomials": ["x^2+y^2-1", "x-y"], "variables": ["x", "y"], "member": "2*y^2-1"},
     lambda r: r["result"]["member"]["in_ideal"] is True),
    ("group", {"generators": ["(0 1 2 3 4)", "(0 1)"]}, lambda r: r["result"]["order"] == 120),
    ("galois_group", {"expression": "x^3-3x-1"}, lambda r: r["result"]["contained_in_alternating_group"] is True),
    ("finite_field", {"p": 2, "modulus": "x^3+x+1", "a": "x", "kind": "inverse"},
     lambda r: r["result"]["value"] == "x**2 + 1"),
    # linear algebra
    ("diagonalize", {"matrix": [[1, 1], [0, 1]]}, lambda r: r["result"]["diagonalizable"] is False),
    ("gaussian_elimination", {"matrix": [[1, 1], [2, 2]], "rhs": [1, 3]},
     lambda r: r["result"]["system"].startswith("inconsistent")),
    ("quadratic_form", {"expression": "x^2+4*x*y+y^2"}, lambda r: r["result"]["classification"] == "indefinite"),
    # geometry
    ("triangle", {"a": 6, "b": 8, "A": 40}, lambda r: isinstance(r["result"], list) and len(r["result"]) == 2),
    ("conic", {"equation": "x*y = 1"}, lambda r: r["result"]["type"] == "hyperbola"),
    ("surface", {"graph": "x^2+y^2", "at": {"x": 0, "y": 0}}, lambda r: r["result"]["at"]["K"] == 4),
    # differential equations, statistics, discrete, number theory
    ("ode_numeric", {"equations": ["y", "-x"], "variables": ["x", "y"], "t_span": [0, 3.141592653589793],
                     "initial": [1, 0], "times": [3.141592653589793]}, lambda r: abs(r["result"]["x"][0] + 1) < 1e-8),
    ("equilibria", {"equations": ["y", "-x-y"], "variables": ["x", "y"]},
     lambda r: r["result"]["equilibria"][0]["type"].startswith("stable focus")),
    ("lyapunov", {"map": "4*x*(1-x)"}, lambda r: abs(r["result"]["lyapunov_exponent"] - 0.6931) < 0.01),
    ("hypothesis_test", {"kind": "anova", "groups": [[1, 2, 3], [2, 3, 4], [5, 6, 7]]},
     lambda r: abs(r["result"]["statistic"] - 13.0) < 1e-9),
    ("markov_chain", {"matrix": [[0.9, 0.1], [0.5, 0.5]]},
     lambda r: abs(r["result"]["stationary"][0] - 5 / 6) < 1e-12),
    ("recurrence", {"equation": "a(n) = a(n-1) + a(n-2)", "initial": {"a(0)": 0, "a(1)": 1}},
     lambda r: r["result"]["first_terms"][:8] == [0, 1, 1, 2, 3, 5, 8, 13]),
    ("integer_info", {"n": 360}, lambda r: r["result"]["totient"] == 96 and r["result"]["sigma"] == 1170),
    ("elliptic_curve", {"a": 2, "b": 3, "p": 97, "P": [3, 6]}, lambda r: r["result"]["order_of_P"] == 5),
    # graphs, logic, numerics, optimisation, transforms
    ("max_flow", {"edges": [["s", "a", 10], ["s", "b", 5], ["a", "b", 15], ["a", "t", 10], ["b", "t", 10]],
                  "source": "s", "target": "t"}, lambda r: r["result"]["max_flow"] == 15.0),
    ("propositional", {"kind": "equivalent", "formula": "p -> q", "other": "~q -> ~p"},
     lambda r: r["result"]["answer"] is True),
    ("root_finding", {"expression": "x^2 - 2", "method": "newton", "x0": 1},
     lambda r: abs(r["result"]["root"] - 2 ** 0.5) < 1e-14),
    ("lagrange", {"expression": "x*y", "constraints": ["x^2 + y^2 = 2"], "variables": ["x", "y"]},
     lambda r: r["result"]["maximum"] == 1 and r["result"]["minimum"] == -1),
    ("fourier_transform", {"expression": "exp(-t^2)"}, lambda r: r["result"] == "sqrt(pi)*exp(-w**2/4)"),
    # applied, finance, games, experimental, steps
    ("beam", {"length": 2, "EI": 1000, "q": 5, "supports": "cantilever"},
     lambda r: r["result"]["max_abs_deflection"] == "1/100"),
    ("amortization", {"loan": 1200, "rate": 0.01, "n": 12, "method": "italian"},
     lambda r: abs(r["result"]["total_interest"] - 78.0) < 1e-9),
    ("zero_sum", {"A": [[3, -1], [-2, 4]]}, lambda r: abs(r["result"]["value"] - 1.0) < 1e-9),
    ("integer_relation", {"values": ["atan(1)", "atan(1/5)", "atan(1/239)"]},
     lambda r: r["result"]["relation"] in ([1, -4, 1], [-1, 4, -1])),
    ("test_conjecture", {"predicate": "isprime(n**2 + n + 41)", "start": 0, "stop": 45},
     lambda r: r["result"]["counterexamples"] == [40, 41, 44]),
    ("generate_exercises", {"topic": "derivative", "level": 3, "count": 3, "seed": 7},
     lambda r: len(r["result"]["exercises"]) == 3),
]


@needs_lab
def test_every_area_computes_known_values_and_the_checks_agree(tmp_path):
    answers = run_many([[name, args] for name, args, _ in AREA_CALLS], tmp_path)
    failures = []
    for (name, args, expected), answer in zip(AREA_CALLS, answers):
        if not answer["ok"] or answer["status"] != "verified" or not expected(answer):
            failures.append((name, answer.get("result", answer.get("error")), answer.get("checks")))
    assert failures == []


@needs_lab
def test_wrong_things_are_caught(tmp_path):
    calls = [
        ["solve", {"equation": "log(x) + log(x-2) = log(3)"}],                 # -1 is extraneous
        ["verify_steps", {"steps": ["2*x + 3 = 7", "2*x = 10", "x = 5"]}],     # an arithmetic slip
        ["verify_steps", {"steps": ["sqrt(x) = x - 2", "x = (x-2)^2"]}],        # squaring adds a root
        ["hyperbolic_distance", {"p": [0, 0], "q": [0.5, 0]}],                  # no model declared
        ["test_conjecture", {"predicate": "n**2 + 1 > 2*n", "start": 1, "stop": 10}],
    ]
    answers = run_many(calls, tmp_path)
    rejected = answers[0]["result"]["rejected_candidates"]
    assert answers[0]["result"]["solutions"] == [3] and rejected[0]["candidate"] == -1
    assert answers[1]["status"] == "DISAGREEMENT" and answers[1]["result"]["first_wrong_step"] == 2
    assert answers[2]["result"]["steps"][0]["verdict"] == "NOT equivalent" and "gained {1}" in \
        answers[2]["result"]["steps"][0]["detail"]
    assert not answers[3]["ok"] and "declare the model" in answers[3]["error"]
    assert answers[4]["result"]["counterexamples"] == [1]


@needs_lab
def test_non_euclidean_answers_declare_the_space_and_respect_the_angle_rules(tmp_path):
    calls = [
        ["hyperbolic_triangle", {"model": "halfplane", "vertices": [[0, 1], [1, 2], [-1, 3]]}],
        ["spherical_triangle", {"vertices": [[0, 0], [0, 90], [90, 0]], "radius": 2}],
        ["triangle", {"a": 3, "b": 4, "c": 5}],
        ["hyperbolic_distance", {"model": "klein", "p": [0.1, 0.3], "q": [-0.4, 0.2]}],
        ["riemannian", {"preset": "hyperbolic_halfplane"}],
    ]
    hyperbolic, spherical, euclidean, klein, metric = run_many(calls, tmp_path)
    assert hyperbolic["space"]["space"] == "hyperbolic plane H^2" and "K = -1" in hyperbolic["space"]["curvature"]
    assert hyperbolic["result"]["angle_sum_deg"] < 180 and hyperbolic["result"]["area"] > 0
    assert spherical["result"]["angle_sum_deg"] == pytest.approx(270) and spherical["result"]["area"] == \
        pytest.approx(4 * 3.141592653589793 / 2)
    assert euclidean["space"]["curvature"] == "K = 0"
    assert any("second model" in c["method"] or "hyperboloid" in c["method"] for c in klein["checks"])
    assert metric["result"]["scalar_curvature"] == "-2/R**2" and metric["status"] == "verified"


@needs_lab
def test_files_are_new_files_in_the_outputs_folder(tmp_path):
    calls = [["plot_function", {"expression": "x^2", "filename": "graph"}],
             ["plot_function", {"expression": "x^3", "filename": "graph"}],
             ["write_math_file", {"kind": "ggb", "commands": ["A = (1, 2)", "f(x) = x^2"]}],
             ["write_math_file", {"kind": "mps", "c": [3, 5], "A_ub": [[1, 0]], "b_ub": [4], "maximize": True}]]
    first, second, ggb, mps = run_many(calls, tmp_path)
    outputs = tmp_path / "outputs"
    assert Path(first["result"]["file"]).name == "graph.png" and Path(second["result"]["file"]).name == "graph_2.png"
    assert all(Path(a["result"]["file"]).parent == outputs for a in (first, second, ggb, mps))
    assert ggb["status"] == "verified" and mps["status"] == "verified"
    read = run_many([["read_math_file", {"path": ggb["result"]["file"]}],
                     ["read_math_file", {"path": mps["result"]["file"]}]], tmp_path)
    assert len(read[0]["result"]["expressions"]) == 2 and read[1]["result"]["model"]["c"] == [-3.0, -5.0]


@needs_lab
def test_helper_protocol():
    catalogue = helper({"operation": "catalogue", "args": {"area": "noneuclid"}})
    assert catalogue["ok"] and "hyperbolic_triangle" in catalogue["result"]
    assert "model" in catalogue["result"]["hyperbolic_triangle"]["arguments"]
    bad = helper({"operation": "teleport", "args": {}})
    assert not bad["ok"] and "unknown operation" in bad["error"]
    code = helper({"operation": "integral", "args": {"expression": "__import__('os')"}})
    assert not code["ok"] and "not a formula" in code["error"]


def test_missing_library_is_reported_by_the_helper(tmp_path):
    """In a Python without SymPy the helper names the missing module instead of failing obscurely."""
    probe = subprocess.run([sys.executable, "-c", "import importlib.util as u; print(bool(u.find_spec('mpmath')))"],
                           capture_output=True, text=True, check=True)
    if probe.stdout.strip() == "True":
        pytest.skip("the test interpreter has mpmath")
    run = subprocess.run([sys.executable, "-I", str(HELPER), json.dumps({"operation": "limit",
                                                                          "args": {"expression": "1/x"}})],
                         capture_output=True, text=True, timeout=60)
    answer = json.loads([x for x in run.stdout.splitlines() if x.startswith("CARLEGID_MATHLAB_RESULT ")][-1]
                        .split(" ", 1)[1])
    assert answer["ok"] is False and answer["missing"] in ("mpmath", "sympy")


# Agent review I181 ("only 8 lab tests for ~100 operations"): the operations no other test called, each with a value
# known from a textbook or computed by hand (continued fraction of 415/93, Wilson interval of 50/100, the half-power
# gain of a Butterworth filter, the IRR of -100, 60, 60...)
MORE_AREA_CALLS = [
    ("gcd_lcm", {"a": 84, "b": 36}, lambda r: (r["result"]["gcd"], r["result"]["lcm"]) == (12, 252)),
    ("continued_fraction", {"value": "415/93"}, lambda r: r["result"]["coefficients"] == [4, 2, 6, 7]),
    ("modular", {"kind": "inverse", "a": 3, "m": 11}, lambda r: r["result"]["inverse"] == 4),
    ("annuity", {"rate": 0.05, "n": 10, "payment": 100}, lambda r: abs(r["result"]["present_value"] - 772.17349) < 1e-4),
    ("interest", {"principal": 1000, "rate": 0.05, "years": 10},
     lambda r: abs(r["result"]["future_value"] - 1000 * 1.05 ** 10) < 1e-9),
    ("npv_irr", {"cashflows": [-100, 60, 60], "rate": 0.1},
     lambda r: abs(r["result"]["npv"] - (-100 + 60 / 1.1 + 60 / 1.21)) < 1e-9 and abs(r["result"]["irr"] - 0.130662) < 1e-6),
    ("normal_form", {"formula": "(p | q) & (p | ~q)", "form": "simplest"}, lambda r: r["result"]["formula"] == "p"),
    ("relation_properties", {"elements": [1, 2, 3], "pairs": [[1, 1], [2, 2], [3, 3], [1, 2], [2, 1]]},
     lambda r: r["result"]["equivalence"] is True and r["result"]["equivalence_classes"] == [[1, 2], [3]]),
    ("coloring", {"edges": [[1, 2], [2, 3], [3, 1]]}, lambda r: r["result"]["chromatic_number"] == 3),
    ("spanning_tree", {"edges": [["a", "b", 1], ["b", "c", 2], ["a", "c", 3]]}, lambda r: r["result"]["total_weight"] == 3),
    ("gram_schmidt", {"vectors": [[3, 1], [2, 2]], "normalize": False}, lambda r: r["result"][1] == ["-2/5", "6/5"]),
    ("subspaces", {"matrix": [[1, 2], [2, 4]]}, lambda r: r["result"]["kernel_basis"] == [[-2, 1]]),
    ("factorize", {"matrix": [[4, 2], [2, 3]], "kind": "cholesky"}, lambda r: r["result"]["L"] == [[2, 0], [1, "sqrt(2)"]]),
    ("quadrature", {"expression": "x^2", "a": 0, "b": 1, "rule": "simpson", "n": 2},
     lambda r: abs(r["result"]["value"] - 1 / 3) < 1e-15),
    ("interpolation", {"x": [0, 1, 2], "y": [1, 3, 7], "kind": "polynomial", "at": 3},
     lambda r: r["result"]["polynomial"] == "x**2 + x + 1" and r["result"]["value_at"] == 13),
    ("ode_methods", {"expression": "y", "t0": 0, "y0": 1, "t1": 1, "steps": 1, "method": "euler"},
     lambda r: r["result"]["euler"]["value"] == 2),
    ("implicit_derivative", {"equation": "x^2 + y^2 = 25"}, lambda r: r["result"] == "-x/y"),
    ("fourier_series", {"expression": "x", "variable": "x", "terms": 3},
     lambda r: r["result"]["partial_sum"] == "2*sin(x) - sin(2*x) + 2*sin(3*x)/3"),
    ("contour_integral", {"expression": "1/z", "variable": "z"}, lambda r: r["result"]["integral"] == "2*I*pi"),
    ("multiple_integral", {"expression": "x*y", "limits": [["y", "0", "x"], ["x", "0", "1"]]},
     lambda r: r["result"]["exact"] == "1/8"),
    ("vector_calculus", {"kind": "div", "field": ["x", "y", "z"]}, lambda r: r["result"] == 3),
    ("line_integral", {"field": ["-y", "x"], "path": ["cos(t)", "sin(t)"], "t0": 0, "t1": "2*pi"},
     lambda r: r["result"]["value"] == "2*pi"),
    ("confidence_interval", {"kind": "proportion", "successes": 50, "n": 100},
     lambda r: [round(v, 4) for v in r["result"]["wilson"]] == [0.4038, 0.5962]),
    ("regression", {"x": [1, 2, 3, 4], "y": [3, 5, 7, 9]},
     lambda r: abs(r["result"]["coefficients"]["b1"] - 2) < 1e-12 and abs(r["result"]["coefficients"]["intercept"] - 1) < 1e-12),
    ("permutation", {"permutation": "(0 1 2)", "power": 3}, lambda r: r["result"]["order"] == 3 and r["result"]["power"] == "()"),
    ("polynomial", {"kind": "roots", "expression": "x^2 - 5*x + 6"}, lambda r: r["result"]["roots"] == {"2": 1, "3": 1}),
    ("units", {"quantity": "3 kWh", "to": "MJ"}, lambda r: abs(r["result"]["value"] - 10.8) < 1e-9),
    ("vibration", {"m": 1, "k": 4}, lambda r: r["result"]["natural_frequency_rad_s"] == 2),
    ("convolution", {"a": [1, 2], "b": [1, 3]}, lambda r: r["result"] == [1, 5, 6]),
    ("z_transform", {"expression": "1"}, lambda r: r["result"] == "z/(z - 1)"),
    ("guess_sequence", {"terms": [1, 4, 9, 16, 25, 36]}, lambda r: r["result"]["next_terms"][0] == 49),
    ("inclusion_exclusion", {"sizes": {"A": 10, "B": 8, "A&B": 3}}, lambda r: r["result"]["union_size"] == 15),
    ("spherical_distance", {"p": [0, 0], "q": [0, 90]}, lambda r: r["result"]["central_angle_deg"] == 90),
    ("quadric", {"equation": "x^2 + y^2 + z^2 = 1"}, lambda r: r["result"]["type"] == "ellipsoid"),
    ("analytic", {"kind": "distance", "objects": [[0, 0, 0], [1, 2, 2]]}, lambda r: r["result"]["distance"] == 3),
    ("computational", {"kind": "area", "points": [[0, 0], [4, 0], [4, 3], [0, 3]]},
     lambda r: (r["result"]["area"], r["result"]["perimeter"]) == (12, 14)),
    ("minimize", {"expression": "(x-1)^2 + (y+2)^2", "variables": ["x", "y"]},
     lambda r: abs(r["result"]["x"]["x"] - 1) < 1e-6 and abs(r["result"]["x"]["y"] + 2) < 1e-6),
    ("integer_program", {"c": [1, 1], "A_ub": [[-1, -1]], "b_ub": [-2.5], "bounds": [[0, 10], [0, 10]]},
     lambda r: r["result"]["optimum"] == 3),
    ("rewrite", {"expression": "sin(x)^2 + cos(x)^2", "how": "trigsimp"}, lambda r: r["result"] == 1),
    ("fem_1d", {}, lambda r: r["result"]["exact_solution"] == "-x**2/2 + x/2" and r["result"]["max_error"] < 1e-9),
    ("euler_lagrange", {"lagrangian": "yp^2"}, lambda r: r["result"]["extremals"] == ["C1 + C2*x"]),
    ("curve", {"components": ["cos(t)", "sin(t)"], "at": 0}, lambda r: r["result"]["curvature"] == 1),
    ("change_of_basis", {"basis": [[1, 1], [1, -1]], "vector": [2, 0]}, lambda r: r["result"]["coordinates"] == [1, 1]),
    ("filter_design", {"kind": "butter", "order": 2, "cutoff": 10, "rate": 100},
     lambda r: abs(r["result"]["gain_at_cutoff"] - 2 ** -0.5) < 1e-9 and r["result"]["stable"] is True),
    ("control", {"numerator": "1", "denominator": "s + 1"}, lambda r: r["result"]["dc_gain"] == 1 and r["result"]["stable"]),
    ("pde_solve", {"equation": "u_x + u_y = 0"}, lambda r: r["result"] == "F(x - y)"),
    ("rounding", {"expression": "(1 - cos(x))/x^2", "values": {"x": "1e-8"}},
     lambda r: r["result"]["fifty_digits"].startswith("0.49999999999999999") and r["result"]["digits_lost"] >= 15),
]


@needs_lab
def test_more_operations_compute_known_values(tmp_path):
    answers = run_many([[name, args] for name, args, _ in MORE_AREA_CALLS], tmp_path)
    failures = [(name, answer.get("result", answer.get("error")), answer.get("checks"))
                for (name, args, expected), answer in zip(MORE_AREA_CALLS, answers)
                if not answer["ok"] or answer["status"] != "verified" or not expected(answer)]
    assert failures == []


@needs_lab
def test_digits_can_be_asked_for_one_call():
    exact = helper({"operation": "integral", "digits": 15,
                    "args": {"expression": "exp(-x^2)", "variable": "x", "lower": "-oo", "upper": "oo", "digits": 30}})
    assert exact["ok"] and exact["status"] == "verified"
    assert exact["result"]["decimal"] == "1.77245385090551602729816748334"             # sqrt(pi) to 30 digits
    default = helper({"operation": "integral", "digits": 15,
                      "args": {"expression": "exp(-x^2)", "variable": "x", "lower": "-oo", "upper": "oo"}})
    assert default["result"]["decimal"] == "1.77245385090552"
    own = helper({"operation": "integer_relation", "args": {"values": ["atan(1)", "atan(1/5)", "atan(1/239)"],
                                                            "digits": 40}})
    assert own["ok"] and "40 digits" in own["method"]                         # an operation's own digits argument
    for wrong in (60, "many"):
        refused = helper({"operation": "integral", "args": {"expression": "x", "digits": wrong}})
        assert not refused["ok"] and "digits must be" in refused["error"]
    catalogue = helper({"operation": "catalogue", "args": {"area": "analysis"}})
    assert any("args.digits" in note for note in catalogue["notes"])
