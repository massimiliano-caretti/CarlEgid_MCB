"""
"Checks" that could never disagree (the same formula evaluated twice, a value read back from the equation that
produced it, a constant True) no longer claim an agreement: they are reported as not independently verified.
Where a real second method exists it replaces them (hyperbolic geodesics: the cross-ratio distance).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from engine.core.checks import UNVERIFIED, unverified_check
from engine.domains.engineering.mechanics.tools import _flags
from tests.integration.test_review_pylib import find_python, run_in

SCIPY_PY = find_python("sympy", "mpmath", "numpy", "scipy")
needs_scipy = pytest.mark.skipif(SCIPY_PY is None, reason="no Python with scipy")

PYLIB = Path(__file__).resolve().parents[5] / "engine" / "sandbox" / "helpers" / "pylib"


def unverified(result: dict, key: str = "check") -> bool:
    check = result[key]
    return check["status"] == UNVERIFIED and check["agrees"] is None and "not independently verified" in check["method"]


def test_helper_shape_and_no_disagreement_flag():
    check = unverified_check("closed form")
    assert check == {"status": "unverified", "agrees": None, "method": "not independently verified: closed form"}
    assert _flags({"value": 1, "check": check}) == []                 # not reported as a disagreement


def test_mechanics():
    from engine.domains.engineering.mechanics import elements, practice, strength, structures, thermo

    assert unverified(strength.fatigue("100 MPa", "80 MPa", "700 MPa", "500 MPa", Se="250 MPa"))
    assert unverified(strength.stress_concentration("plate_hole_tension", d="10 mm", W="50 mm"))
    assert unverified(strength.shrink_fit("50 mm", "0.04 mm", d_outer="100 mm"))
    assert unverified(structures.buckling("2 m", "210 GPa", I="1e6 mm4", A="1000 mm2"))
    assert unverified(thermo.wall([{"thickness": "0.1 m", "k": "0.035 W/mK"}], "20 °C", "0 °C"))
    shaft = elements.shaft_diameter(2, M="100 N*m", T="50 N*m", yield_strength="300 MPa", Se="200 MPa",
                                    uts="500 MPa")
    assert unverified(shaft, "static_check") and unverified(shaft, "fatigue_check")
    assert unverified(elements.bolt(12))
    assert unverified(practice.oil_viscosity(100, 11, "60 °C"))


def test_robotics():
    from engine.domains.engineering.robotics import arms, control, legged, marine, mobile, perception

    assert unverified(legged.zmp("0.8 m", position="0.1 m", acceleration="1 m/s2"))
    assert unverified(legged.gait("0.9 m", "1 m/s"))
    assert unverified(arms.gripper_force("1 kg", 0.5))
    assert unverified(control.pid_tune("ziegler_nichols", Ku=2, Tu=1))
    assert unverified(marine.buoyancy("10 kg", "0.011 m3"))
    assert unverified(marine.trim("10 kg", ["0.01 m", "0 m"], ["0 m", "0.05 m"]))
    assert unverified(marine.thruster("1 m/s", "0.1 m2"))
    assert unverified(marine.acoustic_link("1000 m", 1000, 32))
    assert unverified(mobile.battery("50 W", capacity_Wh=100))
    assert unverified(perception.stereo_depth("12 cm", 700, disparity_px=20))
    assert unverified(perception.camera_fov(1920, 1080, focal_px=1000))


def test_aeronautics_architecture_astronautics():
    from engine.domains.engineering.aeronautics import performance, propulsion
    from engine.domains.engineering.architecture import geotech, survey, timber
    from engine.domains.engineering.astronautics import interplanetary, rockets

    assert unverified(performance.glide("1000 kg", "15 m2", 0.025, 0.04))
    assert unverified(propulsion.electric_motor(920, "0.08 ohm", "1 A", "14.8 V", current="15 A"))
    assert unverified(rockets.rocket_equation(isp=300, m0="100 t", mf="25 t"))
    assert unverified(interplanetary.flyby("jupiter", "6 km/s", "200000 km"))
    assert unverified(rockets.nozzle(chamber_pressure="7 MPa", chamber_temperature="3000 K", gamma=1.4, molar_mass=29,
                                     area_ratio=1.6875))
    assert unverified(timber.timber_beam("4 m", "10 cm", "20 cm", "C24", G1="0.5 kN/m", G2="1 kN/m", Q="2 kN/m"))
    assert unverified(survey.levelling("100 m", [{"backsight": 1.5, "foresight": 1.2, "distance": 50}]))
    assert unverified(geotech.pile_capacity("0.5 m", "10 m", [{"thickness": "12 m", "soil": "clay", "cu": "60 kPa",
                                                                "gamma": 19}]))


def test_pylib_math():
    sys.path.insert(0, str(PYLIB))
    try:
        from carlegid_math import games, noneuclid
    finally:
        sys.path.remove(str(PYLIB))
    nash = games.nash({"A": [[1, -1], [-1, 1]]}, None)
    assert nash.status() == "unverified" and nash.value["equilibria"]
    for model, p, q in (("halfplane", [0.3, 0.5], [2, 1.7]), ("halfplane", [1, 0.5], [1, 3]),
                        ("disk", [0.1, 0.1], [0.5, 0.5])):
        geodesic = noneuclid.hyperbolic_geodesic({"model": model, "p": p, "q": q}, None)
        assert geodesic.status() == "verified"
        assert all("cross-ratio" in c["method"] or "ideal endpoints" in c["method"] for c in geodesic.checks)
        assert not any(c["detail"] in ("x = const", "by construction", "line through 0") for c in geodesic.checks)


@needs_scipy
def test_proportion_test_below_30_trials_is_unverified():
    code = """
from carlegid_math import stats
small = stats.hypothesis_test({"kind": "proportion", "successes": 7, "n": 12}, None)
large = stats.hypothesis_test({"kind": "proportion", "successes": 70, "n": 120}, None)
print(json.dumps([small.status(), large.status()]))
"""
    assert run_in(SCIPY_PY, code) == ["unverified", "verified"]


@pytest.mark.parametrize("module", ["engine.domains.engineering.mechanics.strength", "engine.domains.engineering.robotics.marine",
                                    "engine.domains.engineering.astronautics.rockets"])
def test_converted_modules_have_no_literal_true_checks(module):
    import importlib
    import inspect

    source = inspect.getsource(importlib.import_module(module))
    assert '"agrees": True}' not in source
