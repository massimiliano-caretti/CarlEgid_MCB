"""
Units of the mechanics computations: every input is read as a QUANTITY of an expected kind and converted to SI, so a
wrong unit is refused instead of silently giving a wrong number (the engine has no pint; pint stays the agent's
library for run_python scripts).

  q("12 kN", "force")        -> 12000.0          (newton)
  q("300 MPa", "stress")     -> 3.0e8            (pascal)
  q("1500 rpm", "angular_velocity") -> 157.08    (rad/s)
  q("25 kg", "force")        -> UnitError "expected a force (N, kN, ...), got 'kg' (a mass)"

Values are numbers or strings "<number> <unit>" (decimal comma accepted: "12,5 mm"). A BARE number is taken in the
SI unit of the kind (m, N, Pa, N·m, kg, s, rad/s...) and that assumption is recorded; temperatures must always carry
their unit ("20 °C"), because a bare 20 is ambiguous. Every reading of the current computation is recorded (see
recording()), so the tool shows the user which value was understood in which unit.

Each kind has its own table instead of a dimensional algebra: "Hz" is a frequency (1/s) but, given as an angular
velocity, a revolution per second (2π rad/s); "N·m" is both an energy and a torque. A table entry is a factor to SI,
or (factor, offset) for temperatures.
"""

from __future__ import annotations

import contextlib
import contextvars
import math
import re
from typing import Any, Iterator

PI = math.pi
G0 = 9.80665                        # standard gravity, m/s²
INCH, FOOT, POUND = 0.0254, 0.3048, 0.45359237
LBF = POUND * G0


class UnitError(ValueError):
    pass


# kind -> (SI unit shown to the user, {unit: factor to SI | (factor, offset)})
KINDS: dict[str, tuple[str, dict[str, Any]]] = {
    "length": ("m", {"m": 1, "mm": 1e-3, "cm": 1e-2, "dm": 0.1, "km": 1e3, "µm": 1e-6, "um": 1e-6, "in": INCH,
                     "inch": INCH, '"': INCH, "ft": FOOT, "yd": 0.9144, "mi": 1609.344,
                     "NM": 1852.0, "nmi": 1852.0}),
    "area": ("m²", {"m2": 1, "mm2": 1e-6, "cm2": 1e-4, "dm2": 1e-2, "in2": INCH ** 2, "ft2": FOOT ** 2}),
    "volume": ("m³", {"m3": 1, "dm3": 1e-3, "l": 1e-3, "L": 1e-3, "cm3": 1e-6, "ml": 1e-6, "mL": 1e-6,
                      "mm3": 1e-9, "in3": INCH ** 3, "ft3": FOOT ** 3}),
    "section_modulus": ("m³", {"m3": 1, "cm3": 1e-6, "mm3": 1e-9, "in3": INCH ** 3}),
    "second_moment": ("m⁴", {"m4": 1, "cm4": 1e-8, "mm4": 1e-12, "in4": INCH ** 4}),
    "mass": ("kg", {"kg": 1, "g": 1e-3, "mg": 1e-6, "t": 1e3, "lb": POUND}),
    "density": ("kg/m³", {"kg/m3": 1, "g/cm3": 1e3, "kg/dm3": 1e3, "kg/l": 1e3, "g/ml": 1e3,
                          "lb/ft3": POUND / FOOT ** 3, "lb/in3": POUND / INCH ** 3}),
    "time": ("s", {"s": 1, "ms": 1e-3, "min": 60, "h": 3600, "d": 86400, "day": 86400, "days": 86400,
                   "year": 31_557_600, "years": 31_557_600}),
    "force": ("N", {"N": 1, "kN": 1e3, "MN": 1e6, "daN": 10, "kgf": G0, "kp": G0, "tf": 1e3 * G0, "lbf": LBF,
                    "kip": 1e3 * LBF}),
    "stress": ("Pa", {"Pa": 1, "kPa": 1e3, "MPa": 1e6, "GPa": 1e9, "N/mm2": 1e6, "N/m2": 1, "kN/m2": 1e3,
                      "kN/mm2": 1e9, "bar": 1e5, "mbar": 100, "atm": 101_325, "psi": LBF / INCH ** 2,
                      "ksi": 1e3 * LBF / INCH ** 2, "kgf/cm2": G0 * 1e4, "kgf/mm2": G0 * 1e6, "mH2O": 9806.65,
                      "mmH2O": 9.80665, "mmHg": 133.322387, "hPa": 100, "inHg": 3386.389,
                      "kgf/m2": G0, "psf": LBF / FOOT ** 2, "lbf/ft2": LBF / FOOT ** 2}),
    "energy": ("J", {"J": 1, "kJ": 1e3, "MJ": 1e6, "Wh": 3600, "kWh": 3.6e6, "cal": 4.184, "kcal": 4184,
                     "Nm": 1, "kNm": 1e3, "Nmm": 1e-3, "BTU": 1055.06}),
    "power": ("W", {"W": 1, "kW": 1e3, "MW": 1e6, "mW": 1e-3, "CV": 735.49875, "PS": 735.49875,
                    "hp": 745.699872, "BTU/h": 0.293071}),
    "torque": ("N·m", {"Nm": 1, "kNm": 1e3, "Nmm": 1e-3, "kNmm": 1, "daNm": 10, "kgfm": G0, "kgm": G0,
                       "lbfft": LBF * FOOT, "lbft": LBF * FOOT, "lbfin": LBF * INCH}),
    "linear_load": ("N/m", {"N/m": 1, "kN/m": 1e3, "N/mm": 1e3, "kN/mm": 1e6, "lbf/in": LBF / INCH,
                            "lbf/ft": LBF / FOOT, "kgf/m": G0}),
    "linear_density": ("kg/m", {"kg/m": 1, "g/m": 1e-3, "kg/km": 1e-3}),
    "stiffness": ("N/m", {"N/m": 1, "N/mm": 1e3, "kN/m": 1e3, "kN/mm": 1e6, "lbf/in": LBF / INCH}),
    "rotational_stiffness": ("N·m/rad", {"Nm/rad": 1, "kNm/rad": 1e3, "Nmm/rad": 1e-3}),
    "velocity": ("m/s", {"m/s": 1, "mm/s": 1e-3, "m/min": 1 / 60, "mm/min": 1e-3 / 60, "km/h": 1 / 3.6,
                         "mph": 0.44704, "ft/s": FOOT, "ft/min": FOOT / 60, "fpm": FOOT / 60, "kn": 1852 / 3600,
                         "kt": 1852 / 3600, "kts": 1852 / 3600, "knots": 1852 / 3600}),
    "acceleration": ("m/s²", {"m/s2": 1, "mm/s2": 1e-3, "g": G0, "ft/s2": FOOT}),
    "angular_velocity": ("rad/s", {"rad/s": 1, "rpm": 2 * PI / 60, "giri/min": 2 * PI / 60, "rev/min": 2 * PI / 60,
                                   "r/min": 2 * PI / 60, "rps": 2 * PI, "rev/s": 2 * PI, "Hz": 2 * PI,
                                   "deg/s": PI / 180, "°/s": PI / 180}),
    "angular_acceleration": ("rad/s²", {"rad/s2": 1, "deg/s2": PI / 180}),
    "frequency": ("Hz", {"Hz": 1, "kHz": 1e3, "1/s": 1, "rpm": 1 / 60, "cpm": 1 / 60, "rad/s": 1 / (2 * PI)}),
    "angle": ("rad", {"rad": 1, "deg": PI / 180, "°": PI / 180, "gon": PI / 200, "mrad": 1e-3}),
    "temperature": ("K", {"K": 1, "°C": (1, 273.15), "C": (1, 273.15), "degC": (1, 273.15),
                          "°F": (5 / 9, 255.3722222222222), "F": (5 / 9, 255.3722222222222)}),
    "temperature_difference": ("K", {"K": 1, "°C": 1, "C": 1, "degC": 1, "°F": 5 / 9, "F": 5 / 9}),
    "dynamic_viscosity": ("Pa·s", {"Pas": 1, "mPas": 1e-3, "cP": 1e-3, "P": 0.1, "Ns/m2": 1}),
    "kinematic_viscosity": ("m²/s", {"m2/s": 1, "mm2/s": 1e-6, "cSt": 1e-6, "St": 1e-4, "cm2/s": 1e-4}),
    "flow": ("m³/s", {"m3/s": 1, "m3/h": 1 / 3600, "m3/min": 1 / 60, "l/s": 1e-3, "L/s": 1e-3, "l/min": 1e-3 / 60,
                      "L/min": 1e-3 / 60, "l/h": 1e-3 / 3600, "L/h": 1e-3 / 3600, "gpm": 3.785411784e-3 / 60,
                      "cfm": FOOT ** 3 / 60}),
    "mass_flow": ("kg/s", {"kg/s": 1, "kg/h": 1 / 3600, "kg/min": 1 / 60, "g/s": 1e-3, "t/h": 1 / 3.6}),
    "specific_heat": ("J/(kg·K)", {"J/kgK": 1, "kJ/kgK": 1e3, "J/kg°C": 1, "kJ/kg°C": 1e3}),
    "thermal_conductivity": ("W/(m·K)", {"W/mK": 1, "W/m°C": 1}),
    "heat_transfer_coefficient": ("W/(m²·K)", {"W/m2K": 1, "W/m2°C": 1, "kW/m2K": 1e3}),
    "thermal_conductance": ("W/K", {"W/K": 1, "kW/K": 1e3, "W/°C": 1}),
    "thermal_resistance": ("m²·K/W", {"m2K/W": 1}),
    "mass_moment_of_inertia": ("kg·m²", {"kgm2": 1, "kgcm2": 1e-4, "kgmm2": 1e-6, "gcm2": 1e-7}),
    "damping": ("N·s/m", {"Ns/m": 1, "Ns/mm": 1e3, "kNs/m": 1e3}),
    "specific_energy": ("J/kg", {"J/kg": 1, "kJ/kg": 1e3, "MJ/kg": 1e6, "Wh/kg": 3600}),
    # aircraft and drones: battery charge; fuel consumption per unit of thrust (weight of fuel per newton per second
    # = 1/s) and per unit of shaft energy (mass of fuel per joule)
    "charge": ("C", {"C": 1, "Ah": 3600, "mAh": 3.6}),
    "voltage": ("V", {"V": 1, "mV": 1e-3, "kV": 1e3}),
    "current": ("A", {"A": 1, "mA": 1e-3, "kA": 1e3}),
    "resistance": ("Ω", {"ohm": 1, "Ω": 1, "mohm": 1e-3, "mΩ": 1e-3, "kohm": 1e3, "kΩ": 1e3}),
    "tsfc": ("1/s", {"1/s": 1, "1/h": 1 / 3600, "lb/lbfh": 1 / 3600, "kg/kgfh": 1 / 3600, "kg/Nh": G0 / 3600,
                     "kg/Ns": G0, "mg/Ns": G0 * 1e-6, "g/kNs": G0 * 1e-6}),
    "bsfc": ("kg/J", {"kg/J": 1, "g/kWh": 1e-3 / 3.6e6, "kg/kWh": 1 / 3.6e6, "lb/hph": POUND / (3600 * 745.699872)}),
    "wear_coefficient": ("m³/(N·m)", {"m3/Nm": 1, "mm3/Nm": 1e-9}),
    "dimensionless": ("", {"": 1, "%": 0.01, "-": 1}),
}

# Words of each kind in error messages
LABELS = {"length": "a length", "stress": "a stress / pressure", "force": "a force", "torque": "a torque / moment",
          "angular_velocity": "an angular velocity", "temperature": "a temperature"}

_SEPARATORS = re.compile(r"[\s·*.⋅×()\[\]]+")
_SUPERSCRIPTS = str.maketrans({"²": "2", "³": "3", "⁴": "4", "^": ""})
_NUMBER = re.compile(r"^\s*([-+]?(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:[eE][-+]?\d+)?)\s*(.*?)\s*$")
_ALIASES = {"N/mm²": "N/mm2", "deg C": "°C", "° C": "°C", "ºC": "°C", "gradi": "deg", "gr": "deg",
            "giri/1'": "rpm", "RPM": "rpm", "1/min": "rpm", "min-1": "rpm", "min^-1": "rpm", "s-1": "1/s",
            "s^-1": "1/s", "lt": "l", "litri": "l", "litres": "l", "liters": "l", "secondi": "s", "sec": "s",
            "ore": "h", "hours": "h", "hr": "h", "anni": "years", "giorni": "days"}

_record: contextvars.ContextVar[list | None] = contextvars.ContextVar("mechanics_units_record", default=None)


def _key(unit: str) -> str:
    text = _ALIASES.get(unit.strip(), unit.strip())
    text = text.translate(_SUPERSCRIPTS)
    return _ALIASES.get(text, _SEPARATORS.sub("", text))


def _table(kind: str) -> tuple[str, dict[str, Any]]:
    try:
        return KINDS[kind]
    except KeyError:
        raise UnitError(f"unknown quantity kind {kind!r}") from None


def _lookup(table: dict[str, Any], unit: str) -> Any:
    key = _key(unit)
    if key in table:
        return table[key]
    folded = {_key(name): factor for name, factor in table.items()}
    return folded.get(key)


def kinds_of(unit: str) -> list[str]:
    """The kinds a unit belongs to (for the error message)."""
    return [kind for kind, (_, table) in KINDS.items() if _lookup(table, unit) is not None]


def parse(value: Any) -> tuple[float, str]:
    """(number, unit string) of a value: 12 -> (12.0, ""); "12,5 kN" -> (12.5, "kN")."""
    if isinstance(value, bool):
        raise UnitError(f"not a quantity: {value!r}")
    if isinstance(value, (int, float)):
        number, unit = float(value), ""
    elif isinstance(value, dict) and "value" in value:
        number, unit = float(value["value"]), str(value.get("unit") or "")
    else:
        match = _NUMBER.match(str(value or ""))
        if not match:
            raise UnitError(f"not a quantity: {value!r} (write it as '<number> <unit>', e.g. '25 mm')")
        raw = match.group(1)
        if "," in raw and "." not in raw:
            raw = raw.replace(",", ".")
        elif "," in raw:
            raise UnitError(f"ambiguous number {match.group(1)!r}: use one decimal separator")
        number, unit = float(raw), match.group(2)
    if not math.isfinite(number):
        raise UnitError(f"not a finite number: {value!r}")
    return number, unit


def q(value: Any, kind: str, name: str = "") -> float:
    """The SI value of a quantity of the expected kind; a unit of another kind is refused."""
    si_unit, table = _table(kind)
    number, unit = parse(value)
    if not unit:
        if kind == "temperature":
            raise UnitError(f"{name or 'temperature'}: give the unit ('20 °C' or '293.15 K'), a bare {number:g} "
                            "is ambiguous")
        _remember(name, value, number, si_unit, assumed=True)
        return number
    factor = _lookup(table, unit)
    if factor is None:
        others = kinds_of(unit)
        found = f" ({', '.join(others)})" if others else " (unknown unit)"
        accepted = ", ".join(list(table)[:10])
        raise UnitError(f"{name or 'value'}: expected {LABELS.get(kind, kind.replace('_', ' '))} in {accepted}..., "
                        f"got {unit!r}{found}")
    si = number * factor[0] + factor[1] if isinstance(factor, tuple) else number * factor
    _remember(name, value, si, si_unit, assumed=False)
    return si


def q_opt(value: Any, kind: str, name: str = "") -> float | None:
    return None if value is None or value == "" else q(value, kind, name)


def convert(value: Any, to: str, kind: str | None = None) -> dict:
    """A quantity in another unit of the same kind: convert("1500 rpm", "rad/s")."""
    number, unit = parse(value)
    candidates = [kind] if kind else [k for k in kinds_of(unit) if _lookup(KINDS[k][1], to) is not None]
    if not candidates:
        raise UnitError(f"cannot convert {unit or 'a bare number'!r} to {to!r}: not the same kind of quantity "
                        f"({', '.join(kinds_of(unit)) or 'unknown'} vs {', '.join(kinds_of(to)) or 'unknown'})")
    chosen = candidates[0]
    si = q(value, chosen)
    factor = _lookup(KINDS[chosen][1], to)
    if factor is None:
        raise UnitError(f"{to!r} is not a unit of {chosen}")
    result = (si - factor[1]) / factor[0] if isinstance(factor, tuple) else si / factor
    out = {"value": result, "unit": to, "from": f"{number:g} {unit}".strip(), "kind": chosen,
           "si": si, "si_unit": KINDS[chosen][0]}
    if len(candidates) > 1:
        out["note"] = f"the unit fits several kinds ({', '.join(candidates)}): read as {chosen}"
    return out


def _remember(name: str, raw: Any, si: float, si_unit: str, assumed: bool) -> None:
    record = _record.get()
    if record is None or not name:
        return
    entry = f"{name} = {si:.6g} {si_unit}".rstrip()
    if assumed:
        entry += " (bare number: SI unit assumed)"
    elif not isinstance(raw, (int, float)):
        entry += f" (from {raw!r})" if isinstance(raw, str) else ""
    if entry not in record:
        record.append(entry)


@contextlib.contextmanager
def recording() -> Iterator[list[str]]:
    """Collects every named input read by q() in this block: the tool shows them as "inputs (SI)"."""
    entries: list[str] = []
    token = _record.set(entries)
    try:
        yield entries
    finally:
        _record.reset(token)


def mpa(pascal: float) -> float:
    return pascal / 1e6


def mm(metre: float) -> float:
    return metre * 1e3
