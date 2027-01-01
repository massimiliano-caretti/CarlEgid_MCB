"""
Reading the inputs of the astronautics computations: quantities with units through engine/domains/engineering/mechanics/units.py, with
the bare-number conventions of the field (a model writes "altitude 400" meaning kilometres, "inclination 51.6"
meaning degrees): a BARE number is read in the unit of BARE_UNITS for its kind, and the tool shows the assumption in
its "Inputs understood" list. A number with a unit is always converted (and a unit of another kind refused).
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from engine.domains.engineering.astronautics import AstronauticsError  # noqa: F401  (registers the extra unit kinds)
from engine.domains.engineering.mechanics import units

BARE_UNITS = {"length": "km", "velocity": "km/s", "angle": "deg", "time": "s", "mass": "kg", "force": "N",
              "power": "W", "acceleration": "m/s2", "gravitational_parameter": "km3/s2", "area": "m2",
              "radio_frequency": "Hz", "data_rate": "bit/s", "data_volume": "bit", "density": "kg/m3",
              "energy": "J", "heat_flux": "W/m2", "irradiance": "W/m2", "angular_velocity": "rad/s",
              "dimensionless": "", "specific_power": "W/kg", "energy_density": "J/kg", "stress": "Pa",
              "temperature": "K"}
# Kinds read with a different bare unit (small distances in m, relative velocities in m/s)
VARIANTS = {"length_m": ("length", "m"), "velocity_m": ("velocity", "m/s"), "length_mm": ("length", "mm")}


def qty(value: Any, kind: str, name: str = "") -> float:
    """SI value of a quantity; a bare number is read in BARE_UNITS[kind] (km, km/s, deg...) and said so."""
    real_kind, bare = VARIANTS.get(kind, (kind, BARE_UNITS.get(kind, "")))
    if isinstance(value, bool):
        raise units.UnitError(f"{name or 'value'}: not a quantity: {value!r}")
    if isinstance(value, (int, float, np.integer, np.floating)):
        si = units.q(f"{float(value)!r} {bare}".strip(), real_kind)
        record = units._record.get()
        if record is not None and name:
            entry = f"{name} = {si:.6g} {units.KINDS[real_kind][0]} (bare number: {bare or 'SI'} assumed)".rstrip()
            if entry not in record:
                record.append(entry)
        return si
    return units.q(value, real_kind, name)


def opt(value: Any, kind: str, name: str = "") -> float | None:
    return None if value is None or value == "" else qty(value, kind, name)


def deg(value: Any, name: str = "") -> float:
    """An angle in RADIANS from degrees (bare) or any angle unit."""
    return qty(value, "angle", name)


def vector(value: Any, kind: str, name: str = "") -> np.ndarray:
    """A 3-vector of quantities ([x, y, z] numbers or strings, or "x y z unit")."""
    if isinstance(value, str):
        parts = value.replace(",", " ").split()
        unit = parts[3] if len(parts) == 4 else ""
        value = [f"{p} {unit}".strip() for p in parts[:3]]
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise units.UnitError(f"{name or 'vector'}: give three components [x, y, z]")
    out = np.array([qty(v, kind) for v in value], dtype=float)
    record = units._record.get()
    if record is not None and name:
        unit = units.KINDS[VARIANTS.get(kind, (kind,))[0]][0]
        record.append(f"{name} = [{', '.join(f'{c:.6g}' for c in out)}] {unit}")
    return out


def degrees(radians: float) -> float:
    return math.degrees(radians)
