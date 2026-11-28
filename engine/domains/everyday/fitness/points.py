"""
Powerlifting points: the bodyweight-adjusted scores used to compare lifters of different weights.

  Wilks (original, R. Wilks)   score = total * 500 / (a + b x + c x^2 + d x^3 + e x^4 + f x^5), x = bodyweight in kg
                               clamped to the published range (men 40-201.9 kg, women 26.51-154.53 kg)
  DOTS (Tim Konertz, 2019)     score = total * 500 / (a x^4 + b x^3 + c x^2 + d x + e), x clamped to men 40-210 kg,
                               women 40-150 kg
  IPF GL points (IPF, 2020)    score = total * 100 / (A - B * exp(-C x)), with A, B, C per sex, equipment (classic =
                               raw / equipped) and event (powerlifting total or bench press only); 0 under 35 kg

The coefficients are the published ones (the same as OpenPowerlifting's implementation). The scores compare lifts;
they are not a measure of health or fitness.
"""

from __future__ import annotations

import math

WILKS = {
    "male": (-216.0475144, 16.2606339, -0.002388645, -0.00113732, 7.01863e-06, -1.291e-08),
    "female": (594.31747775582, -27.23842536447, 0.82112226871, -0.00930733913, 4.731582e-05, -9.054e-08),
}
WILKS_RANGE = {"male": (40.0, 201.9), "female": (26.51, 154.53)}

DOTS = {
    "male": (-0.000001093, 0.0007391293, -0.1918759221, 24.0900756, -307.75076),
    "female": (-0.0000010706, 0.0005158568, -0.1126655495, 13.6175032, -57.96288),
}
DOTS_RANGE = {"male": (40.0, 210.0), "female": (40.0, 150.0)}

# (sex, equipment, event) -> (A, B, C)
IPF_GL = {
    ("male", "classic", "powerlifting"): (1199.72839, 1025.18162, 0.00921),
    ("male", "equipped", "powerlifting"): (1236.25115, 1449.21864, 0.01644),
    ("male", "classic", "bench"): (320.98041, 281.40258, 0.01008),
    ("male", "equipped", "bench"): (381.22073, 733.79378, 0.02398),
    ("female", "classic", "powerlifting"): (610.32796, 1045.59282, 0.03048),
    ("female", "equipped", "powerlifting"): (758.63878, 949.31382, 0.02435),
    ("female", "classic", "bench"): (142.40398, 442.52671, 0.04724),
    ("female", "equipped", "bench"): (221.82209, 357.00377, 0.02937),
}
SEXES = {"m": "male", "male": "male", "man": "male", "uomo": "male", "maschio": "male",
         "f": "female", "female": "female", "woman": "female", "donna": "female", "femmina": "female"}


def sex_of(value: str) -> str:
    sex = SEXES.get(str(value or "").strip().lower())
    if sex is None:
        raise ValueError("sex must be male or female (the published formulas have one set of coefficients each)")
    return sex


def _clamp(x: float, bounds: tuple[float, float]) -> float:
    return min(max(x, bounds[0]), bounds[1])


def _positive(total: float, bodyweight: float) -> None:
    if total <= 0 or bodyweight <= 0:
        raise ValueError("total and bodyweight must be positive (kg)")


def wilks(total_kg: float, bodyweight_kg: float, sex: str) -> float:
    _positive(total_kg, bodyweight_kg)
    sex = sex_of(sex)
    x = _clamp(bodyweight_kg, WILKS_RANGE[sex])
    a, b, c, d, e, f = WILKS[sex]
    return total_kg * 500.0 / (a + b * x + c * x ** 2 + d * x ** 3 + e * x ** 4 + f * x ** 5)


def dots(total_kg: float, bodyweight_kg: float, sex: str) -> float:
    _positive(total_kg, bodyweight_kg)
    sex = sex_of(sex)
    x = _clamp(bodyweight_kg, DOTS_RANGE[sex])
    a, b, c, d, e = DOTS[sex]
    return total_kg * 500.0 / (a * x ** 4 + b * x ** 3 + c * x ** 2 + d * x + e)


def ipf_gl(total_kg: float, bodyweight_kg: float, sex: str, equipment: str = "classic",
           event: str = "powerlifting") -> float:
    _positive(total_kg, bodyweight_kg)
    sex = sex_of(sex)
    equipment = {"raw": "classic", "classic": "classic", "equipped": "equipped", "single-ply": "equipped"}.get(
        str(equipment).lower())
    event = {"powerlifting": "powerlifting", "total": "powerlifting", "sbd": "powerlifting", "bench": "bench",
             "bench press": "bench", "b": "bench"}.get(str(event).lower())
    if equipment is None or event is None:
        raise ValueError("equipment: classic (raw) or equipped; event: powerlifting (total) or bench")
    if bodyweight_kg < 35:
        return 0.0
    a, b, c = IPF_GL[(sex, equipment, event)]
    return total_kg * 100.0 / (a - b * math.exp(-c * bodyweight_kg))


def all_points(total_kg: float, bodyweight_kg: float, sex: str, equipment: str = "classic",
               event: str = "powerlifting") -> dict:
    return {"wilks": round(wilks(total_kg, bodyweight_kg, sex), 2),
            "dots": round(dots(total_kg, bodyweight_kg, sex), 2),
            "ipf_gl": round(ipf_gl(total_kg, bodyweight_kg, sex, equipment, event), 2)}
