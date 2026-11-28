"""
Body composition and heart-rate zones (estimates, never a diagnosis).

  US Navy (Hodgdon & Beckett 1984), circumferences in cm, Siri form:
      men    %BF = 495 / (1.0324 - 0.19077 log10(waist - neck) + 0.15456 log10(height)) - 450
      women  %BF = 495 / (1.29579 - 0.35004 log10(waist + hip - neck) + 0.22100 log10(height)) - 450
  Jackson-Pollock skinfolds (mm) -> body density, then Siri %BF = 495 / density - 450:
      men 3 sites (chest, abdomen, thigh)          1.10938 - 0.0008267 S + 0.0000016 S^2 - 0.0002574 age
      women 3 sites (triceps, suprailiac, thigh)   1.0994921 - 0.0009929 S + 0.0000023 S^2 - 0.0001392 age
      men 7 sites                                  1.112 - 0.00043499 S + 0.00000055 S^2 - 0.00028826 age
      women 7 sites                                1.097 - 0.00046971 S + 0.00000056 S^2 - 0.00012828 age
      (7 sites: chest, midaxillary, triceps, subscapular, abdomen, suprailiac, thigh)
  BMI = kg / m^2; FFMI = lean kg / m^2, normalised FFMI = FFMI + 6.1 (1.8 - m)
  Heart-rate zones: maximum HR measured, or estimated with Tanaka (208 - 0.7 age); with a resting HR the zones use
  the heart-rate reserve (Karvonen), otherwise percentages of the maximum.
"""

from __future__ import annotations

import math

from engine.domains.everyday.fitness.points import sex_of

JP3_SITES = {"male": ("chest", "abdomen", "thigh"), "female": ("triceps", "suprailiac", "thigh")}
JP7_SITES = ("chest", "midaxillary", "triceps", "subscapular", "abdomen", "suprailiac", "thigh")
JP = {("male", 3): (1.10938, 0.0008267, 0.0000016, 0.0002574),
      ("female", 3): (1.0994921, 0.0009929, 0.0000023, 0.0001392),
      ("male", 7): (1.112, 0.00043499, 0.00000055, 0.00028826),
      ("female", 7): (1.097, 0.00046971, 0.00000056, 0.00012828)}
ZONES = ((1, "recovery", 0.50, 0.60), (2, "aerobic base", 0.60, 0.70), (3, "tempo", 0.70, 0.80),
         (4, "threshold", 0.80, 0.90), (5, "maximal", 0.90, 1.00))
INCH_CM = 2.54


def siri(density: float) -> float:
    return 495.0 / density - 450.0


def navy_body_fat(sex: str, height_cm: float, neck_cm: float, waist_cm: float, hip_cm: float | None = None) -> float:
    """US Navy circumference method (cm). Women need the hip circumference too."""
    sex = sex_of(sex)
    if min(height_cm, neck_cm, waist_cm) <= 0:
        raise ValueError("height, neck and waist must be positive (cm)")
    if sex == "male":
        if waist_cm <= neck_cm:
            raise ValueError("the waist must be larger than the neck")
        density = 1.0324 - 0.19077 * math.log10(waist_cm - neck_cm) + 0.15456 * math.log10(height_cm)
    else:
        if not hip_cm or hip_cm <= 0:
            raise ValueError("the US Navy method for women needs the hip circumference")
        if waist_cm + hip_cm <= neck_cm:
            raise ValueError("waist + hip must be larger than the neck")
        density = 1.29579 - 0.35004 * math.log10(waist_cm + hip_cm - neck_cm) + 0.22100 * math.log10(height_cm)
    return siri(density)


def jackson_pollock(sex: str, age: float, skinfolds_mm: dict[str, float]) -> dict:
    """3 or 7 sites from the names given (the 7-site formula when all 7 are there)."""
    sex = sex_of(sex)
    folds = {str(k).lower(): float(v) for k, v in (skinfolds_mm or {}).items() if v is not None}
    if all(site in folds for site in JP7_SITES):
        sites = JP7_SITES
    elif all(site in folds for site in JP3_SITES[sex]):
        sites = JP3_SITES[sex]
    else:
        raise ValueError(f"Jackson-Pollock needs the 3 sites {', '.join(JP3_SITES[sex])} or the 7 sites "
                         f"{', '.join(JP7_SITES)} (mm)")
    if any(folds[s] <= 0 for s in sites) or age <= 0:
        raise ValueError("skinfolds and age must be positive")
    total = sum(folds[s] for s in sites)
    a, b, c, d = JP[(sex, len(sites))]
    density = a - b * total + c * total ** 2 - d * age
    return {"sites": len(sites), "sum_mm": round(total, 1), "density": round(density, 5),
            "body_fat_percent": round(siri(density), 1)}


def bmi(weight_kg: float, height_cm: float) -> float:
    if weight_kg <= 0 or height_cm <= 0:
        raise ValueError("weight and height must be positive")
    return weight_kg / (height_cm / 100.0) ** 2


def ffmi(weight_kg: float, height_cm: float, body_fat_percent: float) -> dict:
    lean = weight_kg * (1 - body_fat_percent / 100.0)
    metres = height_cm / 100.0
    value = lean / metres ** 2
    return {"lean_mass_kg": round(lean, 1), "ffmi": round(value, 1), "normalised_ffmi": round(value + 6.1 * (1.8 - metres), 1)}


def max_heart_rate(age: float) -> float:
    """Tanaka, Monahan & Seals (2001): an ESTIMATE (individuals vary by +-10 bpm or more)."""
    if age <= 0:
        raise ValueError("age must be positive")
    return 208.0 - 0.7 * age


def heart_rate_zones(max_hr: float | None = None, age: float | None = None, resting_hr: float | None = None) -> dict:
    estimated = max_hr is None
    if estimated:
        if age is None:
            raise ValueError("give the measured maximum heart rate, or the age to estimate it")
        max_hr = max_heart_rate(age)
    if resting_hr is not None and not 25 <= resting_hr < max_hr:
        raise ValueError("the resting heart rate must be between 25 bpm and the maximum")
    zones = []
    for number, name, low, high in ZONES:
        if resting_hr is not None:
            reserve = max_hr - resting_hr
            bounds = (resting_hr + low * reserve, resting_hr + high * reserve)
        else:
            bounds = (low * max_hr, high * max_hr)
        zones.append({"zone": number, "name": name, "percent": f"{int(low * 100)}-{int(high * 100)}",
                      "bpm_low": round(bounds[0]), "bpm_high": round(bounds[1])})
    return {"max_hr": round(max_hr), "max_hr_estimated": estimated,
            "method": "Karvonen (heart-rate reserve)" if resting_hr is not None else "percent of maximum HR",
            "zones": zones}


def inches_to_cm(value: float) -> float:
    return value * INCH_CM
