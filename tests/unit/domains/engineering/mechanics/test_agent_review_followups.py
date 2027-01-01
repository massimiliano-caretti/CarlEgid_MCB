"""
Agent review I181 (mechanics, medium findings): gear_pair takes the power with the speed (the playbook's own
example, 7.5 kW at 1450 rpm, gives Ft ~ 2,470 N); a wrong argument name ("end" for buckling) lists the accepted ones.
"""

from __future__ import annotations

import pytest

from engine.domains.engineering.mechanics import elements
from engine.domains.engineering.mechanics.main_tools import _call
from engine.domains.engineering.mechanics.structures import buckling


def test_gear_pair_from_power_and_speed():
    result = elements.gear_pair("2 mm", 20, 50, power="7.5 kW", speed="1450 rpm")
    assert result["tangential_force_N"] == pytest.approx(2470, rel=2e-3)
    assert result["power_kW"] == pytest.approx(7.5)


def test_gear_pair_power_needs_speed():
    with pytest.raises(elements.ElementError, match="speed"):
        elements.gear_pair("2 mm", 20, 50, power="7.5 kW")


def test_a_wrong_argument_name_lists_the_accepted_ones():
    with pytest.raises(ValueError, match="accepted: .*ends"):
        _call(buckling, {"length": "3 m", "end": "fixed-free"})
