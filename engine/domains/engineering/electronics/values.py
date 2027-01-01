"""
Component values: parsing and formatting with SI prefixes ("4k7", "100n", "2.2uF", "0R22", "1M5"), the IEC 60063
E series (E6, E12, E24, E48, E96) with the nearest / next standard value, resistor colour bands (decoded and
encoded, 4 / 5 / 6 bands, English and Italian colour names), ceramic / film capacitor codes ("104K", "2A473J") and
SMD resistor codes (3 / 4 digits, "R" decimal point, EIA-96 "01C").
"""

from __future__ import annotations

import math
import re

from engine.domains.engineering.electronics import ElectronicsError

PREFIXES = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3, "": 1.0, "k": 1e3, "K": 1e3,
            "M": 1e6, "G": 1e9, "R": 1.0, "r": 1.0, "f": 1e-15}
UNITS = ("ohms", "ohm", "Ω", "Ohm", "F", "H", "V", "A", "W", "Hz", "hz", "s", "Wh", "Ah", "mAh")
_VALUE = re.compile(r"^\s*([+-]?\d*[.,]?\d*)\s*([pnuµμmkKMGRrf]?)(\d*)\s*$")

E6 = (10, 15, 22, 33, 47, 68)
E12 = (10, 12, 15, 18, 22, 27, 33, 39, 47, 56, 68, 82)
E24 = (10, 11, 12, 13, 15, 16, 18, 20, 22, 24, 27, 30, 33, 36, 39, 43, 47, 51, 56, 62, 68, 75, 82, 91)
E96 = (100, 102, 105, 107, 110, 113, 115, 118, 121, 124, 127, 130, 133, 137, 140, 143, 147, 150, 154, 158, 162, 165,
       169, 174, 178, 182, 187, 191, 196, 200, 205, 210, 215, 221, 226, 232, 237, 243, 249, 255, 261, 267, 274, 280,
       287, 294, 301, 309, 316, 324, 332, 340, 348, 357, 365, 374, 383, 392, 402, 412, 422, 432, 442, 453, 464, 475,
       487, 499, 511, 523, 536, 549, 562, 576, 590, 604, 619, 634, 649, 665, 681, 698, 715, 732, 750, 768, 787, 806,
       825, 845, 866, 887, 909, 931, 953, 976)
E48 = E96[::2]
SERIES = {"E6": E6, "E12": E12, "E24": E24, "E48": E48, "E96": E96}
TOLERANCE_OF_SERIES = {"E6": 20.0, "E12": 10.0, "E24": 5.0, "E48": 2.0, "E96": 1.0}


# --------------------------------------------------------------------------- #
# Parsing and formatting
# --------------------------------------------------------------------------- #

def parse_value(text, unit_hint: str = "") -> float:
    """
    A value written the way electronics people write it: 4700, "4.7k", "4k7", "100n", "2.2uF", "0R22", "1M5",
    "10 kΩ", "3,3V". Numbers pass through. ElectronicsError when it is not a value.
    """
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return float(text)
    raw = str(text or "").strip()
    if not raw:
        raise ElectronicsError("empty value")
    cleaned = raw
    for unit in sorted(UNITS, key=len, reverse=True):
        if cleaned.endswith(unit) and len(cleaned) > len(unit):
            cleaned = cleaned[: -len(unit)].strip()
            break
    if unit_hint and cleaned.endswith(unit_hint):
        cleaned = cleaned[: -len(unit_hint)].strip()
    match = _VALUE.match(cleaned)
    if not match or not (match.group(1) or match.group(3)):
        raise ElectronicsError(f"{raw!r} is not a component value (examples: 4k7, 100n, 2.2uF, 0R22)")
    number, prefix, tail = match.group(1).replace(",", "."), match.group(2), match.group(3)
    if tail and ("." in number):
        raise ElectronicsError(f"{raw!r} is not a component value")
    if tail:                                   # "4k7" -> 4.7k, "0R22" -> 0.22
        number = f"{number or '0'}.{tail}"
    if number in ("", "+", "-", "."):
        raise ElectronicsError(f"{raw!r} is not a component value")
    return float(number) * PREFIXES[prefix]


def format_value(value: float, unit: str = "", digits: int = 3) -> str:
    """4700 -> "4.7 kΩ" (unit given), 1e-7 -> "100 nF"."""
    if value == 0 or not math.isfinite(value):
        return f"{value:g} {unit}".strip()
    magnitude = abs(value)
    for prefix, factor in (("G", 1e9), ("M", 1e6), ("k", 1e3), ("", 1.0), ("m", 1e-3), ("µ", 1e-6), ("n", 1e-9),
                           ("p", 1e-12)):
        if magnitude >= factor * 0.9999999:
            scaled = value / factor
            return f"{float(f'{scaled:.{digits}g}'):g} {prefix}{unit}".strip()
    return f"{value:.{digits}g} {unit}".strip()


# --------------------------------------------------------------------------- #
# E series
# --------------------------------------------------------------------------- #

def series_values(name: str) -> tuple[int, ...]:
    key = str(name or "E24").upper()
    if key not in SERIES:
        raise ElectronicsError(f"unknown series {name!r}: E6, E12, E24, E48 or E96")
    return SERIES[key]


def _candidates(value: float, series: tuple[int, ...]) -> list[float]:
    decade = math.floor(math.log10(value))
    scale = 10 if len(str(series[0])) == 2 else 100
    out = []
    for exponent in (decade - 1, decade, decade + 1):
        out += [mantissa / scale * 10 ** exponent for mantissa in series]
    return sorted(out)


def nearest(value: float, series: str = "E24", mode: str = "nearest") -> dict:
    """
    The standard value of a series closest to `value` (mode nearest), the next one above (up: e.g. a LED resistor,
    the current then stays below the target) or below (down). The error is in percent of the wanted value.
    """
    if value <= 0:
        raise ElectronicsError("the value must be positive")
    values = _candidates(value, series_values(series))
    if mode == "up":
        chosen = next(v for v in values if v >= value * (1 - 1e-9))
    elif mode == "down":
        chosen = [v for v in values if v <= value * (1 + 1e-9)][-1]
    else:
        chosen = min(values, key=lambda v: abs(math.log(v / value)))
    chosen = float(f"{chosen:.4g}")
    below = [v for v in values if v < chosen * (1 - 1e-9)]
    above = [v for v in values if v > chosen * (1 + 1e-9)]
    return {"wanted": value, "series": series.upper(), "value": chosen,
            "error_pct": round((chosen - value) / value * 100, 3),
            "neighbours": [float(f"{below[-1]:.4g}") if below else None, float(f"{above[0]:.4g}") if above else None],
            "tolerance_pct": TOLERANCE_OF_SERIES[series.upper()]}


# --------------------------------------------------------------------------- #
# Resistor colour bands
# --------------------------------------------------------------------------- #

COLOURS = ("black", "brown", "red", "orange", "yellow", "green", "blue", "violet", "grey", "white")
MULTIPLIER_EXTRA = {"gold": -1, "silver": -2, "pink": -3}
TOLERANCE_BAND = {"brown": 1.0, "red": 2.0, "green": 0.5, "blue": 0.25, "violet": 0.1, "grey": 0.05, "gold": 5.0,
                  "silver": 10.0, "none": 20.0, "orange": 0.05, "yellow": 0.02}
TEMPCO_BAND = {"black": 250, "brown": 100, "red": 50, "orange": 15, "yellow": 25, "green": 20, "blue": 10,
               "violet": 5, "grey": 1}
SYNONYMS = {"gray": "grey", "purple": "violet", "nero": "black", "marrone": "brown", "rosso": "red",
            "arancio": "orange", "arancione": "orange", "giallo": "yellow", "verde": "green", "blu": "blue",
            "azzurro": "blue", "viola": "violet", "grigio": "grey", "bianco": "white", "oro": "gold",
            "argento": "silver", "rosa": "pink", "nessuno": "none", "senza": "none", "violetto": "violet"}


def _colour(name: str) -> str:
    key = str(name or "").strip().lower()
    key = SYNONYMS.get(key, key)
    if key not in COLOURS and key not in MULTIPLIER_EXTRA and key not in ("none",):
        raise ElectronicsError(f"unknown colour {name!r}")
    return key


def decode_bands(bands: list[str]) -> dict:
    """4 bands (2 digits, multiplier, tolerance), 5 (3 digits...), 6 (+ temperature coefficient); 3 = no tolerance."""
    colours = [_colour(b) for b in bands]
    if len(colours) not in (3, 4, 5, 6):
        raise ElectronicsError("give 3, 4, 5 or 6 bands, from the side opposite the tolerance band")
    digit_count = 2 if len(colours) in (3, 4) else 3
    digits = colours[:digit_count]
    if any(c not in COLOURS for c in digits):
        raise ElectronicsError("the digit bands cannot be gold, silver or pink: read the resistor from the other side")
    number = int("".join(str(COLOURS.index(c)) for c in digits))
    multiplier = colours[digit_count]
    exponent = MULTIPLIER_EXTRA.get(multiplier, COLOURS.index(multiplier) if multiplier in COLOURS else None)
    if exponent is None:
        raise ElectronicsError(f"{multiplier} is not a multiplier band")
    ohms = number * 10.0 ** exponent
    tolerance_colour = colours[digit_count + 1] if len(colours) > digit_count + 1 else "none"
    if tolerance_colour not in TOLERANCE_BAND:
        raise ElectronicsError(f"{tolerance_colour} is not a tolerance band")
    result = {"ohms": float(f"{ohms:.6g}"), "value": format_value(ohms, "Ω"),
              "tolerance_pct": TOLERANCE_BAND[tolerance_colour], "bands": colours}
    if len(colours) == 6:
        result["tempco_ppm_per_K"] = TEMPCO_BAND.get(colours[5])
    result["range_ohms"] = [float(f"{ohms * (1 - result['tolerance_pct'] / 100):.6g}"),
                            float(f"{ohms * (1 + result['tolerance_pct'] / 100):.6g}")]
    return result


def encode_bands(ohms: float, bands: int = 4, tolerance_pct: float | None = None) -> dict:
    """The colour bands of a value (4 bands: 2 significant digits; 5 bands: 3)."""
    if ohms <= 0:
        raise ElectronicsError("the value must be positive")
    if bands not in (4, 5):
        raise ElectronicsError("bands: 4 or 5")
    digit_count = 2 if bands == 4 else 3
    exponent = math.floor(math.log10(ohms)) - (digit_count - 1)
    number = round(ohms / 10 ** exponent)
    if number >= 10 ** digit_count:
        number //= 10
        exponent += 1
    if exponent < -2 or exponent > 9:
        raise ElectronicsError("value out of the colour-code range (0.1 Ω to 999 GΩ)")
    digits = [COLOURS[int(d)] for d in str(number).zfill(digit_count)]
    multiplier = {-1: "gold", -2: "silver"}.get(exponent, COLOURS[exponent] if exponent >= 0 else "")
    tolerance = tolerance_pct if tolerance_pct is not None else (5.0 if bands == 4 else 1.0)
    tolerance_colour = next((c for c, t in TOLERANCE_BAND.items() if t == tolerance and c not in ("orange", "yellow")),
                            None)
    if tolerance_colour is None:
        raise ElectronicsError(f"no tolerance band for {tolerance} %")
    exact = number * 10.0 ** exponent
    return {"ohms": float(f"{exact:.6g}"), "value": format_value(exact, "Ω"),
            "bands": digits + [multiplier, tolerance_colour], "rounded": abs(exact - ohms) > ohms * 1e-9}


# --------------------------------------------------------------------------- #
# Capacitor and SMD codes
# --------------------------------------------------------------------------- #

CAP_TOLERANCE = {"B": "±0.1 pF", "C": "±0.25 pF", "D": "±0.5 pF", "F": "±1 %", "G": "±2 %", "J": "±5 %",
                 "K": "±10 %", "M": "±20 %", "Z": "+80 / -20 %"}
CAP_VOLTAGE = {"0G": 4, "0L": 5.5, "0J": 6.3, "1A": 10, "1C": 16, "1E": 25, "1V": 35, "1H": 50, "1J": 63, "1K": 80,
               "2A": 100, "2Q": 110, "2B": 125, "2C": 160, "2Z": 180, "2D": 200, "2P": 220, "2E": 250, "2F": 315,
               "2V": 350, "2G": 400, "2W": 450, "2H": 500, "2J": 630, "3A": 1000}


def capacitor_code(code: str) -> dict:
    """"104" = 10 x 10^4 pF = 100 nF; "4R7" = 4.7 pF; optional tolerance letter ("104K") and voltage ("2A104J")."""
    text = str(code or "").strip().upper().replace(" ", "")
    voltage = None
    if len(text) >= 5 and text[:2] in CAP_VOLTAGE:
        voltage, text = CAP_VOLTAGE[text[:2]], text[2:]
    tolerance = None
    if text and text[-1] in CAP_TOLERANCE and not text[-1].isdigit():
        tolerance, text = CAP_TOLERANCE[text[-1]], text[:-1]
    if re.fullmatch(r"\d*R\d+", text):
        picofarads = float(text.replace("R", "."))
    elif re.fullmatch(r"\d{3}", text):
        multiplier = int(text[2])
        if multiplier in (6, 7):
            raise ElectronicsError(f"{code}: multiplier digit {multiplier} is not used in capacitor codes")
        picofarads = int(text[:2]) * {8: 0.01, 9: 0.1}.get(multiplier, 10 ** multiplier)
    elif re.fullmatch(r"\d{1,2}", text):
        picofarads = float(text)
    else:
        raise ElectronicsError(f"{code!r} is not a capacitor code (examples: 104, 472K, 4R7, 2A104J)")
    farads = picofarads * 1e-12
    return {"farads": farads, "value": format_value(farads, "F"), "picofarads": float(f"{picofarads:.6g}"),
            "tolerance": tolerance, "voltage_v": voltage}


EIA96_MULTIPLIER = {"Z": 0.001, "Y": 0.01, "R": 0.01, "X": 0.1, "S": 0.1, "A": 1, "B": 10, "H": 10, "C": 100,
                    "D": 1000, "E": 1e4, "F": 1e5}


def smd_resistor_code(code: str) -> dict:
    """"472" = 4.7 kΩ, "4702" = 47 kΩ, "4R7" = 4.7 Ω, "R010" = 10 mΩ, EIA-96 "01C" = 10 kΩ; "0" / "000" = jumper."""
    text = str(code or "").strip().upper()
    if text in ("0", "00", "000", "0000"):
        return {"ohms": 0.0, "value": "0 Ω (jumper)", "system": "zero-ohm link"}
    if re.fullmatch(r"\d{2}[A-Z]", text) and text[2] in EIA96_MULTIPLIER and text[2] != "R":   # 47R = 47 Ω
        index = int(text[:2])
        if not 1 <= index <= 96:
            raise ElectronicsError(f"{code}: EIA-96 codes go from 01 to 96")
        ohms = E96[index - 1] * EIA96_MULTIPLIER[text[2]]
        system = "EIA-96 (1 %)"
    elif re.fullmatch(r"\d*[RM]\d*", text) and text.count("R") + text.count("M") == 1:
        ohms = float(text.replace("R", ".").replace("M", ".")) * (1e-3 if "M" in text else 1.0)
        system = "R as decimal point" if "R" in text else "M as decimal point (milliohms)"
    elif re.fullmatch(r"\d{3}", text):
        ohms = int(text[:2]) * 10 ** int(text[2])
        system = "3 digits (5 %)"
    elif re.fullmatch(r"\d{4}", text):
        ohms = int(text[:3]) * 10 ** int(text[3])
        system = "4 digits (1 %)"
    else:
        raise ElectronicsError(f"{code!r} is not an SMD resistor code (examples: 472, 4702, 4R7, 01C)")
    return {"ohms": float(f"{ohms:.6g}"), "value": format_value(ohms, "Ω"), "system": system}
