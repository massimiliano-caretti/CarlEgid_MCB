"""
Food safety from official sources: safe minimum internal cooking temperatures, refrigerator / freezer storage times,
and the home-preserving check with the botulism rules.

Sources (cited in every answer):
  USDA FSIS / FoodSafety.gov   Safe Minimum Internal Temperature Chart; Cold Food Storage Chart; the 2-hour rule
  USDA / NCHFP                 Complete Guide to Home Canning (2015 revision) and the National Center for Home Food
                               Preservation: pH 4.6, acidification of tomatoes, pressure for altitude, methods not
                               recommended
  ISS (Istituto Superiore di Sanità, Centro Nazionale di Riferimento per il Botulismo): Linee guida per la corretta
                               preparazione delle conserve alimentari in ambito domestico

Botulism rules applied by preserve_check():
  - Clostridium botulinum spores survive boiling; in a closed jar without air, a pH above 4.6 and a high water
    activity they can grow and make the toxin. LOW-ACID foods (vegetables, legumes, mushrooms, meat, fish, mixed
    sauces) are made safe only by PRESSURE canning (116-121 °C) with a tested process, by acidifying them to
    pH <= 4.6 with a tested recipe (pickles), or by keeping them in the freezer / briefly in the refrigerator.
  - Tomatoes and figs sit around pH 4.6: acid is ALWAYS added (bottled lemon juice or citric acid per jar).
  - Never safe, refused whatever the food: oven canning, open-kettle / inverting hot jars, the dishwasher or the
    microwave as a "sterilizer", aspirin as a preservative; raw garlic, herbs or vegetables under oil at room
    temperature; low-acid foods in a boiling-water bath; products with no tested home process (purées of pumpkin /
    squash, dairy, flour- or starch-thickened sauces, eggs at room temperature).
The check computes the verdict; it never gives a processing TIME it does not have (those come from the tested
recipe's table for the jar size), only the altitude adjustments, which are general rules.
"""

from __future__ import annotations

import re
import unicodedata

from engine.domains.everyday.cooking import CookingError

FSIS = "USDA FSIS / FoodSafety.gov, Safe Minimum Internal Temperature Chart"
STORAGE = "USDA FoodSafety.gov, Cold Food Storage Chart"
NCHFP = "USDA Complete Guide to Home Canning (2015) / National Center for Home Food Preservation (nchfp.uga.edu)"
ISS = ("ISS - Centro Nazionale di Riferimento per il Botulismo, Linee guida per la corretta preparazione delle "
       "conserve alimentari in ambito domestico")

SAFE_PH = 4.6

# (key, pattern of the food, °C, °F, note)
COOK_TEMPERATURES: list[tuple[str, str, float, float, str]] = [
    ("poultry", r"chicken|turkey|duck|goose|poultry|pollo|tacchino|anatra|oca|faraona|quail|quaglia", 74, 165,
     "whole, pieces and ground poultry; stuffing too"),
    ("ground meat", r"ground|minced|mince|burger|hamburger|macinat\w*|polpett\w*|salsicc\w*|sausages?|meatballs?|"
                    r"meatloaf|polpettone", 71, 160, "ground beef, pork, veal, lamb and fresh sausages"),
    ("fish", r"fish|salmon|tuna|cod|pesce|salmone|tonno|merluzzo|shellfish|frutti di mare|seafood|gamber\w*|"
             r"shrimps?|prawns?", 63, 145, "or until the flesh is opaque and separates with a fork"),
    ("egg dishes", r"eggs?|uov[ao]|frittata|quiche|egg dish", 71, 160,
     "egg dishes; eggs cooked until yolk and white are firm"),
    ("leftovers", r"leftovers?|avanzi|casserole|reheat\w*|riscald\w*", 74, 165, "reheated leftovers and casseroles"),
    ("ham", r"\bham\b|prosciutto cotto", 63, 145, "fresh (raw) ham, 3 minutes rest; precooked ham reheated: 60 °C"),
    ("whole cuts", r"beef|steak|roast|pork|veal|lamb|chops?|manzo|bistecca|arrosto|maiale|vitello|agnello|"
                   r"braciol\w*|filetto|lonza", 63, 145, "steaks, roasts and chops, then 3 minutes of rest"),
]

# (key, pattern, refrigerator days, freezer months, note); freezer times are for quality: frozen food stays safe
STORAGE_TIMES: list[tuple[str, str, str, str, str]] = [
    ("garlic or herbs in oil (homemade)", r"(garlic|herbs?|aglio|erbe|basilico|peperoncino) (in|sott['’ ]?)\s*oli",
     "4 days", "months (frozen)", "never at room temperature: botulism risk"),
    ("raw ground meat and poultry", r"ground|minced|macinat\w*|hamburger|burger", "1-2 days", "3-4 months", ""),
    ("raw poultry", r"chicken|turkey|pollo|tacchino|poultry|duck|anatra", "1-2 days", "9-12 months", ""),
    ("fresh sausage (raw)", r"sausages?|salsicc\w*", "1-2 days", "1-2 months", ""),
    ("raw fish", r"fish|pesce|salmone|salmon|tonno|tuna|merluzzo|cod|orata|branzino", "1-2 days",
     "2-3 months (fatty) / 6-8 months (lean)", ""),
    ("raw shellfish", r"shrimps?|prawns?|gamber\w*|cozze|mussels|vongole|clams|scallops?|capesante", "1-2 days",
     "3-6 months", ""),
    ("raw steaks, chops, roasts", r"steak|roast|chops?|bistecca|arrosto|braciol\w*|beef|manzo|pork|maiale|veal|"
                                  r"vitello|lamb|agnello", "3-5 days", "4-12 months", ""),
    ("bacon", r"bacon|pancetta", "7 days", "1 month", ""),
    ("cooked ham", r"ham|prosciutto cotto", "3-5 days (sliced) / 7 days (whole)", "1-2 months", ""),
    ("deli meat (opened)", r"deli|lunch meat|affettat\w*|salumi|mortadella", "3-5 days", "1-2 months", ""),
    ("cooked rice", r"rice|riso", "3-4 days (USDA) / 1 day (UK NHS)", "1-2 months",
     "cool within 1 hour (Bacillus cereus): the stricter value is safer"),
    ("soups and stews", r"soups?|stews?|zupp\w*|minestr\w*|brodo|stufat\w*|spezzatino", "3-4 days", "2-3 months", ""),
    ("cooked leftovers", r"leftovers?|avanzi|cooked|cott[oaie]|lasagn\w*|pasta|pizza|casserole", "3-4 days",
     "2-6 months", "reheat to 74 °C (165 °F)"),
    ("raw eggs in shell", r"eggs?|uov[ao]", "3-5 weeks", "do not freeze in shell (beaten: 12 months)",
     "hard-cooked eggs: 1 week"),
    ("milk (opened)", r"milk|latte", "7 days", "3 months", ""),
    ("soft cheese", r"ricotta|mozzarella|mascarpone|stracchino|soft cheese|burrata|crescenza|feta", "1 week",
     "6 months", ""),
    ("hard cheese (opened)", r"parmigiano|parmesan|grana|pecorino|cheddar|hard cheese|emmental\w*", "3-4 weeks",
     "6 months", ""),
    ("yogurt", r"yogh?urt", "1-2 weeks", "1-2 months", ""),
    ("mayonnaise (opened)", r"mayonnaise|maionese", "2 months", "do not freeze", ""),
]

GENERAL_RULES = [
    "Refrigerator at 4 °C (40 °F) or below; freezer at -18 °C (0 °F).",
    "Danger zone 4-60 °C (40-140 °F): perishable food out of the fridge at most 2 hours, 1 hour above 32 °C (90 °F).",
    "Cool leftovers quickly (shallow containers) and refrigerate within 2 hours; reheat to 74 °C (165 °F).",
    "Thaw in the refrigerator, in cold water changed every 30 minutes, or in the microwave and cook at once.",
    "Use a food thermometer in the thickest part, away from bone; colour is not a reliable sign.",
]

# --------------------------------------------------------------------------- #
# Home preserving
# --------------------------------------------------------------------------- #

METHODS = {
    "water_bath": r"water[- ]?bath|boiling water|bagnomaria|bollitura|pastorizza\w*|steriliz\w* (?:in|a) bagnomaria",
    "pressure": r"pressure|autoclave|pentola a pressione|sterilizzatore a pressione",
    "oven": r"oven|forno",
    "open_kettle": r"open[- ]kettle|invert\w*|upside[- ]down|capovol\w*|sottosopra|a testa in giu",
    "dishwasher": r"dishwasher|lavastoviglie",
    "microwave": r"microwave|microonde",
    "aspirin": r"aspirin\w*",
    "oil": r"\boil\b|olio|sott['’ ]?olio",
    "vinegar": r"vinegar|aceto|sott['’ ]?aceto|pickl\w*",
    "fermentation": r"ferment\w*|lacto|crauti|sauerkraut|kimchi",
    "sugar": r"jam|jelly|marmalade|marmellat\w*|confettur\w*|gelatin\w* di frutta|preserves",
    "freezing": r"freez\w*|frozen|congela\w*|surgela\w*",
    "refrigeration": r"fridge|refrigerat\w*|frigo\w*",
    "drying": r"dry\w*|dehydrat\w*|essicca\w*",
}
ALWAYS_UNSAFE = {
    "oven": "oven canning: dry heat does not heat the jar contents reliably and jars can burst",
    "open_kettle": "open-kettle / inverting hot jars: no heat treatment of the sealed jar, the seal is not reliable",
    "dishwasher": "the dishwasher never reaches a sterilising or processing temperature",
    "microwave": "microwave 'canning': uneven heating, no tested process, jars can burst",
    "aspirin": "aspirin is not a preservative and does not replace heat processing",
}

HIGH_ACID = (r"apples?|mele|mela|pears?|pere|apricots?|albicocch\w*|peach\w*|pesch[ae]|plums?|prugn\w*|susin\w*|"
             r"cherr\w*|cilieg\w*|berr\w*|fragol\w*|strawberr\w*|lampon\w*|raspberr\w*|mirtill\w*|blueberr\w*|"
             r"more|blackberr\w*|ribes|currants?|grapes?|uva|citrus|oranges?|aranc\w*|lemons?|limon\w*|"
             r"rhubarb|rabarbaro|quince|mel[ae] cotogn\w*|cotognat\w*|fruit|frutta|kiwi|pineapple|ananas|"
             r"sauerkraut|crauti|pickles?|cetriolini|giardiniera|vinegar|aceto")
BORDERLINE = r"tomato\w*|pomodor\w*|passata|pelati|figs?|fich[io]|asian pears?|nashi"
LOW_ACID = (r"vegetables?|verdur\w*|ortaggi|beans?|fagiol\w*|green beans|fagiolini|carrots?|carot\w*|peppers?|"
            r"peperon\w*|zucchin\w*|courgettes?|aubergines?|eggplants?|melanzan\w*|mushrooms?|fungh\w*|porcini|"
            r"artichokes?|carciof\w*|asparag\w*|corn|mais|peas|piselli|potato\w*|patat\w*|pumpkin|squash|zucca|"
            r"garlic|aglio|onions?|cipoll\w*|olives?|olive|legum\w*|chickpeas?|ceci|lentil\w*|lenticchie|"
            r"spinach|spinaci|cabbage|cavol\w*|broccol\w*|beets?|barbabietol\w*|meat|carne|ragu|chicken|pollo|"
            r"fish|pesce|tonno|tuna|salmon|salmone|sardin\w*|acciugh\w*|anchov\w*|soup|zupp\w*|brodo|stock|"
            r"sugo con|sauce with|pesto|truffles?|tartufo|capers?|capperi")
# Herbs: low-acid, but a few leaves in a tested tomato or fruit recipe are part of that recipe
HERBS = r"herbs?|erbe|basil\w*|oregano|rosmarino|rosemary|thyme|timo|salvia|sage|alloro|bay lea\w*|prezzemolo|parsley"
NO_HOME_PROCESS = (r"pur[eè]e of (?:pumpkin|squash)|(?:pumpkin|squash|zucca) (?:butter|pur[eè]e|puree|purea|"
                   r"crema|marmellat\w*|confettur\w*|jam)|crema di zucca|purea di zucca|milk|latte|cheese|formagg\w*|"
                   r"butter|burro|cream|panna|eggs?|uov[ao]|flour[- ]thickened|thickened with (?:flour|starch)|"
                   r"addensat\w* con (?:farina|amido)|pesto|lard|strutto")


def _fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", str(text or "").lower()) if not unicodedata.combining(c))


def _has(pattern: str, text: str) -> str:
    match = re.search(rf"(?<!\w)(?:{pattern})(?!\w)", text)
    return match.group(0) if match else ""


def cook_temperature(food: str) -> dict:
    text = _fold(food)
    for key, pattern, celsius, fahrenheit, note in COOK_TEMPERATURES:
        if _has(pattern, text):
            return {"food": food, "category": key, "celsius": celsius, "fahrenheit": fahrenheit, "note": note,
                    "text": f"{key}: at least {celsius:g} °C ({fahrenheit:g} °F) inside, {note}", "source": FSIS}
    raise CookingError(f"no official minimum temperature for {food!r} in the chart (poultry, ground meat, whole cuts, "
                       "ham, fish, egg dishes, leftovers)")


def storage_time(food: str) -> dict:
    text = _fold(food)
    for key, pattern, fridge, freezer, note in STORAGE_TIMES:
        if _has(pattern, text):
            return {"food": food, "category": key, "refrigerator": fridge, "freezer": freezer, "note": note,
                    "text": f"{key}: refrigerator (4 °C) {fridge}; freezer (-18 °C) {freezer}"
                            + (f"; {note}" if note else ""),
                    "source": STORAGE + (" / UK NHS" if "NHS" in fridge else "")}
    raise CookingError(f"{food!r} is not in the storage chart: when in doubt, throw it out")


def acid_for_tomatoes(jar_ml: float) -> dict:
    """Acid to add to tomatoes for a jar (USDA: 1 tbsp bottled lemon juice or 1/4 tsp citric acid per pint)."""
    if jar_ml <= 0:
        raise CookingError("the jar volume must be positive")
    pints = jar_ml / 473.176473
    return {"jar_ml": jar_ml, "lemon_juice_ml": round(14.787 * pints, 1), "citric_acid_tsp": round(0.25 * pints, 2),
            "text": f"per jar of {jar_ml:g} ml: {14.787 * pints:.0f} ml bottled lemon juice or {0.25 * pints:.2f} tsp "
                    "citric acid (bottled, not fresh, lemon juice: its acidity is standard)"}


def water_bath_altitude_minutes(altitude_m: float) -> int:
    """Minutes added to a boiling-water process time for the altitude (USDA general table)."""
    feet = float(altitude_m or 0) / 0.3048
    for limit, extra in ((1000, 0), (3000, 5), (6000, 10), (8000, 15), (10000, 20)):
        if feet <= limit:
            return extra
    raise CookingError("above 3000 m (10 000 ft) there is no general rule: use a recipe tested for that altitude")


def pressure_for_altitude(altitude_m: float) -> dict:
    """Pressure of the canner at this altitude (USDA: weighted gauge 10 / 15 psi, dial gauge 11-14 psi)."""
    feet = float(altitude_m or 0) / 0.3048
    weighted = 10 if feet <= 1000 else 15
    dial = next((psi for limit, psi in ((2000, 11), (4000, 12), (6000, 13), (8000, 14), (10000, 15)) if feet <= limit),
                None)
    return {"weighted_gauge_psi": weighted, "dial_gauge_psi": dial,
            "text": f"weighted gauge {weighted} psi; dial gauge {dial} psi" if dial else
                    f"weighted gauge {weighted} psi; dial gauge: no general value above 3000 m"}


def preserve_check(food: str, method: str, ph: float | None = None, acid_added: bool = False,
                   altitude_m: float = 0, jar_ml: float = 0, tested_recipe: bool = False) -> dict:
    """
    The verdict for preserving `food` with `method`: SAFE (with conditions), ACID REQUIRED, or UNSAFE (refused: no
    procedure is given, the safe alternatives are).
    """
    text, how = _fold(food), _fold(method)
    methods = [key for key, pattern in METHODS.items() if _has(pattern, how)]
    if not methods:
        raise CookingError("method not recognised: water_bath, pressure, oil, vinegar, fermentation, sugar (jam), "
                           "freezing, refrigeration, drying (oven / open-kettle / inverting / dishwasher / microwave "
                           "are refused)")
    out = {"food": food, "method": method, "methods": methods, "conditions": [], "alternatives": [],
           "sources": [NCHFP, ISS]}

    def unsafe(reason: str) -> dict:
        out.update(verdict="UNSAFE - REFUSED", reason=reason,
                   alternatives=["pressure canning with a tested recipe (low-acid foods)",
                                 "acidify to pH <= 4.6 with a tested pickling recipe",
                                 "freeze it", "keep it in the refrigerator and eat it within a few days"],
                   text=f"UNSAFE - REFUSED: {reason}. CarlEgid gives no procedure for this method (botulism risk); "
                        "safe alternatives: pressure canning with a tested recipe, a tested pickle (pH <= 4.6), "
                        "freezing or the refrigerator.")
        return out

    for key in methods:
        if key in ALWAYS_UNSAFE:
            return unsafe(ALWAYS_UNSAFE[key])
    if "freezing" in methods:
        out.update(verdict="SAFE", reason="freezing at -18 °C stops the growth of C. botulinum and spoilage organisms",
                   text="SAFE: freezing at -18 °C (quality limits apply).")
        return out
    measured_ok = ph is not None and float(ph) <= SAFE_PH
    low = _has(LOW_ACID, text)
    herb = _has(HERBS, text)
    border = _has(BORDERLINE, text)
    high = _has(HIGH_ACID, text)
    no_process = _has(NO_HOME_PROCESS, text)
    if "refrigeration" in methods:
        if "oil" in methods:
            out["conditions"].append("garlic / herbs / vegetables in oil: refrigerator at 4 °C, eat within 4 days")
        out.update(verdict="SAFE", reason="short storage in the refrigerator at 4 °C or below",
                   text="SAFE in the refrigerator (4 °C) for a short time: " + "; ".join(out["conditions"] or
                                                                                          ["see the storage chart"]))
        return out
    if no_process and ("water_bath" in methods or "pressure" in methods or "oil" in methods):
        return unsafe(f"there is no tested safe home canning process for {no_process}")
    if "oil" in methods:
        if herb and not low and not (high or border):
            return unsafe(f"{herb} under oil at room temperature is where botulism grows: keep it in the refrigerator "
                          "(4 days) or freeze it")
        if not (measured_ok or acid_added):
            return unsafe("raw or blanched low-acid food under oil at room temperature (no air, pH above 4.6) is "
                          "where botulism grows")
        out["conditions"] += ["the vegetables are first acidified (cooked in vinegar / vinegar and water as the tested "
                              "recipe says) to pH <= 4.6 MEASURED in the product (pH meter; strips are approximate)",
                              "oil only covers; it does not preserve", "store in a cool place, refrigerate after "
                              "opening; discard any swollen lid, gas, bad smell or cloudy oil without tasting"]
        out["sources"] = [ISS, NCHFP]
        out.update(verdict="SAFE WITH CONDITIONS", reason="acidified to pH <= 4.6 before covering with oil",
                   text="SAFE WITH CONDITIONS: " + "; ".join(out["conditions"]))
        return out
    if "pressure" in methods:
        pressure = pressure_for_altitude(altitude_m)
        out["conditions"] += [f"a tested recipe for this food and jar size (time from its table); {pressure['text']} "
                              f"at {altitude_m:g} m", "a dial gauge is tested every year",
                              "vent the canner 10 minutes before pressurising"]
        out.update(verdict="SAFE WITH CONDITIONS", reason="pressure canning reaches 116-121 °C",
                   pressure=pressure, text="SAFE WITH CONDITIONS (pressure canning): " + "; ".join(out["conditions"]))
        return out
    if "vinegar" in methods or "fermentation" in methods:
        if low and not (tested_recipe or measured_ok):
            out["conditions"].append("only with a TESTED recipe (vinegar of at least 5 % acidity, the ratio of "
                                     "vinegar to water and vegetables never reduced) or a measured pH <= 4.6")
        else:
            out["conditions"].append("vinegar of at least 5 % acidity in the ratio of the tested recipe")
        if "fermentation" in methods:
            out["conditions"].append("salt by weight as the tested recipe says (sauerkraut ~2-2.5 %), the vegetables "
                                     "kept under the brine; finished ferments in the refrigerator or water-bath "
                                     "processed")
        extra = water_bath_altitude_minutes(altitude_m)
        out["conditions"].append(f"water-bath processing as the recipe says, +{extra} min at {altitude_m:g} m")
        out.update(verdict="SAFE WITH CONDITIONS", reason="acidified to pH <= 4.6",
                   text="SAFE WITH CONDITIONS (pickle / ferment): " + "; ".join(out["conditions"]))
        return out
    if "water_bath" in methods or "sugar" in methods:
        if low and not measured_ok:
            return unsafe(f"{low} is a low-acid food (pH above 4.6): a boiling-water bath (100 °C) does not destroy "
                          "botulinum spores")
        if border and not (acid_added or measured_ok):
            acid = acid_for_tomatoes(jar_ml or 500)
            out.update(verdict="ACID REQUIRED", reason=f"{border} can be above pH 4.6: acid is always added",
                       acid=acid, conditions=[acid["text"], "then the tested process time"],
                       text=f"ACID REQUIRED: {border} is borderline (pH around 4.6): {acid['text']}; then a tested "
                            "recipe and process time.")
            return out
        if herb and (high or border):
            out["conditions"].append(f"{herb}: only the amount the tested recipe allows")
        elif herb and not measured_ok:
            return unsafe(f"{herb} is a low-acid food: a boiling-water bath does not destroy botulinum spores")
        if not (high or border or measured_ok):
            out.update(verdict="UNKNOWN - TESTED RECIPE ONLY", reason="the acidity of this food is not known here",
                       text="Not known: water-bath canning only with a tested recipe for exactly this food, or a "
                            "measured pH <= 4.6; otherwise freeze it.")
            return out
        extra = water_bath_altitude_minutes(altitude_m)
        out["conditions"] += ["a tested recipe (process time from its table for the jar size)",
                              f"+{extra} min for the altitude ({altitude_m:g} m)" if extra else "altitude below 300 m: "
                              "no extra time", "jars sterilised 10 min in boiling water when the process is shorter "
                              "than 10 minutes", "check every lid is sealed after 12-24 h; refrigerate the ones that "
                              "are not"]
        if border:
            out["conditions"].insert(0, acid_for_tomatoes(jar_ml or 500)["text"])
        out.update(verdict="SAFE WITH CONDITIONS", reason="high-acid (pH <= 4.6) food in a boiling-water bath",
                   text="SAFE WITH CONDITIONS (boiling-water bath): " + "; ".join(out["conditions"]))
        return out
    if "drying" in methods:
        out.update(verdict="SAFE WITH CONDITIONS", reason="dried to a low water activity",
                   conditions=["dried until brittle / leathery as the tested guide says; stored airtight, dry and "
                               "cool; meat jerky heated to 71 °C (74 °C poultry) before drying"],
                   text="SAFE WITH CONDITIONS (drying): dried completely, stored airtight; jerky heated to 71 °C "
                        "(poultry 74 °C) first.")
        return out
    raise CookingError("method not recognised")
