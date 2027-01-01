"""
Electrical quantities for the Electrical & Energy computations. The unit reader is the one of the Mechanics agent
(engine/domains/engineering/mechanics/units.py: a quantity of an expected KIND, a wrong unit refused, bare numbers taken as SI and the
assumption recorded); this module only ADDS the electrical kinds and a few units to existing kinds (MWh, kWp...),
never changing an existing entry, so the mechanics computations read exactly as before.

Phasors and impedances:
  phasor("230 V", "voltage")                          -> 230+0j
  phasor({"magnitude": "400 V", "angle": "-30 deg"})  -> polar form
  impedance("3+4j ohm") / impedance({"R": "3 ohm", "X": "4 ohm"}) / impedance({"R": ..., "L": "10 mH",
            "C": "100 uF"}, frequency)                -> complex ohms (series R, L, C)
"""

from __future__ import annotations

import cmath
import math
import re
from typing import Any

from engine.domains.engineering.electrical import ElectricalError
from engine.domains.engineering.mechanics import units as shared
from engine.domains.engineering.mechanics.units import UnitError, q, q_opt, recording  # noqa: F401  (re-exported for the modules)

MU = 1e-6

NEW_KINDS: dict[str, tuple[str, dict[str, Any]]] = {
    "voltage": ("V", {"V": 1, "mV": 1e-3, "kV": 1e3, "MV": 1e6, "µV": MU, "uV": MU, "Vac": 1, "Vdc": 1}),
    "current": ("A", {"A": 1, "mA": 1e-3, "kA": 1e3, "µA": MU, "uA": MU}),
    "resistance": ("Ω", {"ohm": 1, "Ω": 1, "mohm": 1e-3, "mΩ": 1e-3, "kohm": 1e3, "kΩ": 1e3, "Mohm": 1e6,
                         "MΩ": 1e6, "µΩ": MU, "uohm": MU}),
    "inductance": ("H", {"H": 1, "mH": 1e-3, "µH": MU, "uH": MU, "nH": 1e-9}),
    "capacitance": ("F", {"F": 1, "mF": 1e-3, "µF": MU, "uF": MU, "nF": 1e-9, "pF": 1e-12}),
    "apparent_power": ("VA", {"VA": 1, "kVA": 1e3, "MVA": 1e6, "GVA": 1e9}),
    "reactive_power": ("var", {"var": 1, "VAr": 1, "VAR": 1, "kvar": 1e3, "kVAr": 1e3, "kVAR": 1e3, "Mvar": 1e6,
                               "MVAr": 1e6, "MVAR": 1e6}),
    "resistance_per_length": ("Ω/m", {"ohm/m": 1, "Ω/m": 1, "ohm/km": 1e-3, "Ω/km": 1e-3, "mohm/m": 1e-3,
                                      "mΩ/m": 1e-3}),
    "inductance_per_length": ("H/m", {"H/m": 1, "mH/km": 1e-6, "µH/m": MU, "uH/m": MU, "H/km": 1e-3}),
    "capacitance_per_length": ("F/m", {"F/m": 1, "nF/km": 1e-12, "µF/km": 1e-9, "uF/km": 1e-9, "pF/m": 1e-12}),
    "resistivity": ("Ω·m", {"ohmm": 1, "Ωm": 1, "ohmmm2/m": MU, "Ωmm2/m": MU, "ohmcm": 1e-2, "Ωcm": 1e-2,
                            "µohmcm": 1e-8, "µΩcm": 1e-8}),
    "irradiance": ("W/m²", {"W/m2": 1, "kW/m2": 1e3}),
    "irradiation": ("J/m²", {"J/m2": 1, "kWh/m2": 3.6e6, "Wh/m2": 3600, "MJ/m2": 1e6}),
}

EXTRA_UNITS: dict[str, dict[str, float]] = {
    "energy": {"MWh": 3.6e9, "GWh": 3.6e12, "TWh": 3.6e15, "GJ": 1e9, "TJ": 1e12, "toe": 41.868e9,
               "tep": 41.868e9, "Smc_methane_PCI": 34.5e6},
    "power": {"GW": 1e9, "Wp": 1, "kWp": 1e3, "MWp": 1e6, "kWe": 1e3, "MWe": 1e6, "kWt": 1e3, "MWt": 1e6},
}

shared.LABELS.update({"voltage": "a voltage", "current": "a current", "resistance": "a resistance / impedance",
                      "power": "an active power"})
for _kind, _entry in NEW_KINDS.items():
    shared.KINDS.setdefault(_kind, _entry)
for _kind, _units in EXTRA_UNITS.items():
    for _unit, _factor in _units.items():
        shared.KINDS[_kind][1].setdefault(_unit, _factor)


def angle(value: Any, name: str = "angle") -> float:
    """An angle in radians; a bare number is read in DEGREES here (electrical angles are written in degrees)."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return math.radians(float(value))
    return q(value, "angle", name)


_COMPLEX = re.compile(r"^\s*([0-9.,eE+\-j\s]+?)\s*([^0-9.,+\-\sjeE].*)?$")


def _complex_text(text: str) -> tuple[complex, str] | None:
    """'3+4j ohm', '3 - j4 Ω', '-2.5+0.1j' -> (complex, unit); None when the text is not a complex number."""
    match = _COMPLEX.match(text)
    if not match or "j" not in match.group(1):
        return None
    number = match.group(1).replace(" ", "").replace(",", ".")
    number = re.sub(r"j(\d+(?:\.\d*)?(?:[eE][-+]?\d+)?)", r"\1j", number)          # j4 -> 4j
    number = re.sub(r"(^|[+-])j$", r"\g<1>1j", number)                               # +j -> +1j
    try:
        return complex(number), (match.group(2) or "").strip()
    except ValueError:
        return None


def _scaled(value: complex, unit: str, kind: str, name: str) -> complex:
    if not unit:
        return value
    factor = q(f"1 {unit}", kind, "")
    shared._remember(name, f"{value} {unit}", abs(value * factor), shared.KINDS[kind][0], False)
    return value * factor


def phasor(value: Any, kind: str = "voltage", name: str = "") -> complex:
    """A phasor: a magnitude (angle 0), a complex '230-10j V', or {magnitude, angle (deg)} / [magnitude, angle]."""
    if isinstance(value, complex):
        return value
    if isinstance(value, dict) and ("magnitude" in value or "mag" in value):
        magnitude = q(value.get("magnitude", value.get("mag")), kind, name)
        return cmath.rect(magnitude, angle(value.get("angle", 0), f"{name} angle"))
    if isinstance(value, dict) and ("real" in value or "imag" in value):
        return complex(q(value.get("real", 0), kind, name), q(value.get("imag", 0), kind, name))
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return cmath.rect(q(value[0], kind, name), angle(value[1], f"{name} angle"))
    if isinstance(value, str):
        parsed = _complex_text(value)
        if parsed is not None:
            return _scaled(parsed[0], parsed[1], kind, name)
    return complex(q(value, kind, name), 0.0)


def impedance(value: Any, frequency: float | None = None, name: str = "Z") -> complex:
    """
    Complex ohms of: '3+4j ohm'; a magnitude with {angle}; {R, X}; series {R, L, C} at a frequency (C alone is
    -j/(ωC), L alone jωL); {Z: <complex text>}.
    """
    if isinstance(value, dict):
        if "Z" in value:
            return impedance(value["Z"], frequency, name)
        if "magnitude" in value or "mag" in value:
            return phasor(value, "resistance", name)
        resistance = q(value.get("R", 0), "resistance", f"{name}.R")
        reactance = q(value.get("X", 0), "resistance", f"{name}.X")
        if value.get("L") is not None or value.get("C") is not None:
            if frequency is None:
                raise ElectricalError(f"{name}: L and C need the frequency")
            omega = 2 * math.pi * frequency
            if value.get("L") is not None:
                reactance += omega * q(value["L"], "inductance", f"{name}.L")
            if value.get("C") is not None:
                capacitance = q(value["C"], "capacitance", f"{name}.C")
                if capacitance <= 0:
                    raise ElectricalError(f"{name}: C must be positive")
                if omega == 0:
                    raise ElectricalError(f"{name}: a capacitor in series is an open circuit in DC")
                reactance -= 1 / (omega * capacitance)
        return complex(resistance, reactance)
    return phasor(value, "resistance", name)


def polar(value: complex, digits: int = 6) -> dict:
    """{magnitude, angle_deg, real, imag} of a complex value."""
    return {"magnitude": abs(value), "angle_deg": math.degrees(cmath.phase(value)) if value else 0.0,
            "real": value.real, "imag": value.imag}
