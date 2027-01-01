"""
Recipe files: readers and writers.

Read:
  JSON-LD     schema.org Recipe (a .json / .jsonld file, or the <script type="application/ld+json"> blocks of a saved
              web page; @graph, lists and HowToSection instructions included)
  Cooklang    .cook (https://cooklang.org): ingredients @name{qty%unit}, cookware #pot{}, timers ~{10%minutes},
              metadata ">> key: value" or a YAML front matter, comments "--" and "[- -]"
  Mealie      recipe JSON (structured ingredients {quantity, unit, food, note}) and the export .zip of many recipes
  Paprika     .paprikarecipe (gzipped JSON) and .paprikarecipes (zip of them)
  text        plain text / Markdown (also the text of a PDF recipe book): the "Ingredients" / "Ingredienti" lines up
              to the method section
Write: Cooklang .cook, schema.org JSON-LD, Markdown.

Every reader returns Recipe objects with the ingredient lines parsed by engine/domains/everyday/cooking/units.py; nothing is invented:
a field the file does not have stays empty. Archives are read with size limits (no zip bomb).
"""

from __future__ import annotations

import gzip
import html
import io
import json
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from engine.domains.everyday.cooking import CookingError
from engine.domains.everyday.cooking.units import Ingredient, fmt, parse_ingredient, parse_number
from engine.formats.common.budget import check_size

MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_MEMBER_BYTES = 10 * 1024 * 1024
MAX_RECIPES = 2000
RECIPE_SUFFIXES = (".json", ".jsonld", ".cook", ".paprikarecipe", ".paprikarecipes", ".zip", ".html", ".htm", ".txt",
                   ".md")


@dataclass
class Recipe:
    name: str
    ingredients: list[Ingredient] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)
    servings: float | None = None
    yield_text: str = ""
    source: str = ""
    times: dict = field(default_factory=dict)            # prep / cook / total, minutes
    tags: list[str] = field(default_factory=list)
    nutrition: dict = field(default_factory=dict)        # as the source declares it (not computed)
    cookware: list[str] = field(default_factory=list)

    def summary(self) -> dict:
        return {"name": self.name, "servings": self.servings, "yield": self.yield_text, "source": self.source,
                "times_min": self.times, "tags": self.tags, "ingredients": [i.as_dict() for i in self.ingredients],
                "steps": self.steps, "declared_nutrition": self.nutrition, "cookware": self.cookware}


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def iso_minutes(text) -> float | None:
    """ISO 8601 duration ("PT1H30M", "P0DT0H20M") -> minutes."""
    match = re.fullmatch(r"P(?:(\d+(?:\.\d+)?)D)?(?:T(?:(\d+(?:\.\d+)?)H)?(?:(\d+(?:\.\d+)?)M)?(?:(\d+(?:\.\d+)?)S)?)?",
                         str(text or "").strip().upper())
    if not match or not any(match.groups()):
        return None
    days, hours, minutes, seconds = (float(g or 0) for g in match.groups())
    return days * 1440 + hours * 60 + minutes + seconds / 60


def servings_of(value) -> tuple[float | None, str]:
    """(number of servings, text) from recipeYield / servings ("4", "4 servings", ["4", "4 porzioni"], 6)."""
    if isinstance(value, list):
        value = next((v for v in value if re.search(r"\d", str(v))), value[0] if value else "")
    text = str(value or "").strip()
    match = re.search(r"\d+(?:[.,]\d+)?", text)
    return (float(match.group(0).replace(",", ".")) if match else None), text


def _text(value) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", str(value or ""))).split())


def _read_limited(path: Path) -> bytes:
    check_size(path, MAX_FILE_BYTES, CookingError, "{name} is larger than {mb} MB")
    return path.read_bytes()


def _decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


# --------------------------------------------------------------------------- #
# schema.org JSON-LD (and Mealie, which uses the same field names)
# --------------------------------------------------------------------------- #

def _is_recipe(node) -> bool:
    kind = node.get("@type") if isinstance(node, dict) else None
    kinds = kind if isinstance(kind, list) else [kind]
    return any(str(k).split("/")[-1].lower() == "recipe" for k in kinds if k) or (
        isinstance(node, dict) and "recipeIngredient" in node and "name" in node)


def _recipe_nodes(data) -> list[dict]:
    found, stack = [], [data]
    while stack and len(found) < MAX_RECIPES:
        node = stack.pop(0)
        if isinstance(node, list):
            stack.extend(node)
        elif isinstance(node, dict):
            if _is_recipe(node):
                found.append(node)
            else:
                stack.extend(v for k, v in node.items() if k in ("@graph", "mainEntity", "itemListElement", "item",
                                                                   "recipes", "data", "items"))
    return found


def _instructions(value) -> list[str]:
    steps: list[str] = []
    if isinstance(value, str):
        parts = [p for p in re.split(r"\n+|(?<=\.)\s+(?=\d+[.)]\s)", value) if p.strip()]
        return [_text(p) for p in parts if _text(p)]
    if isinstance(value, dict):
        if "itemListElement" in value:                       # HowToSection
            name = _text(value.get("name"))
            inner = _instructions(value.get("itemListElement"))
            return ([f"{name}:"] if name else []) + inner
        return [_text(value.get("text") or value.get("name") or "")] if (value.get("text") or value.get("name")) else []
    if isinstance(value, list):
        for item in value:
            steps += _instructions(item)
    return [s for s in steps if s]


def _mealie_ingredient(item: dict) -> Ingredient:
    """Mealie structured ingredient {quantity, unit {name}, food {name}, note, display, originalText}."""
    from engine.domains.everyday.cooking.units import unit_of

    unit = item.get("unit") or {}
    food = item.get("food") or {}
    unit_name = unit.get("abbreviation") or unit.get("name") if isinstance(unit, dict) else str(unit or "")
    food_name = food.get("name") if isinstance(food, dict) else str(food or "")
    text = str(item.get("originalText") or item.get("display") or item.get("note") or "").strip()
    if not food_name:
        return parse_ingredient(text)
    quantity = item.get("quantity")
    try:
        quantity = float(quantity) if quantity not in (None, "", 0) else None
    except (TypeError, ValueError):
        quantity = None
    return Ingredient(text=text or " ".join(filter(None, [fmt(quantity) if quantity else "", unit_name or "",
                                                          food_name])),
                      name=str(food_name), quantity=quantity, unit=unit_of(unit_name or "") if unit_name else "",
                      note=str(item.get("note") or ""))


def from_jsonld(node: dict, source: str = "") -> Recipe:
    raw_ingredients = node.get("recipeIngredient") or node.get("ingredients") or []
    if isinstance(raw_ingredients, str):
        raw_ingredients = [line for line in raw_ingredients.splitlines() if line.strip()]
    ingredients = []
    for item in raw_ingredients:
        if isinstance(item, dict):
            ingredients.append(_mealie_ingredient(item))
        elif _text(item):
            ingredients.append(parse_ingredient(_text(item)))
    servings, text = servings_of(node.get("recipeYield") or node.get("recipeServings") or node.get("yield") or "")
    times = {key: minutes for key, minutes in (("prep", iso_minutes(node.get("prepTime"))),
                                                ("cook", iso_minutes(node.get("cookTime") or node.get("performTime"))),
                                                ("total", iso_minutes(node.get("totalTime")))) if minutes is not None}
    keywords = node.get("keywords") or []
    tags = [k.strip() for k in keywords.split(",")] if isinstance(keywords, str) else [
        str(k.get("name") if isinstance(k, dict) else k) for k in keywords]
    for key in ("recipeCategory", "recipeCuisine", "tags"):
        extra = node.get(key) or []
        extra = extra if isinstance(extra, list) else [extra]
        tags += [str(e.get("name") if isinstance(e, dict) else e) for e in extra]
    nutrition = node.get("nutrition") if isinstance(node.get("nutrition"), dict) else {}
    return Recipe(name=_text(node.get("name")) or "Recipe", ingredients=ingredients,
                  steps=_instructions(node.get("recipeInstructions") or node.get("instructions") or []),
                  servings=servings, yield_text=text, source=str(node.get("url") or node.get("orgURL") or source),
                  times=times, tags=[t for t in dict.fromkeys(tags) if t and t != "None"],
                  nutrition={k: v for k, v in nutrition.items() if not str(k).startswith("@") and v})


def jsonld_blocks(page: str) -> list:
    """The JSON of every <script type="application/ld+json"> block of an HTML page."""
    blocks = []
    for match in re.finditer(r"<script[^>]+type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", page,
                             re.IGNORECASE | re.DOTALL):
        try:
            blocks.append(json.loads(html.unescape(match.group(1).strip())))
        except ValueError:
            continue
    return blocks


def from_html(page: str, source: str = "") -> list[Recipe]:
    return [from_jsonld(node, source) for block in jsonld_blocks(page) for node in _recipe_nodes(block)]


# --------------------------------------------------------------------------- #
# Cooklang
# --------------------------------------------------------------------------- #

COOK_INGREDIENT = re.compile(r"@(?:(?P<multi>[^@#~{}\n]+?)\{(?P<amount>[^}]*)\}|(?P<single>[\wÀ-ɏ'-]+))")
COOK_COOKWARE = re.compile(r"#(?:(?P<multi>[^@#~{}\n]+?)\{[^}]*\}|(?P<single>[\wÀ-ɏ-]+))")
COOK_TIMER = re.compile(r"~(?P<name>[^@#~{}\n]*?)\{(?P<amount>[^}]*)\}")


def _cook_amount(amount: str) -> tuple[float | None, str, str]:
    """"200%g" -> (200, "g", ""); "1/2%cup" -> (0.5, "cup", ""); "" -> (None, "", "")."""
    from engine.domains.everyday.cooking.units import unit_of

    amount = amount.strip()
    if not amount:
        return None, "", ""
    quantity, _, unit = amount.partition("%")
    quantity = quantity.strip().lstrip("=")
    try:
        number = parse_number(quantity)
    except (CookingError, ValueError):
        return None, "", amount
    return number, unit_of(unit.strip()) or unit.strip(), ""


def from_cooklang(text: str, name: str = "", source: str = "") -> Recipe:
    meta: dict[str, str] = {}
    body = text.replace("\r\n", "\n")
    front = re.match(r"^---\n(.*?)\n---\n", body, re.DOTALL)
    if front:
        for line in front.group(1).splitlines():
            key, _, val = line.partition(":")
            if key.strip():
                meta[key.strip().lower()] = val.strip().strip("\"'")
        body = body[front.end():]
    body = re.sub(r"\[-.*?-\]", "", body, flags=re.DOTALL)
    steps, ingredients, cookware = [], [], []
    for paragraph in re.split(r"\n\s*\n", body):
        lines = []
        for line in paragraph.splitlines():
            line = re.sub(r"--.*$", "", line).rstrip()
            meta_line = re.match(r"^>>\s*([^:]+):\s*(.*)$", line)
            if meta_line:
                meta[meta_line.group(1).strip().lower()] = meta_line.group(2).strip()
                continue
            if line.strip() and not line.lstrip().startswith("=") and not line.lstrip().startswith(">"):
                lines.append(line.strip())
            elif line.lstrip().startswith("="):                 # a section title
                lines.append(line.strip().strip("= ") + ":")
        if not lines:
            continue
        step = " ".join(lines)
        for match in COOK_INGREDIENT.finditer(step):
            label = (match.group("multi") or match.group("single") or "").strip()
            quantity, unit, note = _cook_amount(match.group("amount") or "")
            ingredients.append(Ingredient(text=match.group(0), name=label, quantity=quantity, unit=unit, note=note))
        for match in COOK_COOKWARE.finditer(step):
            cookware.append((match.group("multi") or match.group("single") or "").strip())
        plain = COOK_INGREDIENT.sub(lambda m: (m.group("multi") or m.group("single") or "").strip(), step)
        plain = COOK_COOKWARE.sub(lambda m: (m.group("multi") or m.group("single") or "").strip(), plain)
        plain = COOK_TIMER.sub(lambda m: m.group("amount").replace("%", " ").strip(), plain)
        steps.append(" ".join(plain.split()))
    servings, yield_text = servings_of(meta.get("servings") or meta.get("serves") or "")
    times = {}
    for key in ("prep time", "cook time", "time", "time required"):
        if meta.get(key):
            match = re.search(r"(\d+(?:\.\d+)?)\s*(h|hour|hours|ore|ora|min|minutes|minuti)?", meta[key], re.I)
            if match:
                minutes = float(match.group(1)) * (60 if (match.group(2) or "").lower().startswith(("h", "or"))
                                                   else 1)
                times[{"prep time": "prep", "cook time": "cook"}.get(key, "total")] = minutes
    tags = [t.strip() for t in re.split(r"[,\[\]]", meta.get("tags", "")) if t.strip()]
    return Recipe(name=meta.get("title") or name or "Recipe", ingredients=ingredients, steps=steps,
                  servings=servings, yield_text=yield_text, source=meta.get("source") or source, times=times,
                  tags=tags, cookware=list(dict.fromkeys(c for c in cookware if c)))


def to_cooklang(recipe: Recipe, factor: float = 1.0) -> str:
    """The recipe as Cooklang: every ingredient marked at its first mention in the steps; the ones no step names go
    in a first "Prepare" step (Cooklang keeps the ingredients inside the steps)."""
    lines = ["---", f"title: {recipe.name}"]
    if recipe.servings:
        lines.append(f"servings: {fmt(recipe.servings * factor)}")
    if recipe.source:
        lines.append(f"source: {recipe.source}")
    if recipe.tags:
        lines.append("tags: [" + ", ".join(recipe.tags) + "]")
    lines += ["---", ""]

    def mark(item: Ingredient) -> str:
        name = re.sub(r"[{}@#~]", "", item.name or item.text).strip() or "ingredient"
        if item.quantity is None:
            return f"@{name}{{}}"
        amount = fmt(item.quantity * factor)
        return f"@{name}{{{amount}%{item.unit}}}" if item.unit else f"@{name}{{{amount}}}"

    steps = [re.sub(r"[@#~]", "", s) for s in recipe.steps]
    unplaced = []
    for item in recipe.ingredients:
        name = (item.name or "").strip()
        placed = False
        if name:
            pattern = re.compile(rf"(?<![\w@]){re.escape(name)}(?!\w)", re.IGNORECASE)
            for index, step in enumerate(steps):
                found = pattern.search(step)
                if found:
                    steps[index] = step[:found.start()] + mark(item) + step[found.end():]
                    placed = True
                    break
        if not placed:
            unplaced.append(mark(item))
    if unplaced:
        steps.insert(0, "Prepare " + ", ".join(unplaced) + ".")
    return "\n".join(lines) + "\n\n".join(steps) + "\n"


# --------------------------------------------------------------------------- #
# Paprika, Mealie export, plain text
# --------------------------------------------------------------------------- #

def from_paprika(data: dict, source: str = "") -> Recipe:
    ingredients = [parse_ingredient(line) for line in str(data.get("ingredients") or "").splitlines() if line.strip()]
    steps = [_text(line) for line in str(data.get("directions") or "").splitlines() if _text(line)]
    servings, text = servings_of(data.get("servings") or "")
    times = {}
    for key, label in (("prep_time", "prep"), ("cook_time", "cook"), ("total_time", "total")):
        match = re.search(r"(\d+)\s*(h|hr|hour|hours)?", str(data.get(key) or ""), re.I)
        if match:
            times[label] = float(match.group(1)) * (60 if match.group(2) else 1)
    nutrition = {"text": str(data.get("nutritional_info"))} if data.get("nutritional_info") else {}
    return Recipe(name=str(data.get("name") or "Recipe"), ingredients=ingredients, steps=steps, servings=servings,
                  yield_text=text, source=str(data.get("source_url") or data.get("source") or source), times=times,
                  tags=[str(c) for c in data.get("categories") or []], nutrition=nutrition)


def _paprika_member(raw: bytes) -> dict:
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as handle:
        data = handle.read(MAX_MEMBER_BYTES + 1)
    if len(data) > MAX_MEMBER_BYTES:
        raise CookingError("a Paprika recipe is larger than 10 MB once unpacked")
    return json.loads(data.decode("utf-8"))


def from_text(text: str, name: str = "", source: str = "") -> Recipe:
    """A recipe written as text: title, the ingredient lines after "Ingredients" / "Ingredienti", the method after
    "Method" / "Procedimento" / "Preparazione" / "Directions" / "Instructions"."""
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").splitlines()]
    title = next((line.strip("# ").strip() for line in lines if line.strip()), name or "Recipe")
    section, ingredients, steps = "", [], []
    servings = None
    for line in lines[1:]:
        bare = line.strip().strip("#*_ ").rstrip(":").lower()
        if re.fullmatch(r"(ingredients?|ingredienti|ingredient list|zutaten|ingrédients)( per .*| for .*)?", bare):
            section = "ingredients"
            found = re.search(r"\d+", bare)
            servings = float(found.group(0)) if found else servings
            continue
        if re.fullmatch(r"(method|directions|instructions|preparation|procedimento|preparazione|steps|"
                        r"istruzioni|zubereitung|préparation)", bare):
            section = "steps"
            continue
        serves = re.match(r"^(serves|servings|porzioni|dosi per|per)\s*:?\s*(\d+)", bare)
        if serves:
            servings = float(serves.group(2))
            continue
        if not line.strip():
            continue
        if section == "ingredients":
            ingredients.append(parse_ingredient(line))
        elif section == "steps":
            steps.append(re.sub(r"^\s*(\d+[.)]|[-*•])\s*", "", line).strip())
    return Recipe(name=title, ingredients=ingredients, steps=steps, servings=servings,
                  yield_text=fmt(servings) if servings else "", source=source)


def read_path(path: Path) -> list[Recipe]:
    """Every recipe of a file (see the module docstring for the formats)."""
    path = Path(path)
    suffix = path.suffix.lower()
    raw = _read_limited(path)
    if suffix == ".cook":
        return [from_cooklang(_decode(raw), path.stem, str(path))]
    if suffix == ".paprikarecipe":
        return [from_paprika(_paprika_member(raw), str(path))]
    if suffix in (".paprikarecipes", ".zip"):
        return _read_zip(path)
    text = _decode(raw)
    if suffix in (".html", ".htm") or "<script" in text[:200000].lower():
        recipes = from_html(text, str(path))
        if not recipes:
            raise CookingError(f"{path.name}: no schema.org Recipe in the page")
        return recipes
    if suffix in (".json", ".jsonld"):
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise CookingError(f"{path.name}: not valid JSON ({exc})") from exc
        nodes = _recipe_nodes(data)
        if not nodes and isinstance(data, dict) and "ingredients" in data and "directions" in data:
            return [from_paprika(data, str(path))]
        if not nodes:
            raise CookingError(f"{path.name}: no recipe (schema.org Recipe / Mealie / Paprika) in this JSON")
        return [from_jsonld(node, str(path)) for node in nodes]
    return [from_text(text, path.stem, str(path))]


def _read_zip(path: Path) -> list[Recipe]:
    recipes: list[Recipe] = []
    try:
        archive = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise CookingError(f"{path.name}: not a zip archive") from exc
    with archive:
        for info in archive.infolist():
            if len(recipes) >= MAX_RECIPES:
                break
            if info.is_dir() or info.file_size > MAX_MEMBER_BYTES:
                continue
            lowered = info.filename.lower()
            source = f"{path.name}:{info.filename}"
            try:
                raw = archive.read(info)
                if lowered.endswith(".paprikarecipe"):
                    recipes.append(from_paprika(_paprika_member(raw), source))
                elif lowered.endswith(".json"):
                    recipes += [from_jsonld(node, source) for node in _recipe_nodes(json.loads(_decode(raw)))]
                elif lowered.endswith(".cook"):
                    recipes.append(from_cooklang(_decode(raw), Path(info.filename).stem, source))
            except (ValueError, OSError, CookingError, EOFError):
                continue
    if not recipes:
        raise CookingError(f"{path.name}: no recipe found in the archive (Paprika / Mealie / Cooklang)")
    return recipes


def read_many(paths: list[Path], limit: int = MAX_RECIPES) -> tuple[list[Recipe], list[str]]:
    """Recipes of files and folders (a folder: its recipe files, not recursive past 2 levels). (recipes, problems)."""
    recipes, problems = [], []
    files: list[Path] = []
    for path in paths:
        if path.is_dir():
            files += sorted(p for p in path.glob("*") if p.suffix.lower() in RECIPE_SUFFIXES and p.is_file())
            files += sorted(p for p in path.glob("*/*") if p.suffix.lower() in RECIPE_SUFFIXES and p.is_file())
        else:
            files.append(path)
    for file in files:
        if len(recipes) >= limit:
            problems.append(f"stopped after {limit} recipes")
            break
        try:
            recipes += read_path(file)
        except (CookingError, OSError) as exc:
            problems.append(f"{file.name}: {exc}")
    return recipes[:limit], problems


# --------------------------------------------------------------------------- #
# Writers
# --------------------------------------------------------------------------- #

def _iso(minutes: float) -> str:
    hours, rest = divmod(int(round(minutes)), 60)
    return "PT" + (f"{hours}H" if hours else "") + (f"{rest}M" if rest or not hours else "")


def to_jsonld(recipe: Recipe, factor: float = 1.0) -> dict:
    from engine.domains.everyday.cooking.units import ingredient_text

    data = {"@context": "https://schema.org", "@type": "Recipe", "name": recipe.name,
            "recipeIngredient": [ingredient_text({"ingredient": i.name or i.text,
                                                  "quantity": i.quantity * factor if i.quantity is not None else None,
                                                  "quantity_max": i.quantity_max * factor if i.quantity_max else None,
                                                  "unit": i.unit, "note": i.note}) for i in recipe.ingredients],
            "recipeInstructions": [{"@type": "HowToStep", "text": step} for step in recipe.steps]}
    if recipe.servings:
        data["recipeYield"] = fmt(recipe.servings * factor)
    for key, label in (("prep", "prepTime"), ("cook", "cookTime"), ("total", "totalTime")):
        if key in recipe.times:
            data[label] = _iso(recipe.times[key])
    if recipe.tags:
        data["keywords"] = ", ".join(recipe.tags)
    if recipe.source.startswith(("http://", "https://")):
        data["url"] = recipe.source
    return data


def to_markdown(recipe: Recipe, factor: float = 1.0) -> str:
    from engine.domains.everyday.cooking.units import ingredient_text

    lines = [f"# {recipe.name}", ""]
    if recipe.servings:
        lines.append(f"Servings: {fmt(recipe.servings * factor)}")
    if recipe.times:
        lines.append("Time: " + ", ".join(f"{k} {fmt(v)} min" for k, v in recipe.times.items()))
    if recipe.source:
        lines.append(f"Source: {recipe.source}")
    lines += ["", "## Ingredients", ""]
    for item in recipe.ingredients:
        lines.append("- " + ingredient_text({"ingredient": item.name or item.text,
                                             "quantity": item.quantity * factor if item.quantity is not None else None,
                                             "quantity_max": item.quantity_max * factor if item.quantity_max else None,
                                             "unit": item.unit, "note": item.note}))
    lines += ["", "## Method", ""]
    lines += [f"{number}. {step}" for number, step in enumerate(recipe.steps, 1)]
    return "\n".join(lines) + "\n"
