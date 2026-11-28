"""
Vehicle calculations: tyre sizes (ETRTO metric designation), load index and speed symbol, equivalent sizes and the
speedometer error, consumption from two numbers, trip cost, and a repair quote compared with the standard labour
times the user entered (CarlEgid has no proprietary labour-time database: the user's times are the reference).

The tyre equivalences are geometry only: on a road vehicle a different size is legal only when it is listed in the
registration document (in Italy the carta di circolazione) or approved by the manufacturer; the answer says so.
"""

from __future__ import annotations

import re
from typing import Any

from engine.domains.engineering.vehicles import VehicleError

# ETRTO / ISO 4000-1 load index -> kg per tyre
LOAD_INDEX: dict[int, float] = {
    19: 77.5, 20: 80, 21: 82.5, 22: 85, 23: 87.5, 24: 90, 25: 92.5, 26: 95, 27: 97.5, 28: 100, 29: 103, 30: 106,
    31: 109, 32: 112, 33: 115, 34: 118, 35: 121, 36: 125, 37: 128, 38: 132, 39: 136, 40: 140, 41: 145, 42: 150,
    43: 155, 44: 160, 45: 165, 46: 170, 47: 175, 48: 180, 49: 185, 50: 190, 51: 195, 52: 200, 53: 206, 54: 212,
    55: 218, 56: 224, 57: 230, 58: 236, 59: 243, 60: 250, 61: 257, 62: 265, 63: 272, 64: 280, 65: 290, 66: 300,
    67: 307, 68: 315, 69: 325, 70: 335, 71: 345, 72: 355, 73: 365, 74: 375, 75: 387, 76: 400, 77: 412, 78: 425,
    79: 437, 80: 450, 81: 462, 82: 475, 83: 487, 84: 500, 85: 515, 86: 530, 87: 545, 88: 560, 89: 580, 90: 600,
    91: 615, 92: 630, 93: 650, 94: 670, 95: 690, 96: 710, 97: 730, 98: 750, 99: 775, 100: 800, 101: 825, 102: 850,
    103: 875, 104: 900, 105: 925, 106: 950, 107: 975, 108: 1000, 109: 1030, 110: 1060, 111: 1090, 112: 1120,
    113: 1150, 114: 1180, 115: 1215, 116: 1250, 117: 1285, 118: 1320, 119: 1360, 120: 1400, 121: 1450, 122: 1500,
    123: 1550, 124: 1600, 125: 1650, 126: 1700, 127: 1750, 128: 1800, 129: 1850, 130: 1900,
}
# speed symbol -> km/h
SPEED_SYMBOL: dict[str, int] = {"J": 100, "K": 110, "L": 120, "M": 130, "N": 140, "P": 150, "Q": 160, "R": 170,
                                "S": 180, "T": 190, "U": 200, "H": 210, "V": 240, "W": 270, "Y": 300}
SIZE = re.compile(r"(\d{3})\s*/\s*(\d{2})\s*(Z?R|-|B|D)?\s*(\d{2}(?:\.\d)?)(?:\s*(\d{2,3})(?:/(\d{2,3}))?\s*"
                  r"\(?([A-Z])\)?)?", re.IGNORECASE)
CO2_KG_PER_L = {"petrol": 2.31, "diesel": 2.68, "lpg": 1.66}     # tank-to-wheel, common published factors


def parse_tyre(text: str) -> dict:
    """"205/55 R16 91V" -> width, aspect, construction, rim, load index, speed symbol (with kg and km/h)."""
    match = SIZE.search(str(text or "").upper())
    if not match:
        raise VehicleError(f"{text!r} is not a metric tyre size (e.g. 205/55 R16 91V, 120/70 ZR17 58W)")
    width, aspect, construction, rim, load, load_dual, speed = match.groups()
    out: dict[str, Any] = {"size": f"{width}/{aspect} R{rim}", "width_mm": int(width), "aspect_percent": int(aspect),
                           "rim_inch": float(rim), "construction": {"R": "radial", "ZR": "radial (ZR: over 240 km/h)",
                                                                    "-": "cross-ply", "D": "cross-ply",
                                                                    "B": "belted bias"}.get(
                               (construction or "R").upper(), "radial")}
    if load:
        index = int(load)
        if index not in LOAD_INDEX:
            raise VehicleError(f"load index {index} is outside the table (19-130)")
        out["load_index"] = index
        out["load_kg"] = LOAD_INDEX[index]
        if load_dual:
            out["load_index_dual"] = int(load_dual)
    if speed:
        symbol = speed.upper()
        if symbol not in SPEED_SYMBOL:
            raise VehicleError(f"speed symbol {symbol!r} is unknown")
        out["speed_symbol"] = symbol
        out["max_speed_km_h"] = SPEED_SYMBOL[symbol]
    out.update(tyre_geometry(int(width), int(aspect), float(rim)))
    return out


def tyre_geometry(width: int, aspect: int, rim: float) -> dict:
    sidewall = width * aspect / 100
    diameter = rim * 25.4 + 2 * sidewall
    circumference = diameter * 3.141592653589793
    return {"sidewall_mm": round(sidewall, 1), "diameter_mm": round(diameter, 1),
            "circumference_mm": round(circumference, 1), "revolutions_per_km": round(1e6 / circumference, 1)}


def tyre_compare(reference: str, other: str) -> dict:
    """The other size against the reference: diameter difference and what the speedometer shows."""
    ref, alt = parse_tyre(reference), parse_tyre(other)
    ratio = alt["diameter_mm"] / ref["diameter_mm"]
    out = {"reference": ref, "other": alt, "diameter_difference_percent": round((ratio - 1) * 100, 2),
           "true_speed_when_speedometer_shows_100": round(100 * ratio, 1),
           "note": "geometry only: a different size is legal only if it is in the registration document (carta di "
                   "circolazione) or approved by the manufacturer"}
    if "load_kg" in ref and "load_kg" in alt and alt["load_kg"] < ref["load_kg"]:
        out["warning"] = "the other tyre carries less load than the reference: not allowed"
    if "max_speed_km_h" in ref and "max_speed_km_h" in alt and alt["max_speed_km_h"] < ref["max_speed_km_h"]:
        out.setdefault("warning", "")
        out["warning"] = (out["warning"] + "; " if out["warning"] else "") + (
            "lower speed symbol than the reference (in Italy allowed only for M+S winter tyres with the speed "
            "sticker in sight of the driver)")
    return out


def tyre_equivalents(reference: str, tolerance_percent: float = 3.0, rims: list[float] | None = None) -> dict:
    """Common metric sizes whose outer diameter is within ±tolerance of the reference, closest first."""
    ref = parse_tyre(reference)
    rim_choices = rims or [ref["rim_inch"] - 1, ref["rim_inch"], ref["rim_inch"] + 1]
    widths = range(max(115, ref["width_mm"] - 30), ref["width_mm"] + 31, 10)
    found = []
    for rim in rim_choices:
        for width in widths:
            for aspect in range(25, 85, 5):
                geometry = tyre_geometry(width, aspect, rim)
                difference = (geometry["diameter_mm"] / ref["diameter_mm"] - 1) * 100
                if abs(difference) <= tolerance_percent and not (width == ref["width_mm"] and aspect ==
                                                                 ref["aspect_percent"] and rim == ref["rim_inch"]):
                    found.append({"size": f"{width}/{aspect} R{rim:g}", "diameter_mm": geometry["diameter_mm"],
                                  "difference_percent": round(difference, 2)})
    found.sort(key=lambda row: abs(row["difference_percent"]))
    return {"reference": ref, "tolerance_percent": tolerance_percent, "equivalents": found[:25],
            "note": "same load index and speed symbol (or higher) needed; legal only when listed in the "
                    "registration document or approved by the manufacturer; check the clearance in the wheel arch"}


def consumption(distance_km: float, fuel: float, unit: str = "L", price: float | None = None) -> dict:
    """L (or kWh) used over a distance -> per 100 km, km per unit, mpg, cost per km."""
    distance, amount = float(distance_km), float(fuel)
    if distance <= 0 or amount <= 0:
        raise VehicleError("distance and amount must be positive")
    unit = unit if unit in ("L", "kWh", "kg") else "L"
    out: dict[str, Any] = {f"{unit}_per_100_km": round(amount / distance * 100, 3),
                           f"km_per_{unit}": round(distance / amount, 3)}
    if unit == "L":
        out["mpg_us"] = round(distance / 1.609344 / (amount / 3.785411784), 2)
        out["mpg_uk"] = round(distance / 1.609344 / (amount / 4.54609), 2)
    if price is not None:
        out["cost_per_km"] = round(float(price) * amount / distance, 4)
    return out


def trip_cost(distance_km: float, consumption_per_100: float, price: float, fuel: str = "petrol",
              tolls: float = 0.0, parking: float = 0.0, people: int = 1, round_trip: bool = False) -> dict:
    """Fuel / energy, tolls and parking of a trip; per person; CO2 for liquid fuels."""
    distance = float(distance_km) * (2 if round_trip else 1)
    if distance <= 0 or float(consumption_per_100) <= 0:
        raise VehicleError("distance and consumption must be positive")
    amount = distance * float(consumption_per_100) / 100
    energy_cost = amount * float(price)
    total = energy_cost + float(tolls) + float(parking)
    out: dict[str, Any] = {"distance_km": round(distance, 1),
                           ("kwh" if fuel == "electric" else "litres"): round(amount, 2),
                           "fuel_cost": round(energy_cost, 2), "tolls": float(tolls), "parking": float(parking),
                           "total": round(total, 2), "per_person": round(total / max(1, int(people)), 2),
                           "cost_per_km": round(total / distance, 4),
                           "note": "currency of the prices given; tolls as given (CarlEgid does not look them up)"}
    if fuel in CO2_KG_PER_L:
        out["co2_kg"] = round(amount * CO2_KG_PER_L[fuel], 1)
    return out


def quote_compare(lines: list[dict], standard_times: dict[str, float], hourly_rate: float | None = None,
                  tolerance_percent: float = 20.0) -> dict:
    """
    A repair quote [{operation, hours, labour_cost?, parts?}] against the user's standard times {operation: hours}:
    per line the billed vs standard hours, the difference and its cost at the hourly rate, flagged beyond tolerance.
    """
    if not lines:
        raise VehicleError("give the quote lines [{operation, hours}]")
    known = {str(k).strip().lower(): float(v) for k, v in (standard_times or {}).items()}
    rows, total_billed, total_standard, parts = [], 0.0, 0.0, 0.0
    for line in lines:
        operation = str(line.get("operation") or "").strip()
        billed = float(line.get("hours") or 0)
        rate = float(hourly_rate) if hourly_rate else (float(line["labour_cost"]) / billed
                                                       if line.get("labour_cost") and billed else None)
        parts += float(line.get("parts") or 0)
        row: dict[str, Any] = {"operation": operation, "billed_hours": billed}
        standard = known.get(operation.lower())
        if standard is None:
            row["standard_hours"] = None
            row["note"] = "no standard time entered for this operation"
        else:
            difference = billed - standard
            row.update({"standard_hours": standard, "difference_hours": round(difference, 2),
                        "difference_percent": round(difference / standard * 100, 1) if standard else None})
            if rate:
                row["difference_cost"] = round(difference * rate, 2)
            if standard and difference / standard * 100 > tolerance_percent:
                row["flag"] = f"over the standard time by more than {tolerance_percent:g} %"
            total_standard += standard
        total_billed += billed
        rows.append(row)
    out = {"lines": rows, "billed_hours": round(total_billed, 2), "standard_hours_known": round(total_standard, 2),
           "parts_total": round(parts, 2)}
    if hourly_rate:
        out["labour_at_rate"] = round(total_billed * float(hourly_rate), 2)
    return out
