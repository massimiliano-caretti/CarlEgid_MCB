"""
Review round 10, slice engine/sandbox/helpers/pylib: regression tests of the defects fixed in the computation libraries
the domain agents rely on (carlegid_math, carlegid_astro, carlegid_data, carlegid_arrays, carlegid_spss). The libraries
run in the agent's Python (NumPy / SciPy / SymPy / astropy), so each test runs a short script there.
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

PYLIB = Path(__file__).resolve().parents[2] / "engine" / "sandbox" / "helpers" / "pylib"


def find_python(*modules: str) -> str | None:
    """A Python with these modules: the agent environment (where the libraries really run) or this one."""
    candidates = [os.environ.get("CARLEGID_AGENT_PYTHON"),
                  str(Path.home() / "miniforge3" / "envs" / "chatbot_agent" / "bin" / "python"), sys.executable]
    for candidate in candidates:
        if candidate and Path(candidate).exists() and subprocess.run(
                [candidate, "-c", "import " + ", ".join(modules)], capture_output=True, timeout=120).returncode == 0:
            return candidate
    return None


MATH_PY = find_python("sympy", "mpmath", "numpy", "scipy")
needs_math = pytest.mark.skipif(MATH_PY is None, reason="no Python with sympy, mpmath, numpy and scipy")


def run_in(python: str, code: str) -> object:
    """Runs code (with pylib importable) in python; the code prints one JSON value on its last line."""
    script = "import sys, json\nsys.path.insert(0, sys.argv[1])\n" + textwrap.dedent(code)
    done = subprocess.run([python, "-I", "-c", script, str(PYLIB)], capture_output=True, text=True, timeout=600)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def math_runs(calls: list[tuple[str, dict]]) -> list[dict]:
    """carlegid_math.run of each (operation, args) in one interpreter; an exception becomes {"error": message}."""
    code = f"""
        import carlegid_math as gm
        answers = []
        for name, args in {calls!r}:
            try:
                answers.append(gm.run(name, args))
            except Exception as exc:
                answers.append({{"error": type(exc).__name__ + ": " + str(exc)}})
        print(json.dumps(answers, default=str))
    """
    return run_in(MATH_PY, code)


# --------------------------------------------------------------------------- #
# carlegid_math.core
# --------------------------------------------------------------------------- #

@needs_math
def test_integer_accepts_integral_values_and_rejects_the_rest():
    answer = run_in(MATH_PY, """
        from carlegid_math.core import MathLabError, integer
        good = [integer(v) for v in ("3.0", "2*3", 7, " 4 ", "2^10", "-3")]
        bad = []
        for value in (None, "abc", 2.5, "x", "oo", "I"):
            try:
                integer(value)
                bad.append("accepted")
            except MathLabError:
                bad.append("refused")
        print(json.dumps([good, bad]))
    """)
    assert answer == [[3, 6, 7, 4, 1024, -3], ["refused"] * 6]


# --------------------------------------------------------------------------- #
# carlegid_math.analysis / algebra
# --------------------------------------------------------------------------- #

@needs_math
def test_math_analysis_and_algebra_fixes():
    derivative_free, derivative_constant, oscillating, series_from_0, roots_triple, roots_double, field_inverse, \
        field_zero_power, family, unknown_group = math_runs([
            ("derivative", {"expression": "y^2", "variable": "x"}),
            ("derivative", {"expression": "5"}),
            ("function_study", {"expression": "sin(x)"}),
            ("series_convergence", {"term": "1/2^n", "start": 0}),
            ("polynomial", {"kind": "roots", "expression": "(x-1)^3*(x+2)"}),
            ("polynomial", {"kind": "roots", "expression": "(x-1)^2*(x^2+1)"}),
            ("finite_field", {"p": 7, "a": 3, "kind": "power", "exponent": -1}),
            ("finite_field", {"p": 7, "a": 3, "kind": "power", "exponent": 0}),
            ("solve", {"equation": "sin(x) = 0"}),
            ("group", {"named": "quaternion"}),
        ])
    # d/dx of a function without x is 0 and the numeric check agrees (it compared 0 with the function's value)
    assert derivative_free["result"] == 0 and derivative_free["status"] == "verified"
    assert derivative_constant["result"] == 0 and derivative_constant["status"] == "verified"
    # sin(x) oscillates at infinity: no horizontal asymptote y = AccumBounds(-1, 1)
    assert oscillating["result"]["asymptotes"] == []
    # start = 0 was read as 1 (falsy default): sum of 1/2^n from 0 is 2, not 1
    assert series_from_0["result"]["sum"] == 2
    # multiple roots: numpy finds them only to eps^(1/m); a correct triple root was a DISAGREEMENT
    assert roots_triple["status"] == "verified" and roots_double["status"] == "verified"
    # 3^-1 in GF(7) is 5 (the square-and-multiply loop returned 1 for negative exponents); a^0 = 1 (0 was read as 1)
    assert field_inverse["result"]["value"] == 5 and field_inverse["status"] == "verified"
    assert field_zero_power["result"]["value"] == 1
    # sin(x) = 0: the members of the infinite families are substituted back (the branch was unreachable)
    assert "members" in family["checks"][0]["detail"] and family["status"] == "verified"
    assert "named: one of" in unknown_group["error"]


@needs_math
def test_math_linalg_geometry_ode_fixes():
    jordan, indefinite, complex_svd, skew, triangle, quadric, sphere_sides, sphere_angles, heat_now = math_runs([
        ("eigen", {"matrix": [[2, 1, 0], [0, 2, 1], [0, 0, 2]]}),
        ("factorize", {"matrix": [[1, 2], [2, 1]], "kind": "cholesky"}),
        ("factorize", {"matrix": [["1", "I"], ["0", "2"]], "kind": "svd"}),
        ("analytic", {"kind": "intersection", "objects": [{"point": [0, 0, 0], "direction": [1, 0, 0]},
                                                          {"point": [0, 1, 1], "direction": [0, 1, 0]}]}),
        ("triangle", {"a": 3, "b": 4, "c": 5}),
        ("quadric", {"equation": "x^2 + y^2 = 1"}),
        ("spherical_triangle", {"sides": [10, 10, 30]}),
        ("spherical_triangle", {"angles": [90, 90, 90]}),
        ("heat_equation", {"time": 0, "terms": 5}),
    ])
    assert jordan["status"] == "verified"
    # SymPy returned a complex L for an indefinite matrix (then NumPy disagreed): refused with the reason
    assert "not positive definite" in indefinite["error"]
    # singular values of a complex matrix come from A^H A, not A^T A
    assert complex_svd["status"] == "verified"
    # the skew-line check computes the distance instead of asserting True
    assert "distance 1" in skew["checks"][0]["detail"] and skew["status"] == "verified"
    assert triangle["result"]["C_deg"] == pytest.approx(90.0)
    # no second method for a rank-2 quadric: unverified, not a self-confirming True
    assert quadric["status"] == "unverified" and quadric["result"]["type"] == "elliptic cylinder"
    assert "no spherical triangle" in sphere_sides["error"]
    assert sphere_angles["result"]["area"] == pytest.approx(math.pi / 2)
    # t = 0 crashed inside solve_ivp (and 0 was read as the default 0.1)
    assert heat_now["result"]["u_at_time"] == 0.0 and heat_now["status"] == "verified"


@needs_math
def test_math_numtheory_stats_graphs_logic_fixes():
    inverse_power, no_root, negative_multiple, positive_multiple, chain, colouring, implication, bars, bad_form = \
        math_runs([
            ("modular", {"kind": "power", "a": 3, "m": 7, "exponent": -1}),
            ("modular", {"kind": "primitive_root", "m": 8}),
            ("elliptic_curve", {"a": 2, "b": 3, "p": 97, "P": [3, 6], "k": -3}),
            ("elliptic_curve", {"a": 2, "b": 3, "p": 97, "P": [3, 6], "k": 3}),
            ("markov_chain", {"matrix": [[1, 0, 0, 0], [0.5, 0, 0.5, 0], [0, 0.5, 0, 0.5], [0, 0, 0, 1]]}),
            ("coloring", {"edges": [[0, 1], [1, 2], [2, 3], [3, 4], [4, 0], [5, 0], [5, 1], [5, 2], [5, 3], [5, 4],
                                    [6, 7], [7, 8], [8, 9], [9, 10], [10, 11], [11, 6]]}),
            ("propositional", {"kind": "tautology", "formula": "a -> b | c"}),
            ("truth_table", {"formula": "(p | q) & (r | s)"}),
            ("normal_form", {"formula": "p", "form": "anf"}),
        ])
    # 3^-1 mod 7 = 5 and the check raises the inverse (it compared with 1)
    assert inverse_power["result"]["power"] == 5 and inverse_power["status"] == "verified"
    assert "no primitive root" in no_root["error"]
    # k < 0 looped forever (-1 >> 1 == -1); -3P is the reflection of 3P
    x3, y3 = positive_multiple["result"]["kP"]
    assert negative_multiple["result"]["kP"] == [x3, (-y3) % 97] and negative_multiple["status"] == "verified"
    assert chain["status"] == "verified"
    assert colouring["result"]["chromatic_number"] == 4
    assert implication["result"]["answer"] is False
    # "|" is "or" in logic, not an absolute-value bar: (p | q) & (r | s) could not be read
    assert "error" not in bars and len(bars["result"]["rows"]) == 16
    assert "form: one of" in bad_form["error"]


@needs_math
def test_math_applied_transforms_games_numerics_fixes():
    beam_point, beam_symbolic_q, beam_cantilever_tip, critical, nyquist, tree, empty_range, bad_method, romberg = \
        math_runs([
            ("beam", {"L": 2, "EI": 1, "point_load": {"P": 3, "a": 1}}),
            ("beam", {"L": "L", "EI": "EI", "q": "q"}),
            ("beam", {"L": "L", "EI": "EI", "supports": "cantilever", "point_load": {"P": "P"}}),
            ("vibration", {"m": 2.5, "c": 8.544003745317531, "k": 7.3}),
            ("dft", {"samples": [1, -1, 1, -1]}),
            ("decision_tree", {"tree": {"type": "decision", "children": [
                {"node": {"value": 3}},
                {"node": {"type": "chance", "children": [{"p": 0.5, "node": {"value": 10}},
                                                         {"p": 0.5, "node": {"value": 0}}]}}]}}),
            ("test_conjecture", {"predicate": "n > 0", "start": 10, "stop": 5}),
            ("ode_methods", {"expression": "-y", "method": "rk5"}),
            ("quadrature", {"expression": "x", "a": 0, "b": 1, "rule": "romberg", "n": 40}),
        ])
    # the point load was documented but silently ignored: P L^3 / 48 EI at mid-span
    assert beam_point["result"]["max_abs_deflection"] == "1/2" and beam_point["status"] == "verified"
    # a symbolic uniform q now gets the textbook check (q.is_number skipped it)
    assert any("textbook" in c["method"] for c in beam_symbolic_q["checks"])
    assert beam_cantilever_tip["result"]["max_abs_deflection"] == "L**3*P/(3*EI)"
    # c = 2 sqrt(k m) in floating point is critical damping, not a false DISAGREEMENT
    assert critical["result"]["regime"] == "critically damped" and critical["status"] == "verified"
    # a +-1 alternating record is a pure Nyquist tone of amplitude 1 (it was reported as 2)
    assert nyquist["result"]["dominant"][0] == {"frequency": 0.5, "amplitude": 1.0}
    # unlabelled decision options crashed (StopIteration)
    assert tree["result"]["expected_value"] == 5.0 and tree["result"]["optimal_choices"][0]["choose"] == "1"
    assert "empty range" in empty_range["error"]
    assert "method: euler" in bad_method["error"]
    assert "Romberg" in romberg["error"]


@needs_math
def test_math_files_keep_every_digit_and_hyperbolic_windows(tmp_path):
    answer = run_in(MATH_PY, f"""
        import carlegid_math as gm
        from carlegid_math.formats import read_mps, write_lp, write_mps
        model = {{"c": [1.2345678, -2.000001], "A_ub": [[0.1234567891, 3]], "b_ub": [7.0000001],
                  "bounds": [[0.5000001, None], [None, 2.25]]}}
        back = read_mps(write_mps(model))
        lp = write_lp(model)
        context = gm.Context(outputs={str(tmp_path)!r})
        wide = gm.run("plot_hyperbolic", {{"model": "halfplane", "points": [[-5, 0.1], [5, 0.1]]}}, context)
        outside = None
        try:
            gm.run("plot_hyperbolic", {{"model": "disk", "points": [[0, 0], [1.5, 0]]}}, context)
        except gm.MathLabError as exc:
            outside = str(exc)
        print(json.dumps([back["c"], back["A_ub"], back["b_ub"], back["bounds"], "0.1234567891" in lp,
                          wide["status"], outside]))
    """)
    c, a_ub, b_ub, bounds, lp_exact, wide_status, outside = answer
    # ":g" wrote 6 significant digits: the saved model was not the model given
    assert c == [1.2345678, -2.000001] and a_ub == [[0.1234567891, 3.0]] and b_ub == [7.0000001]
    assert bounds == [[0.5000001, None], [None, 2.25]] and lp_exact
    assert wide_status == "verified"
    assert "inside the unit circle" in outside


@needs_math
def test_logic_connectives_bind_like_logic_books():
    answer = run_in(MATH_PY, """
        from carlegid_math.logic import formula
        print(json.dumps([str(formula(t)) for t in ("a -> b | c", "a -> b -> c", "a <-> b & c", "p | q | r",
                                                     "Xor(a, b -> c)")]))
    """)
    # Python's >> binds more tightly than |: "a -> b | c" was (a -> b) | c
    assert answer == ["Implies(a, b | c)", "Implies(a, Implies(b, c))", "Equivalent(a, b & c)", "p | q | r",
                      "a ^ (Implies(b, c))"]


# --------------------------------------------------------------------------- #
# carlegid_astro
# --------------------------------------------------------------------------- #

ASTRO_PY = find_python("astropy", "numpy")
needs_astro = pytest.mark.skipif(ASTRO_PY is None, reason="no Python with astropy")


@needs_astro
def test_astro_calendar_and_exports():
    answer = run_in(ASTRO_PY, """
        import carlegid_astro as ga
        ga.setup()
        try:
            ga.convert_calendar("2023-02-30")
            invalid = "accepted"
        except ga.AstroError as exc:
            invalid = str(exc)
        leap = ga.convert_calendar("1700-02-29", "julian")["gregorian"]
        events = [{"title": "Full moon", "start": "2026-10-26T04:12:00Z"}]
        same_uid = ga.ics(events).splitlines()[6] == ga.ics(events).splitlines()[6]
        polaris = ga.latitude_from_polaris(45.0, "2026-01-01T00:00", 10.0, True)["polaris_offset_from_pole_deg"]
        print(json.dumps([invalid, leap, same_uid, polaris]))
    """)
    invalid, leap, same_uid, polaris = answer
    # 2023-02-30 became 2023-03-02 silently; 29 February 1700 exists in the Julian calendar only
    assert "fewer than 30 days" in invalid and leap == "1700-03-11"
    assert same_uid
    # of date (about 0.63 deg in 2026), not the J2000 0.736
    assert 0.6 < polaris < 0.66


def test_astro_uids_are_stable_across_processes():
    """hash() of a str changes per process: the UID of the same event differed at every export."""
    code = ("import sys, json; sys.path.insert(0, sys.argv[1]); import carlegid_astro as ga; "
            "print(json.dumps([l for l in ga.ics([{'title': 'Eclipse', 'start': '2027-08-02T10:07:00Z'}])"
            ".splitlines() if l.startswith('UID:')]))")
    if ASTRO_PY is None:
        pytest.skip("no Python with astropy")
    first, second = (subprocess.run([ASTRO_PY, "-I", "-c", code, str(PYLIB)], capture_output=True, text=True,
                                    timeout=300, env={**os.environ, "PYTHONHASHSEED": seed}).stdout
                     for seed in ("1", "2"))
    assert first == second and "UID:" in first


# --------------------------------------------------------------------------- #
# carlegid_data
# --------------------------------------------------------------------------- #

DATA_PY = find_python("pandas", "numpy")
needs_pandas = pytest.mark.skipif(DATA_PY is None, reason="no Python with pandas")


def test_r_missing_definitions_of_foreign_read_spss():
    sys.path.insert(0, str(PYLIB))
    try:
        import carlegid_data
    finally:
        sys.path.remove(str(PYLIB))
    # LOWEST THRU 0 / 90 THRU HIGHEST were read as the single values 0 / 90
    assert carlegid_data.r_missing("low", [0.0]) == ((-math.inf, 0.0), [])
    assert carlegid_data.r_missing("high", [90.0]) == ((90.0, math.inf), [])
    assert carlegid_data.r_missing("high+1", [90.0, -1.0]) == ((90.0, math.inf), [-1.0])
    assert carlegid_data.r_missing("range+1", [7.0, 9.0, 99.0]) == ((7.0, 9.0), [99.0])
    assert carlegid_data.r_missing("two", [8.0, 9.0]) == (None, [8.0, 9.0])


@needs_pandas
def test_data_save_never_replaces_a_file(tmp_path):
    answer = run_in(DATA_PY, f"""
        import os, carlegid_data
        folder = {str(tmp_path)!r}
        path = os.path.join(folder, "result.csv")
        with open(path, "w") as handle:
            handle.write("precious")
        try:
            carlegid_data.save({{"a": [1, 2]}}, path)
            refused = False
        except FileExistsError:
            refused = True
        kept = open(path).read()
        carlegid_data.save({{"a": [1, 2]}}, path, overwrite=True)
        replaced = open(path).read().split()
        fresh = os.path.join(folder, "fresh.csv")
        carlegid_data.save({{"b": [3]}}, fresh)
        mode = oct(os.stat(fresh).st_mode & 0o777)
        try:
            carlegid_data.save({{"group": {{"x": [1]}}}}, os.path.join(folder, "broken.nc"))
        except TypeError:
            pass
        leftovers = sorted(name for name in os.listdir(folder) if name not in ("result.csv", "fresh.csv"))
        print(json.dumps([refused, kept, replaced, mode, leftovers]))
    """)
    refused, kept, replaced, mode, leftovers = answer
    assert refused and kept == "precious"
    assert replaced == ["a", "1", "2"]
    assert mode != "0o600"                      # the usual permissions, not the temporary file's private ones
    assert leftovers == []                      # a failed write leaves no partial file nor temporary file
