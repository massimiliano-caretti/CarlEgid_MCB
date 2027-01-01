"""
Tolerances and fits: ISO 286-1/-2 standard tolerance grades IT3-IT14 and the fundamental deviations of the common
shaft letters (d e f g h js k m n p) and hole letters (D E F G H JS), for nominal sizes up to 500 mm; the limits of a
fit such as 25 H7/g6 (maximum / minimum clearance or interference, fit type); tolerance stack-ups (worst case, RSS,
Monte Carlo); ISO 2768-1 general tolerances; ISO 1302 roughness grades.

The table values are those of the standard; the "check" recomputes each value with the ISO 286-1 formulas (tolerance
unit i = 0.45·∛D + 0.001·D on the geometric mean of the size range; e.g. g: es = -2.5·D^0.34) — the standard rounds
them, so the check accepts the rounding (within max(2 µm, 15 %)). Hole letters A-H take EI = -es of the same shaft
letter (the general rule of ISO 286-1); K, M, N, P... holes follow a special rule with Δ and are not in the table:
the tool says so instead of guessing.
"""

from __future__ import annotations

import math
import re
from typing import Any, Sequence

import numpy as np

from engine.domains.engineering.mechanics.units import q

STEPS = (3, 6, 10, 18, 30, 50, 80, 120, 180, 250, 315, 400, 500)
IT = {  # µm
    3: (2, 2.5, 2.5, 3, 4, 4, 5, 6, 8, 10, 12, 13, 15),
    4: (3, 4, 4, 5, 6, 7, 8, 10, 12, 14, 16, 18, 20),
    5: (4, 5, 6, 8, 9, 11, 13, 15, 18, 20, 23, 25, 27),
    6: (6, 8, 9, 11, 13, 16, 19, 22, 25, 29, 32, 36, 40),
    7: (10, 12, 15, 18, 21, 25, 30, 35, 40, 46, 52, 57, 63),
    8: (14, 18, 22, 27, 33, 39, 46, 54, 63, 72, 81, 89, 97),
    9: (25, 30, 36, 43, 52, 62, 74, 87, 100, 115, 130, 140, 155),
    10: (40, 48, 58, 70, 84, 100, 120, 140, 160, 185, 210, 230, 250),
    11: (60, 75, 90, 110, 130, 160, 190, 220, 250, 290, 320, 360, 400),
    12: (100, 120, 150, 180, 210, 250, 300, 350, 400, 460, 520, 570, 630),
    13: (140, 180, 220, 270, 330, 390, 460, 540, 630, 720, 810, 890, 970),
    14: (250, 300, 360, 430, 520, 620, 740, 870, 1000, 1150, 1300, 1400, 1550),
}
IT_MULTIPLIER = {5: 7, 6: 10, 7: 16, 8: 25, 9: 40, 10: 64, 11: 100, 12: 160, 13: 250, 14: 400}
# shaft upper deviation es (d..h) or lower deviation ei (k..p), µm
SHAFT = {
    "d": ("es", (-20, -30, -40, -50, -65, -80, -100, -120, -145, -170, -190, -210, -230)),
    "e": ("es", (-14, -20, -25, -32, -40, -50, -60, -72, -85, -100, -110, -125, -135)),
    "f": ("es", (-6, -10, -13, -16, -20, -25, -30, -36, -43, -50, -56, -62, -68)),
    "g": ("es", (-2, -4, -5, -6, -7, -9, -10, -12, -14, -15, -17, -18, -20)),
    "h": ("es", (0,) * 13),
    "k": ("ei", (0, 1, 1, 1, 2, 2, 2, 3, 3, 4, 4, 4, 5)),
    "m": ("ei", (2, 4, 6, 7, 8, 9, 11, 13, 15, 17, 20, 21, 23)),
    "n": ("ei", (4, 8, 10, 12, 15, 17, 20, 23, 27, 31, 34, 37, 40)),
    "p": ("ei", (6, 12, 15, 18, 22, 26, 32, 37, 43, 50, 56, 62, 68)),
}
FORMULA = {"d": lambda D: -16 * D ** 0.44, "e": lambda D: -11 * D ** 0.41, "f": lambda D: -5.5 * D ** 0.41,
           "g": lambda D: -2.5 * D ** 0.34, "h": lambda D: 0.0, "k": lambda D: 0.6 * D ** (1 / 3),
           "n": lambda D: 5 * D ** 0.34}
SOURCE = "ISO 286-1:2010 / ISO 286-2:2010 tables (nominal sizes up to 500 mm)"


class FitError(ValueError):
    pass


def _step(size_mm: float) -> int:
    if not 0 < size_mm <= 500:
        raise FitError("ISO 286 tables here cover nominal sizes above 0 up to 500 mm")
    for index, upper in enumerate(STEPS):
        if size_mm <= upper:
            return index
    raise FitError("size out of range")


def _geometric_mean(index: int) -> float:
    low = 1 if index == 0 else STEPS[index - 1]
    return math.sqrt(low * STEPS[index])


def tolerance_unit(size_mm: float) -> float:
    d = _geometric_mean(_step(size_mm))
    return 0.45 * d ** (1 / 3) + 0.001 * d


def it_grade(size_mm: float, grade: int) -> float:
    if grade not in IT:
        raise FitError(f"IT{grade}: grades IT3-IT14 available")
    return float(IT[grade][_step(size_mm)])


def _shaft(letter: str, grade: int, size_mm: float) -> tuple[float, float, dict]:
    index = _step(size_mm)
    tol = it_grade(size_mm, grade)
    if letter == "js":
        return tol / 2, -tol / 2, {}
    if letter not in SHAFT:
        raise FitError(f"shaft letter {letter!r}: available d, e, f, g, h, js, k, m, n, p")
    kind, values = SHAFT[letter]
    value = float(values[index])
    if letter == "k" and not 4 <= grade <= 7:
        value = 0.0                                   # k with grades below 4 or above 7: ei = 0
    check: dict = {}
    d = _geometric_mean(index)
    if index == 0 and letter in ("n", "p"):
        check = {"note": "the ISO 286-1 formulas of n and p are not applied up to 3 mm (table values only)"}
    elif letter in FORMULA:
        estimate = FORMULA[letter](d)
        if letter == "k" and value == 0:
            estimate = 0.0
        check = {"formula_um": estimate, "agrees": abs(estimate - value) <= max(2.0, 0.15 * abs(value))}
    elif letter == "m":
        estimate = it_grade(size_mm, 7) - it_grade(size_mm, 6)
        check = {"formula_um": estimate, "agrees": abs(estimate - value) <= 2}
    elif letter == "p":
        it7 = it_grade(size_mm, 7)
        check = {"formula_um": f"IT7 + 0..5 = {it7}..{it7 + 5}", "agrees": it7 <= value <= it7 + 5}
    if kind == "es":
        return value, value - tol, check
    return value + tol, value, check


def limits(designation: str, size_mm: float) -> dict:
    """Limits of one tolerance zone: 'H7' (hole, upper case) or 'g6' (shaft, lower case), deviations in µm."""
    match = re.fullmatch(r"\s*([A-Za-z]{1,2})\s*(\d{1,2})\s*", designation)
    if not match:
        raise FitError(f"cannot read the tolerance class {designation!r} (e.g. H7, g6, js5)")
    letters, grade = match.group(1), int(match.group(2))
    is_hole = letters[0].isupper()
    letter = letters.lower()
    if is_hole:
        if letter not in ("d", "e", "f", "g", "h", "js"):
            raise FitError(f"hole {letters}: available D, E, F, G, H, JS (K, M, N, P holes use the Δ rule of ISO "
                           "286-1: read them from the ISO 286-2 tables)")
        es, ei, check = _shaft(letter, grade, size_mm)
        upper, lower = -ei, -es                       # EI = -es: the hole zone mirrors the shaft zone
    else:
        upper, lower, check = _shaft(letter, grade, size_mm)
    tol = upper - lower
    out = {"class": f"{letters}{grade}", "kind": "hole" if is_hole else "shaft", "nominal_mm": size_mm,
           "upper_deviation_um": upper, "lower_deviation_um": lower, "tolerance_um": tol,
           "max_mm": round(size_mm + upper / 1000, 4), "min_mm": round(size_mm + lower / 1000, 4)}
    unit = tolerance_unit(size_mm)
    it_check = {"tolerance_unit_um": unit}
    if grade in IT_MULTIPLIER:
        estimate = IT_MULTIPLIER[grade] * unit
        it_check.update({"IT_formula_um": estimate, "agrees": abs(estimate - tol) <= max(2.0, 0.15 * tol)})
    out["check"] = {"method": "ISO 286-1 formulas (rounded in the standard's tables)", "IT": it_check,
                    "deviation": check or {"note": "no closed formula for this letter"}}
    return out


def fit(designation: str, size: Any) -> dict:
    """A fit 'H7/g6' at a nominal size: limits of hole and shaft, clearance / interference, the kind of fit."""
    size_mm = q(size, "length", "size") * 1e3 if isinstance(size, str) else float(size)
    parts = re.split(r"\s*/\s*", designation.strip())
    if len(parts) != 2:
        raise FitError("write the fit as hole/shaft, e.g. H7/g6")
    hole, shaft = limits(parts[0], size_mm), limits(parts[1], size_mm)
    if hole["kind"] != "hole" or shaft["kind"] != "shaft":
        raise FitError("the hole class is upper case (H7), the shaft class lower case (g6)")
    max_clear = hole["upper_deviation_um"] - shaft["lower_deviation_um"]
    min_clear = hole["lower_deviation_um"] - shaft["upper_deviation_um"]
    if min_clear >= 0:
        kind = "clearance fit"
    elif max_clear <= 0:
        kind = "interference fit"
    else:
        kind = "transition fit"
    return {"fit": f"{size_mm:g} {parts[0]}/{parts[1]}", "hole": hole, "shaft": shaft, "type": kind,
            "max_clearance_um": max_clear, "min_clearance_um": min_clear,
            "max_interference_um": -min_clear if min_clear < 0 else 0,
            "note": "negative clearance = interference; for a press fit compute the pressure with shrink_fit",
            "source": SOURCE}


def stack_up(dimensions: Sequence[dict], samples: int = 200_000, seed: int = 1) -> dict:
    """
    Linear stack-up: dimensions [{name, nominal, plus, minus (absolute values, same unit), direction +1|-1,
    sigma_level: 3}]. Worst case, RSS (statistical, centred normal distributions) and a Monte Carlo check.
    """
    if not dimensions:
        raise FitError("give the dimensions of the chain")
    nominal = worst_plus = worst_minus = 0.0
    variance = 0.0
    rng = np.random.default_rng(seed)
    simulated = np.zeros(int(samples))
    rows = []
    for item in dimensions:
        sign = 1.0 if float(item.get("direction", 1)) >= 0 else -1.0
        value = float(item["nominal"])
        plus, minus = abs(float(item.get("plus", item.get("tol", 0)))), abs(float(item.get("minus", item.get("tol", 0))))
        level = float(item.get("sigma_level", 3))
        mean = value + (plus - minus) / 2
        sigma = (plus + minus) / 2 / level
        nominal += sign * value
        if sign > 0:
            worst_plus += plus
            worst_minus += minus
        else:
            worst_plus += minus
            worst_minus += plus
        variance += sigma ** 2
        simulated += sign * rng.normal(mean, sigma, simulated.size) if sigma else sign * mean
        rows.append({"name": item.get("name", ""), "direction": sign, "nominal": value, "plus": plus, "minus": minus,
                     "sigma": sigma})
    centre = nominal + (worst_plus - worst_minus) / 2
    rss = 3 * math.sqrt(variance)
    for row in rows:
        row["rss_share_percent"] = 100 * row["sigma"] ** 2 / variance if variance else 0.0
    mc_mean, mc_sigma = float(simulated.mean()), float(simulated.std())
    return {"nominal": nominal, "worst_case": {"max": nominal + worst_plus, "min": nominal - worst_minus},
            "rss_3sigma": {"centre": centre, "max": centre + rss, "min": centre - rss, "half_range": rss},
            "contributors": rows,
            "check": {"method": "Monte Carlo of the same normal distributions", "mean": mc_mean,
                      "three_sigma": 3 * mc_sigma,
                      "agrees": abs(3 * mc_sigma - rss) <= 0.02 * max(rss, 1e-12) and abs(mc_mean - centre) <= 0.02 *
                      max(rss, 1e-12) + 1e-12},
            "note": "RSS assumes independent, centred, normal dimensions at ±3σ; worst case is the guaranteed bound"}


GENERAL_RANGES = (3, 6, 30, 120, 400, 1000, 2000, 4000)
GENERAL = {"f": (0.05, 0.05, 0.1, 0.15, 0.2, 0.3, 0.5, None), "m": (0.1, 0.1, 0.2, 0.3, 0.5, 0.8, 1.2, 2.0),
           "c": (0.2, 0.3, 0.5, 0.8, 1.2, 2.0, 3.0, 4.0), "v": (None, 0.5, 1.0, 1.5, 2.5, 4.0, 6.0, 8.0)}


def general_tolerance(size: Any, tolerance_class: str = "m") -> dict:
    """ISO 2768-1 permissible deviation of a linear dimension without an individual tolerance."""
    size_mm = q(size, "length", "size") * 1e3 if isinstance(size, str) else float(size)
    cls = tolerance_class.lower()
    if cls not in GENERAL:
        raise FitError("ISO 2768-1 classes: f, m, c, v")
    if not 0.5 <= size_mm <= 4000:
        raise FitError("ISO 2768-1 covers 0.5 mm to 4000 mm")
    index = next(i for i, upper in enumerate(GENERAL_RANGES) if size_mm <= upper)
    value = GENERAL[cls][index]
    if value is None:
        raise FitError(f"class {cls} has no value for {size_mm:g} mm")
    return {"size_mm": size_mm, "class": cls, "deviation_mm": f"±{value}", "limits_mm": [size_mm - value,
                                                                                       size_mm + value],
            "source": "ISO 2768-1:1989, linear dimensions"}


ROUGHNESS = {"N1": 0.025, "N2": 0.05, "N3": 0.1, "N4": 0.2, "N5": 0.4, "N6": 0.8, "N7": 1.6, "N8": 3.2, "N9": 6.3,
             "N10": 12.5, "N11": 25.0, "N12": 50.0}


def roughness(value: Any) -> dict:
    """ISO 1302 roughness grade N1-N12 <-> Ra (µm)."""
    text = str(value).strip().upper()
    if text in ROUGHNESS:
        return {"grade": text, "Ra_um": ROUGHNESS[text]}
    ra = float(text.replace("RA", "").replace("UM", "").replace("µM", "").strip())
    grade = min(ROUGHNESS, key=lambda key: abs(math.log(ROUGHNESS[key] / ra)))
    return {"Ra_um": ra, "nearest_grade": grade, "grade_Ra_um": ROUGHNESS[grade]}
