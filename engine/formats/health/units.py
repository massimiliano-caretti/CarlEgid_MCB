"""
Units of laboratory results: a small UCUM subset parsed and converted by code (no model ever converts a value).

  parse_unit("mg/dL")      -> Unit(kind="mass", factor=0.01 g/L ...)  the unit as a kind and a factor to its base
  convert(5.5, "mmol/L", "mg/dL", analyte="glucose")                  -> Conversion(value=99.09, rule=...)

Kinds and their base unit:
  mass       g/L        (g, mg, ug / mcg / µg, ng, pg over L, dL, mL, uL; "mg%" = mg/dL)
  substance  mol/L      (mol, mmol, umol, nmol, pmol over a volume)
  equivalent eq/L       (mEq/L: sodium, potassium, calcium... converted to mmol/L by the ion's charge)
  activity   U/L        (U, IU, mU, mIU, uIU over a volume; UCUM writes [IU])
  count      1/L        (10^9/L, 10*3/uL, x10^6/uL, /mm3, cells/uL)
  fraction   1          (%, ratio)
  hba1c      the two HbA1c scales: % (NGSP / DCCT) and mmol/mol (IFCC), through the master equation
             IFCC = (NGSP - 2.15) * 10.929
Mass <-> substance needs the analyte's molar mass (engine/formats/health/labs.py ANALYTES, from the analyte or given), equivalent
<-> substance its charge; a conversion that needs one and does not have it is refused, never guessed. Every result
says the rule it applied, so the answer can show it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MASS, SUBSTANCE, EQUIVALENT, ACTIVITY, COUNT, FRACTION, HBA1C_NGSP, HBA1C_IFCC = (
    "mass", "substance", "equivalent", "activity", "count", "fraction", "hba1c_ngsp", "hba1c_ifcc")
PREFIXES = {"": 1.0, "k": 1e3, "d": 1e-1, "c": 1e-2, "m": 1e-3, "u": 1e-6, "mc": 1e-6, "n": 1e-9, "p": 1e-12,
            "f": 1e-15}
VOLUMES = {"l": 1.0, "dl": 1e-1, "cl": 1e-2, "ml": 1e-3, "ul": 1e-6, "mm3": 1e-6, "cmm": 1e-6, "fl": 1e-15}
BASES = {"g": MASS, "mol": SUBSTANCE, "eq": EQUIVALENT, "u": ACTIVITY, "iu": ACTIVITY}
IFCC_SLOPE, IFCC_OFFSET = 10.929, 2.15          # IFCC mmol/mol = (NGSP % - 2.15) * 10.929 (NGSP master equation)


class UnitError(ValueError):
    """A unit not understood, or a conversion that needs data it does not have."""


@dataclass(frozen=True)
class Unit:
    text: str                                    # as written
    kind: str
    factor: float                                # value in this unit * factor = value in the kind's base unit


@dataclass(frozen=True)
class Conversion:
    value: float
    unit: str
    rule: str                                    # the rule applied, in words


def normalise(text: str) -> str:
    """The spelling used for matching: lower case, no spaces, µ / μ / mc -> u, UCUM brackets and stars removed."""
    value = str(text or "").strip().lower()
    value = value.replace("µ", "u").replace("μ", "u").replace(" ", "").replace("[", "").replace("]", "")
    value = value.replace("×", "x").replace("**", "^").replace("e+", "^").replace("·", "")
    value = re.sub(r"10\*(\d+)", r"10^\1", value)
    value = re.sub(r"10e(\d+)", r"10^\1", value)
    value = value.replace("mcg", "ug").replace("mcl", "ul").replace("mmc", "mm3").replace("mm³", "mm3")
    return value.replace("ui/", "iu/")                        # Italian "UI/L" (unità internazionali) = IU/L


def _volume(text: str) -> float | None:
    if text in VOLUMES:
        return VOLUMES[text]
    return None


def parse_unit(text: str) -> Unit:
    """The kind and factor of a lab unit (UnitError when it is not one of the kinds above)."""
    raw = str(text or "").strip()
    value = normalise(raw)
    if not value:
        raise UnitError("no unit")
    if value in ("%", "percent", "perc"):
        return Unit(raw, FRACTION, 0.01)
    if value in ("ratio", "1", "fraction"):
        return Unit(raw, FRACTION, 1.0)
    if value in ("mmol/mol", "mmol/molhb"):
        return Unit(raw, HBA1C_IFCC, 1.0)
    if value == "mg%":
        return Unit(raw, MASS, 1e-3 / 1e-1)
    # counts: 10^9/L, x10^3/uL, 10^3/mm3, /uL, cells/uL, n/uL
    count = re.fullmatch(r"(?:x?10\^(\d{1,2})|cells|cell|n|#)?/(\w+)", value)
    if count and _volume(count.group(2)) is not None:
        exponent = int(count.group(1)) if count.group(1) else 0
        return Unit(raw, COUNT, 10.0 ** exponent / _volume(count.group(2)))
    match = re.fullmatch(r"(k|d|c|m|u|n|p|f|mc)?(g|mol|eq|iu|u)/(\w+)", value)
    if not match:
        raise UnitError(f"unit {raw!r} not understood (mass, substance, mEq, U / IU or count per volume, %, "
                        "mmol/mol)")
    prefix, base, volume = match.group(1) or "", match.group(2), match.group(3)
    litres = _volume(volume)
    if litres is None:
        raise UnitError(f"unit {raw!r}: the volume {volume!r} is not one of L, dL, mL, uL, mm3")
    return Unit(raw, BASES[base], PREFIXES[prefix] / litres)


def _display(text: str) -> str:
    return str(text or "").strip()


def convert(value: float, source: str, target: str, analyte: str = "", molar_mass: float | None = None,
            charge: int | None = None) -> Conversion:
    """
    `value` from the unit `source` to `target`. The molar mass (g/mol) and the charge of the ion come from the
    analyte (labs.ANALYTES) when not given. UnitError when the units differ in kind and the bridge is missing.
    """
    from engine.formats.health.labs import analyte_info

    number = float(value)
    a, b = parse_unit(source), parse_unit(target)
    info = analyte_info(analyte) if analyte else None
    if molar_mass is None and info is not None:
        molar_mass = info.molar_mass
    if charge is None and info is not None:
        charge = info.charge
    if a.kind == b.kind:
        result = number * a.factor / b.factor
        return Conversion(result, _display(target), f"same quantity: x {a.factor / b.factor:.6g}")
    kinds = {a.kind, b.kind}
    if kinds == {HBA1C_NGSP, HBA1C_IFCC} or (kinds == {FRACTION, HBA1C_IFCC}):
        if a.kind == HBA1C_IFCC:
            result = number / IFCC_SLOPE + IFCC_OFFSET
            if b.kind == FRACTION:
                result = result * 0.01 / b.factor
            return Conversion(result, _display(target), "HbA1c: NGSP % = IFCC mmol/mol / 10.929 + 2.15")
        percent = number * a.factor / 0.01
        return Conversion((percent - IFCC_OFFSET) * IFCC_SLOPE, _display(target),
                          "HbA1c: IFCC mmol/mol = (NGSP % - 2.15) x 10.929")
    if kinds == {MASS, SUBSTANCE}:
        if not molar_mass:
            raise UnitError(f"{source} -> {target} needs the molar mass of the analyte: give it (g/mol) or name a "
                            "known analyte")
        grams_per_litre = number * a.factor if a.kind == MASS else number * a.factor * molar_mass
        base = grams_per_litre / molar_mass if b.kind == SUBSTANCE else grams_per_litre
        rule = f"molar mass {molar_mass:g} g/mol" + (f" ({info.name})" if info else "")
        return Conversion(base / b.factor, _display(target), rule)
    if kinds == {EQUIVALENT, SUBSTANCE}:
        if not charge:
            raise UnitError(f"{source} -> {target} needs the charge of the ion (Na+ 1, K+ 1, Ca2+ 2, Mg2+ 2...)")
        moles = number * a.factor / charge if a.kind == EQUIVALENT else number * a.factor
        base = moles * charge if b.kind == EQUIVALENT else moles
        return Conversion(base / b.factor, _display(target), f"ion charge {charge}: 1 mmol = {charge} mEq")
    if kinds == {MASS, EQUIVALENT} and molar_mass and charge:
        grams_per_litre = number * a.factor if a.kind == MASS else number * a.factor / charge * molar_mass
        base = grams_per_litre / molar_mass * charge if b.kind == EQUIVALENT else grams_per_litre
        return Conversion(base / b.factor, _display(target), f"molar mass {molar_mass:g} g/mol, charge {charge}")
    raise UnitError(f"{source} ({a.kind}) cannot be converted to {target} ({b.kind})")


def rounded(value: float, digits: int = 3) -> float:
    """A value with `digits` significant digits (for display; the conversion itself is exact)."""
    if value == 0:
        return 0.0
    from math import floor, log10

    return round(value, max(0, digits - 1 - floor(log10(abs(value)))))
