"""
CarlEgid's offline food-composition table (owned by the Cooking & Nutrition agent; the Fitness agent reads it with
food_nutrition, the Biology agent with the same tool). The tables are the user's free downloads, never CarlEgid's:

  CREA       Tabelle di composizione degli alimenti (Italy; free for consultation, cite CREA Alimenti e Nutrizione)
  CIQUAL     ANSES-CIQUAL French food composition table (Licence Ouverte / Etalab 2.0: free reuse with attribution)
  USDA FDC   FoodData Central (CC0, public domain): a wide CSV export, or the downloaded CSV folder (food.csv,
             nutrient.csv, food_nutrient.csv) read directly
  any CSV    one food per row, the nutrients per 100 g of edible part in columns

Values are read as the tables write them: decimal commas, "<0.5" (an upper bound: counted as 0.5 and flagged),
"traces" / "tr" (counted as 0 and flagged), "-" / "" (missing: flagged, never invented). A food is matched by its
name (exact, then every word contained, then the closest name): the matched row is ALWAYS shown so the user can
correct it. Tables with English names (CIQUAL alim_nom_eng, USDA) do not know "riso bianco cotto": when the name as
written is not found, its English lookup names from a curated offline list of common Italian food terms and cooking
states (data/food_terms_it_en.json: "rice white cooked") are tried before the closest-name guess, and the answer says
which English name found the row. Amounts are grams of the edible part.

standard() maps the columns of any of these tables to the usual label nutrients (energy kcal, protein, fat, saturated
fat, carbohydrate, sugars, fibre, salt, sodium); salt is computed from sodium (x 2.5, EU Regulation 1169/2011
Annex I) when the table has only sodium, energy from kJ (/ 4.184) when it has only kJ.
"""

from __future__ import annotations

import csv
import difflib
import io
import json
import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import product
from pathlib import Path

from engine.domains.everyday.cooking import CookingError

FOOD_TERMS = Path(__file__).resolve().parent / "data" / "food_terms_it_en.json"
MAX_LOOKUP_NAMES = 24

NAME_COLUMNS = ("food", "name", "alimento", "description", "alim_nom_eng", "alim_nom_fr", "nome", "food name")
MAX_BYTES = 100 * 1024 * 1024
MAX_FDC_BYTES = 1024 * 1024 * 1024        # the FoodData Central folders (Foundation, SR Legacy); Branded is larger

STANDARD = ("energy_kcal", "protein_g", "fat_g", "saturated_fat_g", "carbohydrate_g", "sugars_g", "fibre_g",
            "salt_g", "sodium_mg")
LABELS = {"energy_kcal": "energy (kcal)", "protein_g": "protein (g)", "fat_g": "fat (g)",
          "saturated_fat_g": "saturated fat (g)", "carbohydrate_g": "carbohydrate (g)", "sugars_g": "sugars (g)",
          "fibre_g": "fibre (g)", "salt_g": "salt (g)", "sodium_mg": "sodium (mg)"}
# standard nutrient -> (column pattern, columns to skip); the first matching column wins
PATTERNS: dict[str, tuple[str, str]] = {
    "energy_kcal": (r"kcal", r"\bkj\b"),
    "protein_g": (r"prot", r"\bkj\b|kcal"),
    "fat_g": (r"lipid|lipides|lipidi|\bfat\b|grassi|total fat",
              r"satur|acides gras|acidi grassi|fatty|trans|mono|poly|chol"),
    "saturated_fat_g": (r"satur", r"mono|poly|insatur|unsatur"),
    "carbohydrate_g": (r"carbo|glucid", r"\bkj\b|kcal"),
    "sugars_g": (r"sugar|sucres|zuccher", r"alcohol|alcool|added|aggiunt"),
    "fibre_g": (r"fib", r""),
    "salt_g": (r"\bsalt\b|\bsel\b|\bsale\b", r""),
    "sodium_mg": (r"sodium|sodio|\bna\b", r"chlorure|chloride"),
}
FDC_FILES = ("food.csv", "nutrient.csv", "food_nutrient.csv")


@dataclass
class Table:
    path: Path
    name_column: str
    nutrients: list[str]                         # nutrient columns of the table
    rows: list[dict]
    standard: dict[str, str] = field(default_factory=dict)    # standard nutrient -> column
    kj_column: str = ""

    def label(self) -> str:
        return f"{self.path.name} ({len(self.rows)} foods)"


def _decode(raw: bytes) -> str:
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:                  # tables exported by Excel on Windows (CREA, CIQUAL): cp1252
        return raw.decode("cp1252", errors="replace")


def value(text) -> tuple[float | None, str]:
    """(number, flag): flag "" | "<" (upper bound) | "traces" | "missing"."""
    raw = str(text or "").strip().replace(",", ".")
    if raw in ("", "-", "--", "n.d.", "nd", "NA", "na"):
        return None, "missing"
    if raw.lower() in ("tr", "traces", "traccia", "tracce"):
        return 0.0, "traces"
    flag = ""
    if raw.startswith("<"):
        flag, raw = "<", raw[1:].strip()
    try:
        return float(raw), flag
    except ValueError:
        return None, "missing"


def read_csv(path: Path) -> tuple[str, list[str], list[dict]]:
    """(name column, nutrient columns, rows) of a wide CSV food table."""
    if Path(path).stat().st_size > MAX_BYTES:
        raise CookingError("the food table is larger than 100 MB")
    text = _decode(Path(path).read_bytes())
    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.DictReader(io.StringIO(text), dialect=dialect))
    if not rows:
        raise CookingError("the food table is empty")
    columns = [c for c in rows[0] if c]
    lowered = {c.lower().strip(): c for c in columns}
    name_column = next((lowered[n] for n in NAME_COLUMNS if n in lowered), None)
    if name_column is None:
        name_column = next((c for c in columns
                            if any(re.search(r"[A-Za-z]{3}", str(r.get(c) or "")) for r in rows[:20])), columns[0])
    nutrients = [c for c in columns if c != name_column and sum(
        1 for r in rows[:50] if value(r.get(c))[0] is not None) >= max(1, min(len(rows), 50) // 2)]
    return name_column, nutrients, rows


def _fdc_wanted(name: str) -> bool:
    lowered = name.lower()
    return any(re.search(pattern, lowered) and not (skip and re.search(skip, lowered))
               for pattern, skip in PATTERNS.values()) or lowered == "energy"


def read_fdc_folder(folder: Path) -> tuple[str, list[str], list[dict]]:
    """A FoodData Central CSV download (food.csv + nutrient.csv + food_nutrient.csv) as a wide table of the label
    nutrients (per 100 g, as FDC gives them)."""
    paths = [Path(folder) / name for name in FDC_FILES]
    missing = [p.name for p in paths if not p.is_file()]
    if missing:
        raise CookingError(f"{folder} is not a FoodData Central CSV folder (missing {', '.join(missing)})")
    if sum(p.stat().st_size for p in paths) > MAX_FDC_BYTES:
        raise CookingError("this FoodData Central download is larger than 1 GB (Branded Foods): use the Foundation or "
                           "SR Legacy download, or a CSV export")
    with open(paths[1], encoding="utf-8-sig", newline="") as handle:
        nutrients = {}
        for row in csv.DictReader(handle):
            name, unit = str(row.get("name") or ""), str(row.get("unit_name") or "").upper()
            if name and _fdc_wanted(name):
                if name.lower() == "energy" and unit != "KCAL":
                    name, unit = "Energy", "kJ"
                nutrients[str(row.get("id"))] = f"{name} ({unit})"
    with open(paths[0], encoding="utf-8-sig", newline="") as handle:
        foods = {str(r.get("fdc_id")): {"description": str(r.get("description") or "")} for r in csv.DictReader(handle)}
    with open(paths[2], encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            food, column = foods.get(str(row.get("fdc_id"))), nutrients.get(str(row.get("nutrient_id")))
            if food is not None and column and column not in food:
                food[column] = str(row.get("amount") or "")
    rows = [food for food in foods.values() if len(food) > 1]
    if not rows:
        raise CookingError("no food with nutrients in this FoodData Central folder")
    columns = sorted({c for food in rows for c in food if c != "description"})
    return "description", columns, rows


def standard_columns(columns: list[str]) -> tuple[dict[str, str], str]:
    """({standard nutrient: column}, kJ column) of a table's nutrient columns."""
    found: dict[str, str] = {}
    for key, (pattern, skip) in PATTERNS.items():
        for column in columns:
            lowered = column.lower()
            if re.search(pattern, lowered) and not (skip and re.search(skip, lowered)):
                found[key] = column
                break
    kj = next((c for c in columns if re.search(r"\bkj\b", c.lower())), "")
    return found, kj


def load(path: Path) -> Table:
    path = Path(path)
    if path.is_dir():
        name_column, nutrients, rows = read_fdc_folder(path)
    elif path.is_file():
        name_column, nutrients, rows = read_csv(path)
    else:
        raise CookingError(f"food table not found: {path}")
    found, kj = standard_columns(nutrients)
    return Table(path, name_column, nutrients, rows, found, kj)


def _direct(wanted: str, rows: list[dict], names: list[str]) -> dict | None:
    """The row named exactly `wanted`, else the shortest name containing every word of it."""
    for row, text in zip(rows, names):
        if text.lower().strip() == wanted:
            return row
    words = wanted.split()
    contained = [(len(t), r) for r, t in zip(rows, names) if all(w in t.lower() for w in words)]
    if contained:
        return min(contained, key=lambda item: item[0])[1]
    return None


def _closest(wanted: str, rows: list[dict], names: list[str]) -> dict | None:
    lowered = [t.lower() for t in names]
    close = difflib.get_close_matches(wanted, lowered, n=1, cutoff=0.6)
    return rows[lowered.index(close[0])] if close else None


@lru_cache(maxsize=1)
def _food_terms() -> tuple[frozenset, dict[str, list[str]]]:
    """(Italian stopwords, {Italian term: [English alternatives]}) of data/food_terms_it_en.json."""
    data = json.loads(FOOD_TERMS.read_text(encoding="utf-8"))
    terms = {_plain(key): [str(v) for v in values] for key, values in data["terms"].items()}
    return frozenset(data.get("stopwords") or []), terms


def _plain(text: str) -> str:
    """Lower case, accents and apostrophes removed, single spaces: "Caffè d'orzo" -> "caffe d orzo"."""
    decomposed = unicodedata.normalize("NFKD", str(text or "").lower())
    letters = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(re.findall(r"[a-z0-9]+", letters))


def _term(word: str, terms: dict[str, list[str]]) -> list[str] | None:
    """The English alternatives of one Italian word, its gender / number forms included (cotte -> cotto)."""
    if word in terms:
        return terms[word]
    if len(word) > 3 and word[-1] in "aeio":
        stems = [word[:-2]] if word[-2] == "h" and word[-3] in "cg" else []     # albicocche, funghi
        for stem in [word[:-1], *stems]:
            for ending in "oaei":
                if stem + ending in terms:
                    return terms[stem + ending]
    return None


def english_names(name: str) -> list[str]:
    """
    English lookup names for an Italian food name, from the curated offline term list (lookup only: the matched table
    row is what the answer shows). Multi-word terms first ("olio extravergine di oliva", "al forno"), then single
    words with their gender / number forms; stopwords dropped; a word not in the list is kept as written (a name
    that is the same in English). At most MAX_LOOKUP_NAMES names, the preferred alternatives first, then the same
    names without the unknown words. Empty when no word of the name is in the list.
    """
    stopwords, terms = _food_terms()
    words = _plain(name).split()
    longest = max((len(key.split()) for key in terms), default=1)
    slots: list[list[str]] = []
    known = []
    index = 0
    while index < len(words):
        for size in range(min(longest, len(words) - index), 0, -1):
            chunk = words[index:index + size]
            options = terms.get(" ".join(chunk)) if size > 1 else _term(chunk[0], terms)
            if options:
                slots.append(options)
                known.append(True)
                index += size
                break
        else:
            if words[index] not in stopwords:
                slots.append([words[index]])
                known.append(False)
            index += 1
    if not any(known):
        return []
    names: list[str] = []
    for chosen in (slots, [s for s, k in zip(slots, known) if k]):
        for combination in product(*chosen):
            text = " ".join(" ".join(combination).replace(",", " ").split())
            if text not in names:
                names.append(text)
            if len(names) >= MAX_LOOKUP_NAMES:
                return names
    return names


def find_food(name: str, rows: list[dict], name_column: str) -> tuple[dict | None, str]:
    """
    (row, the English name it was found by, or "") for a food name: the name as written (exact, then every word
    contained); then, for a table with English names, the name's English lookup names (english_names: "riso bianco
    cotto" -> "rice white cooked"); then the closest name, as written and translated.
    """
    wanted = " ".join(str(name).lower().split())
    if not wanted:
        return None, ""
    names = [str(r.get(name_column) or "") for r in rows]
    row = _direct(wanted, rows, names)
    if row is not None:
        return row, ""
    translated = english_names(wanted)
    for english in translated:
        row = _direct(english, rows, names)
        if row is not None:
            return row, english
    row = _closest(wanted, rows, names)
    if row is not None:
        return row, ""
    for english in translated:
        row = _closest(english, rows, names)
        if row is not None:
            return row, english
    return None, ""


def match_food(name: str, rows: list[dict], name_column: str) -> dict | None:
    return find_food(name, rows, name_column)[0]


def _unit_factor(column: str, key: str) -> float:
    """Scale of a column to the standard unit (g or mg; FDC writes units in capitals)."""
    lowered = column.lower()
    if key == "sodium_mg":
        return 1.0 if re.search(r"\bmg\b|mg/", lowered) else 1000.0
    if key.endswith("_g") and re.search(r"\bmg\b|mg/", lowered):
        return 0.001
    return 1.0


def standard(table: Table, row: dict) -> dict[str, tuple[float | None, str]]:
    """{standard nutrient: (value per 100 g, flag)} of one row; derived values are flagged."""
    out: dict[str, tuple[float | None, str]] = {}
    for key in STANDARD:
        column = table.standard.get(key)
        if column:
            number, flag = value(row.get(column))
            out[key] = (number * _unit_factor(column, key) if number is not None else None, flag)
    if out.get("energy_kcal", (None, ""))[0] is None and table.kj_column:
        number, flag = value(row.get(table.kj_column))
        if number is not None:
            out["energy_kcal"] = (number / 4.184, "from kJ")
    if out.get("salt_g", (None, ""))[0] is None and out.get("sodium_mg", (None, ""))[0] is not None:
        sodium, flag = out["sodium_mg"]
        out["salt_g"] = (sodium * 2.5 / 1000.0, "from sodium")
    return out


@dataclass
class ItemResult:
    food: str
    grams: float | None
    matched: str = ""
    values: dict = field(default_factory=dict)      # standard / extra nutrient -> amount for the grams
    flags: list = field(default_factory=list)
    how: str = ""                                    # how the grams were obtained (density, piece weight)
    via: str = ""                                    # the English lookup name the row was found by ("" = as written)


def nutrition(table: Table, items: list[dict], extra: list[str] | None = None) -> list[ItemResult]:
    """items: [{"food": name, "grams": g, "how": ""}] -> the nutrients of each (None grams = not counted)."""
    extra_columns = [c for c in table.nutrients if extra and any(n.lower() in c.lower() for n in extra)]
    results = []
    for item in items:
        food, grams = str(item.get("food") or "").strip(), item.get("grams")
        result = ItemResult(food=food, grams=grams, how=str(item.get("how") or ""))
        results.append(result)
        if grams is None:
            continue
        if float(grams) < 0:
            raise CookingError(f"{food}: grams must not be negative")
        row, result.via = find_food(food, table.rows, table.name_column)
        if row is None:
            result.flags.append("NOT FOUND in the table (nothing counted: give the name as the table writes it)")
            continue
        result.matched = str(row.get(table.name_column) or "")
        for key, (number, flag) in standard(table, row).items():
            if number is None:
                result.flags.append(f"{key} missing")
                continue
            result.values[key] = number * float(grams) / 100.0
            if flag:
                result.flags.append(f"{key} {flag}")
        for column in extra_columns:
            number, flag = value(row.get(column))
            if number is None:
                result.flags.append(f"{column} missing")
                continue
            result.values[column] = number * float(grams) / 100.0
            if flag:
                result.flags.append(f"{column} {flag}")
    return results


def totals(results: list[ItemResult]) -> dict[str, float]:
    out: dict[str, float] = {}
    for result in results:
        for key, amount in result.values.items():
            out[key] = out.get(key, 0.0) + amount
    return out


def report(table: Table, results: list[ItemResult], servings: float | None = None) -> str:
    """Markdown: each item with its matched row, the total and the amount per portion."""
    from engine.domains.everyday.cooking.units import fmt

    lines = [f"Food table {table.label()}; values per 100 g scaled to the grams of each item."]
    if not table.standard:
        lines.append("The table has none of the usual label nutrients by name: only the columns asked are reported.")
    for result in results:
        if result.grams is None:
            lines.append(f"- {result.food}: not counted ({result.how or 'no quantity'})")
            continue
        head = f"- {result.food} {fmt(float(result.grams))} g"
        if result.how:
            head += f" [{result.how}]"
        if result.matched:
            head += f" = table row \"{result.matched}\""
            if result.via:
                head += f" (looked up in English as \"{result.via}\": check it is the right food)"
        parts = [f"{LABELS.get(k, k)} {fmt(v)}" for k, v in result.values.items()]
        lines.append(head + (": " + "; ".join(parts) if parts else ""))
        if result.flags:
            lines.append("  notes: " + ", ".join(result.flags[:8]))
    total = totals(results)
    if total:
        lines.append("TOTAL: " + "; ".join(f"{LABELS.get(k, k)} {fmt(v)}" for k, v in total.items()))
        if servings and servings > 0:
            lines.append(f"PER PORTION (1 of {fmt(servings)}): "
                         + "; ".join(f"{LABELS.get(k, k)} {fmt(v / servings)}" for k, v in total.items()))
    lines.append("Computed from the table's values (the composition of real foods varies; raw vs cooked weights "
                 "differ: use the row that matches the state weighed). Not medical advice.")
    return "\n".join(lines)
