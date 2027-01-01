"""
Readers of the quantities the architecture computations need beyond engine/domains/engineering/mechanics/units.py: angles where a bare
number means DEGREES (friction angles, slopes, roof pitches: nobody writes them in radians), unit weights of soils and
materials (kN/m³), and percentages. Every reading is recorded like the mechanics units, so the tool shows the user
how each input was understood.
"""

from __future__ import annotations

import math
from typing import Any

from engine.domains.engineering.architecture import ArchitectureError
from engine.domains.engineering.mechanics import units

UNIT_WEIGHT = {"kN/m3": 1e3, "N/m3": 1.0, "kgf/m3": units.G0, "t/m3": 1e3 * units.G0, "kN/mc": 1e3}


def deg(value: Any, name: str = "angle") -> float:
    """An angle in degrees: "30 deg", "33.3 gon", "0.5 rad", or a bare 30 (degrees)."""
    if value is None or value == "":
        raise ArchitectureError(f"{name} is required")
    number, unit = units.parse(value)
    if not unit:
        units._remember(name, value, number, "deg", assumed=False)
        return number
    return math.degrees(units.q(value, "angle", name))


def unit_weight(value: Any, name: str = "unit weight") -> float:
    """A unit weight in N/m³: "19 kN/m3", "1.9 t/m3"; a bare number is kN/m³ (the usual unit in geotechnics)."""
    number, unit = units.parse(value)
    if not unit:
        units._remember(name, value, number * 1e3, "N/m³ (bare number: kN/m³ assumed)", assumed=False)
        return number * 1e3
    key = unit.replace(" ", "").replace("³", "3").replace("^3", "3")
    factor = next((f for u, f in UNIT_WEIGHT.items() if u.lower() == key.lower()), None)
    if factor is None:
        raise ArchitectureError(f"{name}: expected a unit weight in kN/m3 (or N/m3, t/m3), got {unit!r}")
    units._remember(name, value, number * factor, "N/m³", assumed=False)
    return number * factor


def fraction(value: Any, name: str = "ratio") -> float:
    """A ratio: "30 %", 0.3; a bare number above 1 is read as per cent."""
    number, unit = units.parse(value)
    if unit.strip() == "%":
        return number / 100
    if unit:
        raise ArchitectureError(f"{name}: a ratio or a percentage, got {unit!r}")
    return number / 100 if number > 1 else number
