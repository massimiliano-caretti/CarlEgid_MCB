"""
Energy and macros: estimates from published equations, with safety floors.

  Mifflin-St Jeor (1990)   BMR = 10 kg + 6.25 cm - 5 years + 5 (men) / - 161 (women)
  Katch-McArdle            BMR = 370 + 21.6 * lean mass (kg), lean mass = weight * (1 - body fat %): used when the
                           body fat is known (it does not need sex or age)
  TDEE                     BMR * activity factor (1.2 sedentary, 1.375 light, 1.55 moderate, 1.725 very active,
                           1.9 extremely active)
  Targets                  maintenance; cut = a deficit of 10-25 % (default 20 %); bulk = a surplus of 5-15 %
                           (default 10 %); recomposition = maintenance with high protein
  Macros                   protein in g / kg (default 1.6 maintenance / bulk, 2.2 cut: the ranges of the ISSN
                           position stand, 1.4-2.0 g/kg, up to 2.3-3.1 g/kg of lean mass in a cut), fat 0.8 g / kg
                           (never under 0.5 g / kg), the rest carbohydrates; 4 / 4 / 9 kcal per gram

Safety (eating-disorder awareness): the deficit is capped at MAX_DEFICIT, the target never goes under the BMR nor
under ABSOLUTE_FLOOR_KCAL, and a warning is returned whenever a request had to be limited. Everything is an estimate
(the equations predict the average of a population within about +-10 %): the texts say so.
"""

from __future__ import annotations

from engine.domains.everyday.fitness.points import sex_of

ACTIVITY = {"sedentary": 1.2, "light": 1.375, "moderate": 1.55, "active": 1.725, "very_active": 1.9}
GOALS = ("maintain", "cut", "bulk", "recomp")
DEFAULT_CHANGE = {"maintain": 0.0, "recomp": 0.0, "cut": -0.20, "bulk": 0.10}
MAX_DEFICIT = 0.25
MAX_SURPLUS = 0.20
ABSOLUTE_FLOOR_KCAL = {"male": 1500.0, "female": 1200.0}
PROTEIN_G_PER_KG = {"maintain": 1.6, "recomp": 2.0, "cut": 2.2, "bulk": 1.6}
FAT_G_PER_KG = 0.8
MIN_FAT_G_PER_KG = 0.5
KCAL = {"protein": 4.0, "carbs": 4.0, "fat": 9.0}


def _positive(**values: float) -> None:
    for name, value in values.items():
        if value is None or value <= 0:
            raise ValueError(f"{name} must be positive")


def mifflin_st_jeor(weight_kg: float, height_cm: float, age: float, sex: str) -> float:
    _positive(weight_kg=weight_kg, height_cm=height_cm, age=age)
    base = 10 * weight_kg + 6.25 * height_cm - 5 * age
    return base + (5 if sex_of(sex) == "male" else -161)


def katch_mcardle(weight_kg: float, body_fat_percent: float) -> float:
    _positive(weight_kg=weight_kg)
    if not 2 <= body_fat_percent <= 70:
        raise ValueError("body fat must be a percentage between 2 and 70")
    return 370 + 21.6 * weight_kg * (1 - body_fat_percent / 100.0)


def tdee(bmr: float, activity: str) -> float:
    factor = ACTIVITY.get(str(activity or "").lower().replace(" ", "_"))
    if factor is None:
        raise ValueError("activity must be one of " + ", ".join(ACTIVITY))
    return bmr * factor


def energy_plan(weight_kg: float, activity: str, goal: str = "maintain", *, height_cm: float | None = None,
                age: float | None = None, sex: str = "", body_fat_percent: float | None = None,
                change: float | None = None, protein_g_per_kg: float | None = None,
                fat_g_per_kg: float | None = None, meals: int = 0) -> dict:
    """BMR, TDEE, the calorie target of the goal and the macros, with every limit applied and reported."""
    goal = str(goal or "maintain").lower()
    if goal not in GOALS:
        raise ValueError("goal must be one of " + ", ".join(GOALS))
    warnings: list[str] = []
    if body_fat_percent:
        bmr, equation = katch_mcardle(weight_kg, body_fat_percent), "Katch-McArdle"
    else:
        if not (height_cm and age and sex):
            raise ValueError("Mifflin-St Jeor needs height_cm, age and sex (or give body_fat_percent for "
                             "Katch-McArdle)")
        bmr, equation = mifflin_st_jeor(weight_kg, height_cm, age, sex), "Mifflin-St Jeor"
    if age is not None and age < 18:
        warnings.append("under 18: only general guidance; growth needs enough energy, no deficit without a "
                        "paediatrician or dietitian")
    maintenance = tdee(bmr, activity)
    change = DEFAULT_CHANGE[goal] if change is None else float(change)
    if goal == "cut" and change > 0:
        change = -change
    if change < -MAX_DEFICIT:
        warnings.append(f"a deficit of {abs(change):.0%} is too aggressive: limited to {MAX_DEFICIT:.0%} "
                        "(faster loss costs muscle and is not safe without medical supervision)")
        change = -MAX_DEFICIT
    if change > MAX_SURPLUS:
        warnings.append(f"a surplus of {change:.0%} mostly adds fat: limited to {MAX_SURPLUS:.0%}")
        change = MAX_SURPLUS
    if age is not None and age < 18 and change < 0:
        change = 0.0
    target = maintenance * (1 + change)
    floor = max(bmr, ABSOLUTE_FLOOR_KCAL.get(sex_of(sex), 1200.0) if sex else 1200.0)
    if target < floor:
        warnings.append(f"the target was raised to {floor:.0f} kcal: CarlEgid never plans under the BMR or "
                        f"{floor:.0f} kcal per day without medical supervision")
        target = floor
    protein_per_kg = protein_g_per_kg or PROTEIN_G_PER_KG[goal]
    fat_per_kg = max(fat_g_per_kg or FAT_G_PER_KG, MIN_FAT_G_PER_KG)
    protein = protein_per_kg * weight_kg
    fat = fat_per_kg * weight_kg
    carbs = (target - protein * KCAL["protein"] - fat * KCAL["fat"]) / KCAL["carbs"]
    if carbs < 0:
        fat = max(MIN_FAT_G_PER_KG * weight_kg, (target - protein * KCAL["protein"]) / KCAL["fat"])
        carbs = max((target - protein * KCAL["protein"] - fat * KCAL["fat"]) / KCAL["carbs"], 0.0)
        warnings.append("protein and fat fill the target: carbohydrates are at their minimum")
    plan = {"equation": equation, "bmr_kcal": round(bmr), "activity_factor": ACTIVITY[activity.lower().replace(" ", "_")],
            "tdee_kcal": round(maintenance), "goal": goal, "change_percent": round(change * 100, 1),
            "target_kcal": round(target), "protein_g": round(protein), "fat_g": round(fat), "carbs_g": round(carbs),
            "protein_g_per_kg": round(protein_per_kg, 2), "warnings": warnings,
            "estimate": "equations predict a population average (about +-10 %): adjust after 2-3 weeks of real "
                        "weight trend"}
    if meals and meals > 0:
        plan["per_meal"] = {"meals": int(meals), "protein_g": round(protein / meals), "carbs_g": round(carbs / meals),
                            "fat_g": round(fat / meals), "kcal": round(target / meals)}
    if goal == "cut":
        plan["weekly_loss_kg"] = round((maintenance - target) * 7 / 7700, 2)
        if weight_kg and plan["weekly_loss_kg"] > weight_kg * 0.01:
            warnings.append("more than 1 % of body weight per week: consider a smaller deficit")
    return plan
