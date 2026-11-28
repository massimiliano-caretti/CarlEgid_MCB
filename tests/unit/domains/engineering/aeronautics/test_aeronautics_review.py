"""
Aeronautics defects found in the review of 2026-10-29: the OpenAir "MSL" limit read as metres, a bare propeller rpm
read as rad/s.
"""

from __future__ import annotations

import pytest

from engine.domains.engineering.aeronautics import navigation, propulsion

FT = 0.3048


@pytest.mark.parametrize("text, metres", [
    ("1500 MSL", 1500 * FT), ("1500MSL", 1500 * FT), ("1500 AMSL", 1500 * FT), ("1500 FT MSL", 1500 * FT),
    ("300 M MSL", 300.0), ("300M", 300.0),
])
def test_openair_msl_is_not_metres(text, metres):
    limit = navigation._limit_m(text)
    assert limit["value_m"] == pytest.approx(metres) and limit["reference"] == "AMSL"


def test_bare_rpm_is_rpm():
    assert propulsion.propeller_coefficients("0.25 m", 6000)["rev_per_s"] == pytest.approx(100.0)
    assert propulsion.propeller_coefficients("0.25 m", "6000")["rev_per_s"] == pytest.approx(100.0)
    assert propulsion.propeller_coefficients("0.25 m", "628.3185 rad/s")["rev_per_s"] == pytest.approx(100.0)
    bare = propulsion.propeller_bemt("10 in", 8000, speed="12 m/s", pitch="4.5 in", chord="20 mm")
    unit = propulsion.propeller_bemt("10 in", "8000 rpm", speed="12 m/s", pitch="4.5 in", chord="20 mm")
    assert bare["thrust_N"] == pytest.approx(unit["thrust_N"])
