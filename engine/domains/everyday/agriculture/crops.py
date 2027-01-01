"""
FAO-56 crop tables (Allen et al. 1998) and the single crop coefficient curve.

  KC        Table 12: Kc ini, Kc mid, Kc end and the maximum crop height h (m), for a sub-humid climate
            (RHmin ~ 45 %, u2 ~ 2 m/s); where a row has no Kc ini the group value printed in the table applies
  ROOTS     Table 22: maximum effective rooting depth Zr (m, range) and the depletion fraction p (at ETc ~ 5 mm/day)
  STAGES    Table 11: lengths of the four stages (initial, development, mid-season, late season, days) with the
            planting month and region of each row; the user's own dates win
Equations: Kc mid / Kc end climate adjustment (eq. 62, eq. 65 when Kc end >= 0.45), Kc during the development and
late stages by linear interpolation (eq. 66), p adjusted for ETc (Table 22 footnote: p + 0.04 (5 - ETc), 0.1-0.8).
Names are matched in English and Italian (aliases); an unknown crop is never guessed: the caller gets the list.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

from engine.domains.everyday.agriculture import AgricultureError

SOURCE_KC = "FAO-56 Table 12 (Allen et al. 1998)"
SOURCE_ROOTS = "FAO-56 Table 22"
SOURCE_STAGES = "FAO-56 Table 11"

# key: (label, Kc ini, Kc mid, Kc end, h max m)
KC: dict[str, tuple[str, float, float, float, float]] = {
    # small vegetables (group Kc ini 0.7)
    "broccoli": ("Broccoli", 0.7, 1.05, 0.95, 0.3),
    "cabbage": ("Cabbage", 0.7, 1.05, 0.95, 0.4),
    "carrots": ("Carrots", 0.7, 1.05, 0.95, 0.3),
    "cauliflower": ("Cauliflower", 0.7, 1.05, 0.95, 0.4),
    "celery": ("Celery", 0.7, 1.05, 1.00, 0.6),
    "garlic": ("Garlic", 0.7, 1.00, 0.70, 0.3),
    "lettuce": ("Lettuce", 0.7, 1.00, 0.95, 0.3),
    "onions_dry": ("Onions, dry", 0.7, 1.05, 0.75, 0.4),
    "spinach": ("Spinach", 0.7, 1.00, 0.95, 0.3),
    # Solanaceae (group Kc ini 0.6)
    "eggplant": ("Egg plant", 0.6, 1.05, 0.90, 0.8),
    "sweet_peppers": ("Sweet peppers (bell)", 0.6, 1.05, 0.90, 0.7),
    "tomato": ("Tomato", 0.6, 1.15, 0.80, 0.6),          # Table 12: Kc end 0.70-0.90 (mid value)
    # Cucurbitaceae (group Kc ini 0.5)
    "cantaloupe": ("Cantaloupe", 0.5, 0.85, 0.60, 0.3),
    "cucumber": ("Cucumber, fresh market", 0.6, 1.00, 0.75, 0.3),
    "pumpkin": ("Pumpkin, winter squash", 0.5, 1.00, 0.80, 0.4),
    "zucchini": ("Squash, zucchini", 0.5, 0.95, 0.75, 0.3),
    "sweet_melons": ("Sweet melons", 0.5, 1.05, 0.75, 0.4),
    "watermelon": ("Watermelon", 0.4, 1.00, 0.75, 0.4),
    # roots and tubers
    "potato": ("Potato", 0.5, 1.15, 0.75, 0.6),
    "sugar_beet": ("Sugar beet", 0.35, 1.20, 0.70, 0.5),
    # legumes (group Kc ini 0.4)
    "beans_green": ("Beans, green", 0.5, 1.05, 0.90, 0.4),
    "beans_dry": ("Beans, dry", 0.4, 1.15, 0.35, 0.4),
    "chick_pea": ("Chick pea", 0.4, 1.00, 0.35, 0.4),
    "peas_fresh": ("Peas, fresh", 0.5, 1.15, 1.10, 0.5),
    # perennial vegetables
    "artichokes": ("Artichokes", 0.5, 1.00, 0.95, 0.7),
    "asparagus": ("Asparagus", 0.5, 0.95, 0.30, 0.5),
    "strawberries": ("Strawberries", 0.40, 0.85, 0.75, 0.2),
    # oil crops, cereals, forage
    "sunflower": ("Sunflower", 0.35, 1.05, 0.35, 2.0),     # Table 12: Kc mid 1.0-1.15 (mid value)
    "barley": ("Barley", 0.3, 1.15, 0.25, 1.0),
    "winter_wheat": ("Winter wheat", 0.7, 1.15, 0.30, 1.0),   # Kc ini 0.7 unfrozen soil; Kc end 0.25-0.40
    "maize_grain": ("Maize, field (grain)", 0.3, 1.20, 0.35, 2.0),   # Kc end 0.60 harvested wet, 0.35 dried in field
    "maize_sweet": ("Maize, sweet", 0.3, 1.15, 1.05, 1.5),
    "alfalfa_hay": ("Alfalfa hay (averaged cutting effects)", 0.40, 0.95, 0.90, 0.7),
    # grapes and berries
    "berries": ("Berries (bushes)", 0.30, 1.05, 0.50, 1.5),
    "grapes_table": ("Grapes, table or raisin", 0.30, 0.85, 0.45, 2.0),
    "grapes_wine": ("Grapes, wine", 0.30, 0.70, 0.45, 1.75),
    # fruit trees
    "almonds": ("Almonds, no ground cover", 0.40, 0.90, 0.65, 5.0),
    "apples": ("Apples / cherries / pears, no ground cover, killing frost", 0.45, 0.95, 0.70, 4.0),
    "apples_no_frost": ("Apples / cherries / pears, no ground cover, no frosts", 0.60, 0.95, 0.75, 4.0),
    "apples_cover": ("Apples / cherries / pears, active ground cover, killing frost", 0.50, 1.20, 0.95, 4.0),
    "apples_cover_no_frost": ("Apples / cherries / pears, active ground cover, no frosts", 0.80, 1.20, 0.85, 4.0),
    "stone_fruit": ("Apricots / peaches / stone fruit, no ground cover, killing frost", 0.45, 0.90, 0.65, 3.0),
    "stone_fruit_no_frost": ("Apricots / peaches / stone fruit, no ground cover, no frosts", 0.55, 0.90, 0.65, 3.0),
    "stone_fruit_cover": ("Apricots / peaches / stone fruit, active ground cover, killing frost", 0.50, 1.15, 0.90,
                          3.0),
    "stone_fruit_cover_no_frost": ("Apricots / peaches / stone fruit, active ground cover, no frosts", 0.80, 1.15,
                                   0.85, 3.0),
    "avocado": ("Avocado, no ground cover", 0.60, 0.85, 0.75, 3.0),
    "citrus_70": ("Citrus, no ground cover, 70% canopy", 0.70, 0.65, 0.70, 4.0),
    "citrus_50": ("Citrus, no ground cover, 50% canopy", 0.65, 0.60, 0.65, 3.0),
    "citrus_20": ("Citrus, no ground cover, 20% canopy", 0.50, 0.45, 0.55, 2.0),
    "kiwi": ("Kiwi", 0.40, 1.05, 1.05, 3.0),
    "olives": ("Olives (40-60% ground cover by canopy)", 0.65, 0.70, 0.70, 4.0),
    "pistachios": ("Pistachios, no ground cover", 0.40, 1.10, 0.45, 4.0),
    "walnut": ("Walnut orchard", 0.50, 1.10, 0.65, 4.5),
}

# key: (Zr min m, Zr max m, p)
ROOTS: dict[str, tuple[float, float, float]] = {
    "broccoli": (0.4, 0.6, 0.45), "cabbage": (0.5, 0.8, 0.45), "carrots": (0.5, 1.0, 0.35),
    "cauliflower": (0.4, 0.7, 0.45), "celery": (0.3, 0.5, 0.20), "garlic": (0.3, 0.5, 0.30),
    "lettuce": (0.3, 0.5, 0.30), "onions_dry": (0.3, 0.6, 0.30), "spinach": (0.3, 0.5, 0.20),
    "eggplant": (0.7, 1.2, 0.45), "sweet_peppers": (0.5, 1.0, 0.30), "tomato": (0.7, 1.5, 0.40),
    "cantaloupe": (0.9, 1.5, 0.45), "cucumber": (0.7, 1.2, 0.50), "pumpkin": (1.0, 1.5, 0.35),
    "zucchini": (0.6, 1.0, 0.50), "sweet_melons": (0.8, 1.5, 0.40), "watermelon": (0.8, 1.5, 0.40),
    "potato": (0.4, 0.6, 0.35), "sugar_beet": (0.7, 1.2, 0.55), "beans_green": (0.5, 0.7, 0.45),
    "beans_dry": (0.6, 0.9, 0.45), "chick_pea": (0.6, 1.0, 0.50), "peas_fresh": (0.6, 1.0, 0.35),
    "artichokes": (0.6, 0.9, 0.45), "asparagus": (1.2, 1.8, 0.45), "strawberries": (0.2, 0.3, 0.20),
    "sunflower": (0.8, 1.5, 0.45), "barley": (1.0, 1.5, 0.55), "winter_wheat": (1.5, 1.8, 0.55),
    "maize_grain": (1.0, 1.7, 0.55), "maize_sweet": (0.8, 1.2, 0.50), "alfalfa_hay": (1.0, 2.0, 0.55),
    "berries": (0.6, 1.2, 0.50), "grapes_table": (1.0, 2.0, 0.35), "grapes_wine": (1.0, 2.0, 0.45),
    "almonds": (1.0, 2.0, 0.40), "apples": (1.0, 2.0, 0.50), "apples_no_frost": (1.0, 2.0, 0.50),
    "apples_cover": (1.0, 2.0, 0.50), "apples_cover_no_frost": (1.0, 2.0, 0.50), "stone_fruit": (1.0, 2.0, 0.50),
    "stone_fruit_no_frost": (1.0, 2.0, 0.50), "stone_fruit_cover": (1.0, 2.0, 0.50),
    "stone_fruit_cover_no_frost": (1.0, 2.0, 0.50), "avocado": (0.5, 1.0, 0.70), "citrus_70": (1.2, 1.5, 0.50),
    "citrus_50": (1.1, 1.5, 0.50), "citrus_20": (0.8, 1.1, 0.50), "kiwi": (0.7, 1.3, 0.35),
    "olives": (1.2, 1.7, 0.65), "pistachios": (1.0, 1.5, 0.40), "walnut": (1.7, 2.4, 0.50),
}

# key: [(init, dev, mid, late, planting / leaf-out month, region)]
STAGES: dict[str, list[tuple[int, int, int, int, str, str]]] = {
    "olives": [(30, 90, 60, 90, "March", "Mediterranean (new leaves in March)")],
    "grapes_wine": [(30, 60, 40, 80, "April", "Mid latitudes (wine)")],
    "grapes_table": [(20, 40, 120, 60, "April", "Low latitudes"), (20, 50, 75, 60, "March", "California, USA"),
                     (20, 50, 90, 20, "May", "High latitudes")],
    "tomato": [(30, 40, 45, 30, "April/May", "Mediterranean"), (30, 40, 40, 25, "January", "Arid region"),
               (35, 40, 50, 30, "April/May", "California, USA")],
    "potato": [(30, 35, 50, 30, "April", "Europe"), (25, 30, 45, 30, "May", "Continental climate")],
    "lettuce": [(20, 30, 15, 10, "April", "Mediterranean"), (30, 40, 25, 10, "Nov/Jan", "Mediterranean"),
                (35, 50, 45, 10, "February", "Mediterranean")],
    "winter_wheat": [(30, 140, 40, 30, "November", "Mediterranean"), (20, 60, 70, 30, "December", "California, USA")],
    "maize_grain": [(30, 40, 50, 30, "April", "Spain (spring, summer); California")],
    "apples": [(20, 70, 90, 30, "March", "Deciduous orchard, high latitudes"),
               (20, 70, 120, 60, "March", "Deciduous orchard, low latitudes")],
    "stone_fruit": [(20, 70, 90, 30, "March", "Deciduous orchard, high latitudes"),
                    (20, 70, 120, 60, "March", "Deciduous orchard, low latitudes")],
    "citrus_70": [(60, 90, 120, 95, "January", "Mediterranean")],
}
for _base in ("apples", "stone_fruit"):
    for _variant in ("_no_frost", "_cover", "_cover_no_frost"):
        STAGES[_base + _variant] = STAGES[_base]
STAGES["citrus_50"] = STAGES["citrus_20"] = STAGES["citrus_70"]

ALIASES: dict[str, str] = {
    "olive": "olives", "olivo": "olives", "olivi": "olives", "oliveto": "olives", "uliveto": "olives",
    "ulivo": "olives", "ulivi": "olives", "olive grove": "olives",
    "vite": "grapes_wine", "vigna": "grapes_wine", "vigneto": "grapes_wine", "grapevine": "grapes_wine",
    "vineyard": "grapes_wine", "wine grapes": "grapes_wine", "uva da vino": "grapes_wine",
    "table grapes": "grapes_table", "uva da tavola": "grapes_table",
    "pomodoro": "tomato", "pomodori": "tomato", "tomatoes": "tomato", "patata": "potato", "patate": "potato",
    "potatoes": "potato", "lattuga": "lettuce", "insalata": "lettuce", "zucchina": "zucchini", "zucchine": "zucchini",
    "courgette": "zucchini", "squash": "zucchini", "melanzana": "eggplant", "melanzane": "eggplant",
    "aubergine": "eggplant", "peperone": "sweet_peppers", "peperoni": "sweet_peppers", "pepper": "sweet_peppers",
    "peppers": "sweet_peppers", "cetriolo": "cucumber", "cetrioli": "cucumber", "zucca": "pumpkin",
    "melone": "sweet_melons", "melon": "sweet_melons", "anguria": "watermelon", "cocomero": "watermelon",
    "carota": "carrots", "carote": "carrots", "carrot": "carrots", "cavolo": "cabbage", "cavolfiore": "cauliflower",
    "sedano": "celery", "aglio": "garlic", "cipolla": "onions_dry", "cipolle": "onions_dry", "onion": "onions_dry",
    "onions": "onions_dry", "spinaci": "spinach", "fagiolini": "beans_green", "green beans": "beans_green",
    "fagioli": "beans_dry", "dry beans": "beans_dry", "ceci": "chick_pea", "chickpea": "chick_pea",
    "chickpeas": "chick_pea", "piselli": "peas_fresh", "peas": "peas_fresh", "carciofo": "artichokes",
    "carciofi": "artichokes", "artichoke": "artichokes", "asparagi": "asparagus", "fragola": "strawberries",
    "fragole": "strawberries", "strawberry": "strawberries", "girasole": "sunflower", "orzo": "barley",
    "grano": "winter_wheat", "frumento": "winter_wheat", "wheat": "winter_wheat", "mais": "maize_grain",
    "granturco": "maize_grain", "maize": "maize_grain", "corn": "maize_grain", "mais dolce": "maize_sweet",
    "sweet corn": "maize_sweet", "erba medica": "alfalfa_hay", "alfalfa": "alfalfa_hay", "lucerne": "alfalfa_hay",
    "piccoli frutti": "berries", "mandorlo": "almonds", "almond": "almonds", "melo": "apples", "apple": "apples",
    "pero": "apples", "pear": "apples", "pears": "apples", "ciliegio": "apples", "cherry": "apples",
    "cherries": "apples", "pesco": "stone_fruit", "peach": "stone_fruit", "peaches": "stone_fruit",
    "albicocco": "stone_fruit", "apricot": "stone_fruit", "apricots": "stone_fruit", "susino": "stone_fruit",
    "plum": "stone_fruit", "plums": "stone_fruit", "agrumi": "citrus_70", "citrus": "citrus_70",
    "arancio": "citrus_70", "limone": "citrus_70", "lemon": "citrus_70", "orange": "citrus_70",
    "actinidia": "kiwi", "kiwifruit": "kiwi", "pistacchio": "pistachios", "pistachio": "pistachios",
    "noce": "walnut", "noci": "walnut", "walnuts": "walnut", "barbabietola da zucchero": "sugar_beet",
    "beet": "sugar_beet", "avocado": "avocado", "broccolo": "broccoli", "broccoli": "broccoli",
}


def crop_key(name: str) -> str:
    """The table key of a crop name (English / Italian / key); AgricultureError listing the keys when unknown."""
    text = re.sub(r"\s+", " ", str(name or "").strip().lower().replace("-", " "))
    if text.replace(" ", "_") in KC:
        return text.replace(" ", "_")
    if text in ALIASES:
        return ALIASES[text]
    raise AgricultureError(f"crop {name!r} is not in the FAO-56 tables bundled here; known: {', '.join(sorted(KC))}. "
                           "Ask the user for the Kc values of their source (or use the nearest crop, saying so)")


def crop_info(name: str) -> dict:
    key = crop_key(name)
    label, kc_ini, kc_mid, kc_end, height = KC[key]
    zr_min, zr_max, p = ROOTS[key]
    return {"crop": key, "label": label, "kc_ini": kc_ini, "kc_mid": kc_mid, "kc_end": kc_end,
            "max_height_m": height, "root_depth_m": [zr_min, zr_max], "depletion_fraction_p": p,
            "stages": [{"init": a, "dev": b, "mid": c, "late": d, "total": a + b + c + d, "planting": month,
                        "region": region} for a, b, c, d, month, region in STAGES.get(key, [])],
            "sources": [SOURCE_KC, SOURCE_ROOTS] + ([SOURCE_STAGES] if key in STAGES else []),
            "note": "Kc mid / end are for a sub-humid climate (RHmin 45 %, u2 2 m/s): adjust them with the "
                    "local RHmin and wind (FAO-56 eq. 62)"}


def adjust_for_climate(kc: float, u2: float, rh_min: float, height_m: float) -> float:
    """FAO-56 eq. 62 (Kc mid; eq. 65 for Kc end >= 0.45): Kc + [0.04 (u2 - 2) - 0.004 (RHmin - 45)] (h / 3)^0.3."""
    u2 = min(max(u2, 1.0), 6.0)                 # validity range of the equation
    rh_min = min(max(rh_min, 20.0), 80.0)
    height_m = min(max(height_m, 0.1), 10.0)
    return kc + (0.04 * (u2 - 2) - 0.004 * (rh_min - 45)) * (height_m / 3) ** 0.3


def stage_lengths(key: str, lengths: list[int] | None = None, row: int = 0) -> tuple[list[int], str]:
    """The four stage lengths: the user's, else the Table 11 row (index row)."""
    if lengths:
        if len(lengths) != 4 or any(int(v) < 0 for v in lengths):
            raise AgricultureError("stage lengths: four numbers of days [initial, development, mid, late]")
        return [int(v) for v in lengths], "stage lengths given by the user"
    rows = STAGES.get(key)
    if not rows:
        raise AgricultureError(f"no FAO-56 Table 11 stage lengths bundled for {key}: ask the user for the four stage "
                               "lengths (days) or the dates of the stages")
    a, b, c, d, month, region = rows[min(max(row, 0), len(rows) - 1)]
    return [a, b, c, d], f"stage lengths from {SOURCE_STAGES}: {region}, planting {month}"


def kc_on(day: date, start: date, lengths: list[int], kc_ini: float, kc_mid: float, kc_end: float) -> tuple[float, str]:
    """Kc of a day of the season (eq. 66 linear interpolation in development and late stages)."""
    n = (day - start).days
    init, dev, mid, late = lengths
    if n < 0:
        return 0.0, "before the season"
    if n < init:
        return kc_ini, "initial"
    if n < init + dev:
        return kc_ini + (n - init) / max(dev, 1) * (kc_mid - kc_ini), "development"
    if n < init + dev + mid:
        return kc_mid, "mid-season"
    if n < init + dev + mid + late:
        return kc_mid + (n - init - dev - mid) / max(late, 1) * (kc_end - kc_mid), "late season"
    return kc_end, "after the season"


def kc_curve(name: str, start: str, lengths: list[int] | None = None, table_row: int = 0, u2: float | None = None,
             rh_min: float | None = None, days: list[str] | None = None) -> dict:
    """The Kc of the given days (or of the whole season, weekly) with its stage; climate-adjusted when u2 / RHmin."""
    info = crop_info(name)
    key = info["crop"]
    stage, note = stage_lengths(key, lengths, table_row)
    kc_mid, kc_end = info["kc_mid"], info["kc_end"]
    notes = [f"{SOURCE_KC}: {info['label']}", note]
    if u2 is not None and rh_min is not None:
        kc_mid = adjust_for_climate(kc_mid, u2, rh_min, info["max_height_m"])
        if kc_end >= 0.45:
            kc_end = adjust_for_climate(kc_end, u2, rh_min, info["max_height_m"])
        notes.append(f"Kc mid / end adjusted for u2 {u2} m/s and RHmin {rh_min} % (FAO-56 eq. 62 / 65)")
    begin = date.fromisoformat(str(start)[:10])
    if days:
        targets = [date.fromisoformat(str(d)[:10]) for d in days]
    else:
        targets = [begin + timedelta(days=i) for i in range(0, sum(stage) + 1, 7)]
    rows = []
    for day in targets:
        kc, phase = kc_on(day, begin, stage, info["kc_ini"], kc_mid, kc_end)
        rows.append({"date": day.isoformat(), "kc": round(kc, 3), "stage": phase})
    return {"crop": key, "label": info["label"], "stage_lengths_days": stage, "kc_ini": info["kc_ini"],
            "kc_mid": round(kc_mid, 3), "kc_end": round(kc_end, 3), "season_end": (begin + timedelta(
                days=sum(stage))).isoformat(), "kc": rows, "notes": notes}


def adjusted_p(p_table: float, etc_mm_day: float) -> float:
    """Table 22 footnote: p = p_table + 0.04 (5 - ETc), limited to 0.1-0.8."""
    return min(max(p_table + 0.04 * (5 - etc_mm_day), 0.1), 0.8)
