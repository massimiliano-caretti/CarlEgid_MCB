"""
The one random-rational sampler (pylib/carlegid_sampling.py) shared by the `math` tool's helper (math_engine.py) and
the mathematical laboratory (carlegid_math.core): same seed, same points for the same symbols, assumptions honoured,
zero never drawn, and a parameter point where the check has a pole skipped (another one drawn) instead of counted.
Run in the agent's Python with SymPy (skipped when none is found).
"""

from __future__ import annotations

import json
import subprocess

from engine.tools.code import math as math_tools
from tests.unit.domains.science.mathematics.test_mathematics_lab import LAB_PY, PYLIB, needs_lab

HELPERS = PYLIB.parent

PROBE = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, sys.argv[2])
import sympy as sp
import math_engine as me
import carlegid_sampling as gs
from carlegid_math import core

a, b = sp.Symbol("a"), sp.Symbol("b")
n = sp.Symbol("n", integer=True)
q = sp.Symbol("q", nonpositive=True)
p = sp.Symbol("p", nonnegative=True)
out = {}
show = lambda points: [{str(k): str(v) for k, v in pt.items()} for pt in points]
out["lab"] = show(core.positive_parameter_values([a, b], count=3))
out["tool"] = show(list(me.parameter_points(sp, {b, a}))[:3])
signed = list(gs.sample_points(sp, [a, n, q, p], 50))
out["signed_has_negative_a"] = any(pt[a] < 0 for pt in signed)
out["signed_respects"] = all(pt[q] < 0 and pt[p] > 0 and pt[n].is_Integer and pt[n] != 0 for pt in signed)
out["never_zero"] = all(v != 0 for pt in signed for v in pt.values())
out["positive_mode"] = all(pt[a] > 0 and pt[n] > 0 and pt[q] < 0
                           for pt in gs.sample_points(sp, [a, n, q], 50, positive=True))
out["core_seed"] = core.SAMPLE_SEED == gs.SEED
first = core.positive_parameter_values([a], count=1)[0][a]
# a check with a pole at the first drawn value: skipped, the next points decide
def lab_check(values):
    if values[a] == first:
        raise ZeroDivisionError("pole")
    return True, "ok"
out["lab_pole"] = list(core.at_parameter_points(lab_check, [a]))
def tool_check(values):
    if values[a] == first:
        raise ZeroDivisionError("pole")
    return "exact", "ok"
out["tool_pole"] = list(me.check_at_points(sp, [a], tool_check, 15))
# a residual with a pole at the first drawn value of a: the remaining points still decide
one = sp.Mul(a - first, sp.Pow(a - first, -1, evaluate=False), evaluate=False)
out["residual_pole"] = list(me.residual_at_points(sp, sp.Add(sp.sqrt(a**2) - a, one, -1, evaluate=False), 15))
print("PROBE " + json.dumps(out))
"""


def probe(tmp_path) -> dict:
    script = tmp_path / "probe.py"
    script.write_text(PROBE, encoding="utf-8")
    run = subprocess.run([LAB_PY, "-I", str(script), str(PYLIB), str(HELPERS)], capture_output=True, text=True,
                         timeout=600)
    line = next((ln for ln in run.stdout.splitlines() if ln.startswith("PROBE ")), None)
    assert line, run.stderr[-2000:]
    return json.loads(line[len("PROBE "):])


def test_the_math_tool_sandbox_can_read_the_shared_sampler():
    assert math_tools.SAMPLER.is_file() and math_tools.SAMPLER.parent == PYLIB
    helper = math_tools.HELPER.read_text(encoding="utf-8")
    assert "from carlegid_sampling import sample_points" in helper
    assert "random.Random(7)" not in helper and "seed: int = 29" not in helper


@needs_lab
def test_one_sampler_for_both_math_helpers(tmp_path):
    out = probe(tmp_path)
    # same seed, same points: a set of symbols is ordered by name, so {b, a} gives what [a, b] gives
    assert out["lab"] == out["tool"] and len(out["lab"]) == 3
    assert out["core_seed"]
    assert out["signed_has_negative_a"] and out["signed_respects"] and out["never_zero"]
    assert out["positive_mode"]


@needs_lab
def test_poles_are_skipped_not_counted(tmp_path):
    out = probe(tmp_path)
    assert out["lab_pole"][0] is True and "at 3 random rational parameter values" in out["lab_pole"][1]
    assert out["tool_pole"][0] == "numeric" and "at 3 random rational parameter values" in out["tool_pole"][1]
    assert out["residual_pole"][0] == "numeric" and "zero at 3 random" in out["residual_pole"][1]
