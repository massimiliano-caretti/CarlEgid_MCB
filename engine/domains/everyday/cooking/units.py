"""
Quantities of recipes: parsing ("1 1/2 cups flour", "200 g di farina", "½ tsp salt", "2-3 uova", "sale q.b."), unit
conversion and scaling.

Units have a kind (mass: base gram; volume: base millilitre; count: pieces) and a factor to the base unit. Volume and
mass convert into each other only through the density of the ingredient (g/ml): the table below holds typical values
for common baking and cooking ingredients (King Arthur Baking ingredient weight chart and USDA FoodData Central
portion weights, rounded); they are approximate — weighing is exact — and the result always says which density was
used. Cups: US customary 236.588 ml by default; metric 250 ml (Australia, Canada, NZ), imperial 284.131 ml, Japanese
200 ml on request.

Scaling multiplies every quantity; pieces that do not split (eggs) are rounded to the half and flagged. Times, pan
sizes and oven temperatures do not scale linearly: the notes say so instead of computing them.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from engine.domains.everyday.cooking import CookingError

MASS, VOLUME, COUNT = "mass", "volume", "count"

CUPS = {"us": 236.5882365, "metric": 250.0, "imperial": 284.130625, "jp": 200.0}

# canonical unit -> (kind, factor to the base unit); cup factors are set per call (CUPS)
UNITS: dict[str, tuple[str, float]] = {
    "mg": (MASS, 0.001), "g": (MASS, 1.0), "kg": (MASS, 1000.0), "oz": (MASS, 28.349523125), "lb": (MASS, 453.59237),
    "ml": (VOLUME, 1.0), "cl": (VOLUME, 10.0), "dl": (VOLUME, 100.0), "l": (VOLUME, 1000.0),
    "tsp": (VOLUME, 4.92892159375), "tbsp": (VOLUME, 14.78676478125), "cup": (VOLUME, CUPS["us"]),
    "fl oz": (VOLUME, 29.5735295625), "pint": (VOLUME, 473.176473), "quart": (VOLUME, 946.352946),
    "gallon": (VOLUME, 3785.411784), "pinch": (VOLUME, 0.31), "piece": (COUNT, 1.0),
}

# written form -> canonical unit (lower case; longest first when matching)
ALIASES: dict[str, str] = {
    "mg": "mg", "milligram": "mg", "milligrams": "mg", "milligrammi": "mg",
    "g": "g", "gr": "g", "grs": "g", "gram": "g", "grams": "g", "gramme": "g", "grammes": "g", "grammo": "g",
    "grammi": "g", "kg": "kg", "kgs": "kg", "kilo": "kg", "kilos": "kg", "chilo": "kg",              # never "chili" (2 chili peppers: 2 kg)
    "kilogram": "kg", "kilograms": "kg", "chilogrammo": "kg", "chilogrammi": "kg",
    "oz": "oz", "ounce": "oz", "ounces": "oz", "oncia": "oz", "once": "oz",
    "lb": "lb", "lbs": "lb", "pound": "lb", "pounds": "lb", "libbra": "lb", "libbre": "lb",
    "ml": "ml", "millilitre": "ml", "millilitres": "ml", "milliliter": "ml", "milliliters": "ml", "millilitro": "ml",
    "millilitri": "ml", "cl": "cl", "centilitre": "cl", "centilitri": "cl", "dl": "dl", "decilitre": "dl",
    "decilitri": "dl", "l": "l", "lt": "l", "litre": "l", "litres": "l", "liter": "l", "liters": "l", "litro": "l",
    "litri": "l",
    "tsp": "tsp", "t": "tsp", "teaspoon": "tsp", "teaspoons": "tsp", "cucchiaino": "tsp", "cucchiaini": "tsp",
    "tbsp": "tbsp", "tbs": "tbsp", "tbl": "tbsp", "tablespoon": "tbsp", "tablespoons": "tbsp", "cucchiaio": "tbsp",
    "cucchiai": "tbsp", "cup": "cup", "cups": "cup", "c": "cup", "tazza": "cup", "tazze": "cup",
    "fl oz": "fl oz", "fl. oz": "fl oz", "fl. oz.": "fl oz", "fluid ounce": "fl oz", "fluid ounces": "fl oz",
    "pint": "pint", "pints": "pint", "pt": "pint", "quart": "quart", "quarts": "quart", "qt": "quart",
    "gallon": "gallon", "gallons": "gallon", "gal": "gallon",
    "pinch": "pinch", "pinches": "pinch", "pizzico": "pinch", "pizzichi": "pinch",
    "piece": "piece", "pieces": "piece", "pc": "piece", "pcs": "piece", "pz": "piece", "pezzo": "piece",
    "pezzi": "piece", "clove": "piece", "cloves": "piece", "spicchio": "piece", "spicchi": "piece",
}

# words that mean "no quantity"
TO_TASTE = re.compile(r"(?<!\w)(q\.?\s?b\.?(?!\w)|(?:quanto basta|a piacere|to taste|as needed|as required|optional|"
                      r"facoltativo)\b)", re.IGNORECASE)

# ingredient -> density in g/ml (approximate, see the module docstring); longest names are matched first
DENSITIES: dict[str, float] = {
    "water": 1.0, "acqua": 1.0, "milk": 1.03, "latte": 1.03, "cream": 1.01, "panna": 1.01, "yogurt": 1.03,
    "yoghurt": 1.03, "buttermilk": 1.03, "latticello": 1.03,
    "flour": 0.507, "all-purpose flour": 0.507, "plain flour": 0.507, "bread flour": 0.507, "farina": 0.507,
    "farina 00": 0.507, "farina 0": 0.507, "manitoba": 0.507, "whole wheat flour": 0.478, "wholemeal flour": 0.478,
    "farina integrale": 0.478, "almond flour": 0.406, "farina di mandorle": 0.406, "semolina": 0.69, "semola": 0.69,
    "cornmeal": 0.58, "farina di mais": 0.58, "polenta": 0.69, "cornstarch": 0.47, "corn starch": 0.47,
    "cornflour": 0.47, "amido di mais": 0.47, "maizena": 0.47, "potato starch": 0.68, "fecola": 0.68,
    "breadcrumbs": 0.47, "pangrattato": 0.47, "cocoa": 0.36, "cocoa powder": 0.36, "cacao": 0.36,
    "sugar": 0.845, "granulated sugar": 0.845, "caster sugar": 0.845, "zucchero": 0.845, "zucchero semolato": 0.845,
    "brown sugar": 0.90, "zucchero di canna": 0.90, "powdered sugar": 0.478, "icing sugar": 0.478,
    "confectioners sugar": 0.478, "zucchero a velo": 0.478, "honey": 1.42, "miele": 1.42, "maple syrup": 1.32,
    "sciroppo d'acero": 1.32, "butter": 0.959, "burro": 0.959, "oil": 0.92, "olive oil": 0.91, "olio": 0.92,
    "olio extravergine": 0.91, "olio di oliva": 0.91, "vegetable oil": 0.92, "olio di semi": 0.92,
    "salt": 1.22, "table salt": 1.22, "fine salt": 1.22, "sale": 1.22, "sale fino": 1.22,
    "baking powder": 0.81, "lievito per dolci": 0.81, "lievito chimico": 0.81, "baking soda": 1.2,
    "bicarbonato": 1.2, "rice": 0.78, "riso": 0.78, "rolled oats": 0.38, "oats": 0.38, "fiocchi d'avena": 0.38,
    "grated parmesan": 0.42, "parmigiano grattugiato": 0.42, "chocolate chips": 0.72, "gocce di cioccolato": 0.72,
    "peanut butter": 1.14, "burro di arachidi": 1.14, "vinegar": 1.01, "aceto": 1.01, "wine": 0.99, "vino": 0.99,
    "lemon juice": 1.03, "succo di limone": 1.03, "tomato passata": 1.04, "passata di pomodoro": 1.04,
}

# grams of one piece (edible part, typical) for the nutrition of counted ingredients
PIECE_GRAMS: dict[str, float] = {
    "egg": 50.0, "eggs": 50.0, "uovo": 50.0, "uova": 50.0, "egg yolk": 17.0, "tuorlo": 17.0, "tuorli": 17.0,
    "egg white": 33.0, "albume": 33.0, "albumi": 33.0, "garlic clove": 4.0, "garlic": 4.0, "aglio": 4.0,
    "onion": 110.0, "cipolla": 110.0, "cipolle": 110.0, "carrot": 60.0, "carota": 60.0, "carote": 60.0,
    "potato": 170.0, "patata": 170.0, "patate": 170.0, "lemon": 100.0, "limone": 100.0, "apple": 180.0,
    "mela": 180.0, "mele": 180.0, "banana": 120.0, "banane": 120.0, "tomato": 120.0, "pomodoro": 120.0,
    "pomodori": 120.0,
}

UNICODE_FRACTIONS = {"½": 0.5, "⅓": 1 / 3, "⅔": 2 / 3, "¼": 0.25, "¾": 0.75, "⅕": 0.2, "⅖": 0.4, "⅗": 0.6,
                     "⅘": 0.8, "⅙": 1 / 6, "⅚": 5 / 6, "⅛": 0.125, "⅜": 0.375, "⅝": 0.625, "⅞": 0.875}
_FRACTION_CHARS = "".join(UNICODE_FRACTIONS)
NUMBER = (rf"(?:\d+\s+\d+\s*/\s*\d+|\d+\s*/\s*\d+|\d+\s*[{_FRACTION_CHARS}]|[{_FRACTION_CHARS}]|"
          r"\d+(?:[.,]\d+)?)")
QUANTITY = re.compile(rf"^\s*(?P<low>{NUMBER})(?:\s*(?:-|–|to|a|o)\s*(?P<high>{NUMBER}))?\s*", re.IGNORECASE)
_UNIT_WORDS = sorted(ALIASES, key=len, reverse=True)
UNIT = re.compile(r"^(?P<unit>" + "|".join(re.escape(u) for u in _UNIT_WORDS) + r")\.?(?![\w])\s*", re.IGNORECASE)
CONNECTOR = re.compile(r"^(?:of|di|d'|de|del|della|dello|degli|delle)\s*\b", re.IGNORECASE)

GAS_MARKS = {0.25: 110, 0.5: 120, 1: 140, 2: 150, 3: 170, 4: 180, 5: 190, 6: 200, 7: 220, 8: 230, 9: 240, 10: 260}


def parse_number(text: str) -> float:
    """"1 1/2" -> 1.5, "1,5" -> 1.5, "½" -> 0.5, "1½" -> 1.5."""
    value = str(text or "").strip()
    if not value:
        raise CookingError("no number")
    total = 0.0
    for char, fraction in UNICODE_FRACTIONS.items():
        if char in value:
            total += fraction
            value = value.replace(char, "").strip()
    if not value:
        return total
    parts = value.split()
    if len(parts) == 2 and "/" in parts[1]:
        return total + float(parts[0]) + parse_number(parts[1])
    if "/" in value:
        top, bottom = (float(p) for p in value.replace(" ", "").split("/"))
        if bottom == 0:
            raise CookingError(f"bad fraction: {text}")
        return total + top / bottom
    return total + float(value.replace(",", "."))


def unit_of(text: str) -> str:
    """Canonical unit of a written unit ("" when unknown)."""
    key = " ".join(str(text or "").lower().replace(".", " ").split())
    return ALIASES.get(key) or ALIASES.get(key.replace(" ", ""), "") or ALIASES.get(str(text or "").lower().strip(), "")


def unit_factor(unit: str, cup: str = "us") -> tuple[str, float]:
    """(kind, factor to base) of a canonical unit."""
    if unit not in UNITS:
        raise CookingError(f"unknown unit {unit!r}")
    kind, factor = UNITS[unit]
    if unit == "cup":
        factor = CUPS.get(cup, CUPS["us"])
    return kind, factor


def _fold(text: str) -> str:
    """Lower case without accents (matching only)."""
    return "".join(c for c in unicodedata.normalize("NFKD", str(text or "").lower()) if not unicodedata.combining(c))


def _lookup(table: dict[str, float], name: str) -> tuple[str, float] | None:
    """The longest key of the table contained (whole words) in the ingredient name."""
    folded = _fold(name)
    for key in sorted(table, key=len, reverse=True):
        if re.search(rf"(?<!\w){re.escape(_fold(key))}(?!\w)", folded):
            return key, table[key]
    return None


def density_of(ingredient: str) -> tuple[str, float] | None:
    """(matched name, g/ml) of an ingredient, None when the table has nothing for it."""
    return _lookup(DENSITIES, ingredient)


def piece_grams(ingredient: str) -> tuple[str, float] | None:
    return _lookup(PIECE_GRAMS, ingredient)


@dataclass
class Ingredient:
    text: str                                   # the line as written
    name: str = ""
    quantity: float | None = None
    quantity_max: float | None = None           # a range "2-3": quantity = 2, quantity_max = 3
    unit: str = ""                              # canonical unit, "" = pieces / none
    note: str = ""

    def as_dict(self) -> dict:
        return {"text": self.text, "name": self.name, "quantity": self.quantity, "quantity_max": self.quantity_max,
                "unit": self.unit, "note": self.note}


def parse_ingredient(line: str) -> Ingredient:
    """One ingredient line -> quantity, unit, name, note ("200 g di farina 00, setacciata" -> 200, g, farina 00)."""
    text = " ".join(str(line or "").replace(" ", " ").split()).strip(" -*•·\t")
    item = Ingredient(text=text)
    rest = text
    match = QUANTITY.match(rest)
    if match:
        try:
            item.quantity = parse_number(match.group("low"))
            if match.group("high"):
                item.quantity_max = parse_number(match.group("high"))
        except (CookingError, ValueError):
            item.quantity = None
        else:
            rest = rest[match.end():]
    unit = UNIT.match(rest)
    if unit and (item.quantity is not None or unit.group("unit").lower() in ("pinch", "pizzico")):
        # the US capital "T" is a tablespoon, "t" a teaspoon (the match ignores case)
        canonical = "tbsp" if unit.group("unit") == "T" else unit_of(unit.group("unit"))
        # one-letter units ("t", "c", "l") only right after a number and before a word: "2 c flour", not "c" as a name
        if canonical and not (len(unit.group("unit")) == 1 and unit.group("unit").lower() in ("t", "c")
                              and not rest[unit.end():unit.end() + 1].isalpha()):
            item.unit = canonical
            rest = rest[unit.end():]
    rest = CONNECTOR.sub("", rest).strip()
    notes = []
    taste = TO_TASTE.search(rest)
    if taste:
        notes.append(taste.group(0))
        rest = (rest[:taste.start()] + rest[taste.end():]).strip(" ,;")
    paren = re.search(r"\(([^)]*)\)", rest)
    if paren:
        notes.append(paren.group(1).strip())
        rest = (rest[:paren.start()] + rest[paren.end():]).strip()
    if "," in rest:
        rest, extra = rest.split(",", 1)
        notes.append(extra.strip())
    item.name = " ".join(rest.split()).strip(" ,;:")
    item.note = "; ".join(n for n in notes if n)
    return item


def convert(amount: float, from_unit: str, to_unit: str, ingredient: str = "", density: float | None = None,
            cup: str = "us") -> dict:
    """amount from_unit -> to_unit; volume <-> mass through the density (given, or of the ingredient)."""
    source, target = unit_of(from_unit) or from_unit, unit_of(to_unit) or to_unit
    kind_a, factor_a = unit_factor(source, cup)
    kind_b, factor_b = unit_factor(target, cup)
    base = float(amount) * factor_a
    note = ""
    if kind_a != kind_b:
        if COUNT in (kind_a, kind_b):
            raise CookingError("pieces cannot be converted to a mass or a volume without the weight of one piece")
        if density is None:
            found = density_of(ingredient)
            if not found:
                raise CookingError(f"no density known for {ingredient or 'this ingredient'!r}: give density_g_per_ml "
                                   "or weigh it")
            matched, density = found
            note = f"density of {matched}: {density:g} g/ml (typical value; weighing is exact)"
        else:
            note = f"density given: {float(density):g} g/ml"
        if float(density) <= 0:
            raise CookingError("the density must be positive")
        base = base * float(density) if kind_a == VOLUME else base / float(density)
    value = base / factor_b
    out = {"amount": float(amount), "from": source, "to": target, "value": round(value, 3),
           "text": f"{fmt(float(amount))} {source} = {fmt(value)} {target}"}
    if "cup" in (source, target):
        out["cup"] = f"{cup} cup = {CUPS.get(cup, CUPS['us']):g} ml"
    if note:
        out["note"] = note
    return out


def fmt(value: float) -> str:
    """Kitchen precision: 3 significant digits, whole grams above 100."""
    if value is None:
        return ""
    if abs(value) >= 100:
        return f"{value:.0f}"
    if abs(value) >= 10:
        return f"{value:.1f}".rstrip("0").rstrip(".")
    return f"{value:.2f}".rstrip("0").rstrip(".")


def to_base(item: Ingredient, cup: str = "us") -> tuple[str, float] | None:
    """(kind, amount in g / ml / pieces) of an ingredient with a quantity, None without one."""
    if item.quantity is None:
        return None
    if not item.unit:
        return COUNT, item.quantity
    kind, factor = unit_factor(item.unit, cup)
    return kind, item.quantity * factor


def grams_of(item: Ingredient, cup: str = "us") -> tuple[float | None, str]:
    """(grams, how) of an ingredient: mass directly, volume through the density, pieces through a typical weight."""
    base = to_base(item, cup)
    if base is None:
        return None, "no quantity"
    kind, amount = base
    if kind == MASS:
        return amount, ""
    if kind == VOLUME:
        found = density_of(item.name)
        if not found:
            return None, f"volume without a known density for {item.name!r}"
        return amount * found[1], f"{fmt(amount)} ml x {found[1]:g} g/ml ({found[0]})"
    found = piece_grams(item.name)
    if not found:
        return None, f"pieces without a known weight for {item.name!r}"
    return amount * found[1], f"{fmt(amount)} x {found[1]:g} g ({found[0]}, typical)"


def scale(items: list[Ingredient], factor: float, metric: bool = False, cup: str = "us") -> tuple[list[dict], list[str]]:
    """Every quantity x factor; metric=True also writes cups / spoons / ounces as grams or ml. (rows, notes)."""
    if factor <= 0:
        raise CookingError("the scale factor must be positive")
    rows, notes = [], []
    for item in items:
        row = {"ingredient": item.name or item.text, "original": item.text, "quantity": None, "unit": item.unit,
               "note": item.note}
        if item.quantity is None:
            row["note"] = "; ".join(filter(None, [item.note, "unchanged (no quantity)"]))
            rows.append(row)
            continue
        value = item.quantity * factor
        high = item.quantity_max * factor if item.quantity_max is not None else None
        unit = item.unit
        if metric and unit and unit not in ("g", "kg", "mg", "ml", "l", "cl", "dl", "pinch", "piece"):
            kind, base = to_base(Ingredient(text="", name=item.name, quantity=value, unit=unit), cup)
            found = density_of(item.name) if kind == VOLUME else None
            if kind == MASS:
                value, unit = base, "g"
            elif found and unit not in ("tsp", "tbsp"):
                value, unit = base * found[1], "g"
                row["note"] = "; ".join(filter(None, [item.note, f"{found[0]} {found[1]:g} g/ml"]))
            elif kind == VOLUME:
                value, unit = base, "ml"
            if high is not None:
                high = high * (value / (item.quantity * factor))
        if not unit and re.search(r"\b(eggs?|uov[ao])\b", _fold(item.name)):
            rounded = round(value * 2) / 2
            if abs(rounded - value) > 1e-9:
                row["note"] = "; ".join(filter(None, [item.note, f"{fmt(value)} eggs: rounded to {fmt(rounded)} "
                                                      "(or beat and weigh ~50 g per egg)"]))
                value = max(rounded, 0.5)
        row["quantity"] = round(value, 3)
        row["quantity_max"] = round(high, 3) if high is not None else None
        row["unit"] = unit
        rows.append(row)
    if abs(factor - 1) > 1e-9:
        notes.append(f"Scaled x{fmt(factor)}. Cooking times, pan size and oven temperature do not scale linearly: a "
                     "bigger batch in the same pan cooks longer; split it or use a larger pan and check doneness.")
        notes.append("Salt, spices and leavening: start from the scaled amount and adjust to taste / texture.")
    return rows, notes


def ingredient_text(row: dict) -> str:
    quantity = row.get("quantity")
    if quantity is None:
        return " ".join(filter(None, [row.get("ingredient", ""), f"({row['note']})" if row.get("note") else ""]))
    high = row.get("quantity_max")
    amount = fmt(quantity) + (f"-{fmt(high)}" if high else "")
    unit = row.get("unit") or ""
    text = " ".join(filter(None, [amount, unit, row.get("ingredient", "")]))
    return text + (f" ({row['note']})" if row.get("note") else "")


def temperature(value: float, from_scale: str, fan: bool = False) -> dict:
    """Oven temperature in °C, °F and gas mark; fan=True also gives the fan-oven setting (about 20 °C lower)."""
    scale_name = str(from_scale or "c").lower().strip("° ")
    if scale_name in ("c", "celsius"):
        celsius = float(value)
    elif scale_name in ("f", "fahrenheit"):
        celsius = (float(value) - 32) * 5 / 9
    elif scale_name in ("gas", "gas mark", "gasmark"):
        if float(value) not in GAS_MARKS:
            raise CookingError("gas marks: 1/4, 1/2, 1-10")
        celsius = float(GAS_MARKS[float(value)])
    else:
        raise CookingError("scale: C, F or gas")
    fahrenheit = celsius * 9 / 5 + 32
    mark = min(GAS_MARKS, key=lambda m: abs(GAS_MARKS[m] - celsius))
    out = {"celsius": round(celsius, 1), "fahrenheit": round(fahrenheit, 1),
           "gas_mark": mark if abs(GAS_MARKS[mark] - celsius) <= 10 else None,
           "text": f"{celsius:.0f} °C = {fahrenheit:.0f} °F"
                   + (f" = gas mark {fmt(mark)}" if abs(GAS_MARKS[mark] - celsius) <= 10 else "")}
    if fan:
        out["fan_celsius"] = round(celsius - 20)
        out["text"] += f"; fan oven about {celsius - 20:.0f} °C (20 °C lower: check the oven's manual)"
    return out
