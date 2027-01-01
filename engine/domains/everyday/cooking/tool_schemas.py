"""
The model-facing definitions of the Cooking & Nutrition tools (engine/domains/everyday/cooking/tools.py): descriptions,
input schemas, operation catalogues (engine/tools/framework/operations.py; the tools are FLAT: each kind's / action's
arguments are first-level properties, its spec names the ones that kind needs) and annotations. Every statement here
is checked against tools.py and the modules it calls (units, safety, foodtable, recipes, diets, mealplan, pantry).
"""

from __future__ import annotations

from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec

OFFLINE_READ = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)


def _object(properties: dict, required: tuple[str, ...] = ()) -> dict:
    schema: dict = {"type": "object", "properties": dict(properties)}
    if required:
        schema["required"] = list(required)
    return schema


def _pick(properties: dict, names: tuple[str, ...], required: tuple[str, ...] = (), **override) -> dict:
    """An operation's argument schema: the named first-level properties (with per-operation overrides)."""
    return _object({name: override.get(name, properties[name]) for name in names}, required)


# --------------------------------------------------------------------------- shared shapes
CUP = {"type": "string", "enum": ["us", "metric", "imperial", "jp"], "default": "us",
       "description": "Which cup a 'cup' means: us 236.6 ml, metric 250 ml, imperial 284.1 ml, jp 200 ml"}
INGREDIENT_OBJECT = {
    "type": "object",
    "description": "One ingredient as fields: food (or name / ingredient) with grams, or with quantity and unit",
    "properties": {
        "food": {"type": "string", "description": "The food's name (name or ingredient are read too)"},
        "name": {"type": "string", "description": "Same as food"},
        "ingredient": {"type": "string", "description": "Same as food"},
        "grams": {"type": "number", "description": "Amount in grams (wins over quantity / unit)"},
        "quantity": {"type": "number", "description": "Amount in `unit`"},
        "unit": {"type": "string", "description": "Kitchen unit, e.g. 'g', 'cup', 'tbsp'; empty = pieces"},
        "text": {"type": "string", "description": "The line as written (shown in the result)"},
    },
}
INGREDIENT_LINE = {"type": "string", "description": "An ingredient line as written, e.g. '1 1/2 cups flour', "
                                                    "'200 g di farina', '2 eggs'"}
INGREDIENTS = {"type": "array", "items": {"anyOf": [INGREDIENT_LINE, INGREDIENT_OBJECT]},
               "description": "Ingredient lines (quantity, unit and name are parsed; English and Italian) or objects"}
DIET_CHECK = {"type": "array", "items": {"type": "string"},
              "description": "Diets (coeliac, lactose_free, vegetarian, vegan) and / or EU allergens (gluten, "
                             "crustaceans, eggs, fish, peanuts, soy, milk, nuts, celery, mustard, sesame, sulphites, "
                             "lupin, molluscs) or 'all'; matched by ingredient name: a screening, labels decide"}
RECIPE_PATH = {"type": "string", "description": "A recipe file (.json / .jsonld schema.org or Mealie, .cook, "
                                                ".paprikarecipe(s), .zip export, saved .html, .txt / .md) or a folder "
                                                "of them (read one subfolder deep)"}
RECIPE_PATHS = {"type": "array", "items": {"type": "string"}, "description": "Several recipe files or folders"}
RECIPE_TEXT = {"type": "string", "description": "A recipe as plain text (ingredients section, then the method)"}

# --------------------------------------------------------------------------- cooking_convert
CONVERT_PROPERTIES = {
    "kind": {"type": "string", "enum": ["convert", "scale", "temperature"],
             "description": "What to compute (each kind's arguments: find_tools 'cooking_convert <kind>')"},
    "amount": {"type": "number", "description": "convert: the amount in from_unit"},
    "from_unit": {"type": "string", "description": "convert: the unit of amount: g, kg, mg, oz, lb, ml, cl, dl, l, "
                                                   "tsp, tbsp, cup, fl oz, pint, quart, gallon (US), pinch, piece; "
                                                   "English and Italian words too (tazza, cucchiaio, grammi)"},
    "to_unit": {"type": "string", "description": "convert: the unit wanted (same list as from_unit)"},
    "ingredient": {"type": "string", "description": "convert: the ingredient, whose typical density (g/ml) from "
                                                    "CarlEgid's table bridges volume and mass"},
    "density_g_per_ml": {"type": "number", "exclusiveMinimum": 0,
                         "description": "convert: density in g/ml, used instead of the table's"},
    "ingredients": {**INGREDIENTS, "description": "scale: the ingredient lines (or objects) to scale"},
    "factor": {"type": "number", "exclusiveMinimum": 0,
               "description": "scale: multiply every quantity by this (or give from_servings and to_servings)"},
    "from_servings": {"type": "number", "exclusiveMinimum": 0, "description": "scale: servings the recipe makes"},
    "to_servings": {"type": "number", "exclusiveMinimum": 0, "description": "scale: servings wanted"},
    "metric": {"type": "boolean", "default": False,
               "description": "scale: also rewrite cups / ounces as grams (through the density) or ml"},
    "value": {"type": "number", "description": "temperature: the oven temperature in `scale` (gas mark 1/4, 1/2, 1-10)"},
    "scale": {"type": "string", "enum": ["C", "F", "gas", "celsius", "fahrenheit", "gas mark"], "default": "C",
              "description": "temperature: the scale of value: C (°C), F (°F) or gas (gas mark)"},
    "fan": {"type": "boolean", "default": False,
            "description": "temperature: also give the fan-oven setting (20 °C lower, a rule of thumb)"},
    "cup": CUP,
}
CONVERT_OPERATIONS = {
    "convert": OperationSpec(
        "Amount from one kitchen unit to another; volume <-> mass through the ingredient's density",
        _pick(CONVERT_PROPERTIES, ("amount", "from_unit", "to_unit", "ingredient", "density_g_per_ml", "cup"),
              ("amount", "from_unit", "to_unit"))),
    "scale": OperationSpec(
        "Scale ingredient lines by a factor or from / to servings (eggs rounded to the half)",
        _pick(CONVERT_PROPERTIES, ("ingredients", "factor", "from_servings", "to_servings", "metric", "cup"))),
    "temperature": OperationSpec(
        "Oven temperature in °C, °F and the nearest gas mark",
        _pick(CONVERT_PROPERTIES, ("value", "scale", "fan"), ("value",))),
}
CONVERT_DESCRIPTION = (
    "Kitchen calculator computed by CarlEgid's code: kind convert (cups / spoons / ounces <-> grams or ml; volume <-> "
    "mass through the ingredient's density, a typical value from CarlEgid's table or the one given, so approximate: "
    "the result names the density used), scale (ingredient lines by a factor or servings; times, pan size and oven "
    "temperature are not scaled, a note says so) and temperature (°C / °F / gas mark, optional fan setting). For "
    "recipe files use cooking_recipes (its servings scales them); for nutrients food_nutrition. Offline; writes "
    "nothing.")
CONVERT_SCHEMA = _object(CONVERT_PROPERTIES, ("kind",))

# --------------------------------------------------------------------------- cooking_food_safety
FOOD = {"type": "string", "description": "The food in plain words (English or Italian), e.g. 'chicken', 'ragù', "
                                         "'pomodori'"}
SAFETY_PROPERTIES = {
    "kind": {"type": "string", "enum": ["cook_temperature", "storage", "rules", "preserve"],
             "description": "What to look up (each kind's arguments: find_tools 'cooking_food_safety <kind>')"},
    "food": FOOD,
    "method": {"type": "string",
               "description": "preserve: the method in words, recognised by keywords: water_bath, pressure, oil, "
                              "vinegar (pickles), fermentation, sugar (jam), freezing, refrigeration, drying; oven, "
                              "open-kettle / inverting jars, dishwasher, microwave and aspirin are refused as unsafe"},
    "ph": {"type": "number", "minimum": 0,
           "description": "preserve: the pH measured in the product, if the user measured it (only a value of 4.6 "
                          "or less counts as acidic)"},
    "acid_added": {"type": "boolean", "default": False,
                   "description": "preserve: lemon juice / citric acid / vinegar is added as a tested recipe says"},
    "altitude_m": {"type": "number", "default": 0,
                   "description": "preserve: altitude in metres (extra water-bath minutes, canner pressure)"},
    "jar_ml": {"type": "number", "minimum": 0,
               "description": "preserve: jar volume in ml for the acid to add to tomatoes / figs (0 or omitted: "
                              "500)"},
    "tested_recipe": {"type": "boolean", "default": False,
                      "description": "preserve: the user follows a tested recipe (pickles of low-acid vegetables)"},
}
SAFETY_OPERATIONS = {
    "cook_temperature": OperationSpec(
        "Minimum internal cooking temperature of a food category (poultry, ground meat, whole cuts, ham, fish, egg "
        "dishes, leftovers), from CarlEgid's copy of the USDA FSIS chart",
        _pick(SAFETY_PROPERTIES, ("food",), ("food",))),
    "storage": OperationSpec(
        "Refrigerator and freezer times of a food category, from CarlEgid's copy of the FoodSafety.gov chart",
        _pick(SAFETY_PROPERTIES, ("food",), ("food",))),
    "rules": OperationSpec("The general rules (fridge / freezer temperatures, the 2-hour rule, thawing, reheating)",
                           _object({})),
    "preserve": OperationSpec(
        "Home-preserving verdict for a food and method (SAFE, SAFE WITH CONDITIONS, ACID REQUIRED, UNKNOWN or UNSAFE "
        "- REFUSED) by CarlEgid's botulism rules; no processing times",
        _pick(SAFETY_PROPERTIES, ("food", "method", "ph", "acid_added", "altitude_m", "jar_ml", "tested_recipe"),
              ("method",))),
}
SAFETY_DESCRIPTION = (
    "Food-safety lookups in reference tables built into CarlEgid (transcribed from USDA FSIS / FoodSafety.gov charts, "
    "the USDA Complete Guide to Home Canning / NCHFP and the Italian ISS botulism guidelines, cited in each answer): "
    "kind cook_temperature and storage (a food matched to a chart category by keywords; a food not in the chart is "
    "an error, not a guess), rules (general rules), preserve (a verdict for home-preserving a food with a method, by "
    "fixed botulism rules on acidity and method). An UNSAFE verdict comes with the instruction to refuse the method "
    "and the safe alternatives. It gives no canning processing times: those come from a tested recipe. Offline; "
    "writes nothing.")
SAFETY_SCHEMA = _object(SAFETY_PROPERTIES, ("kind",))

# --------------------------------------------------------------------------- food_nutrition
NUTRITION_DESCRIPTION = (
    "Nutrients of foods or a recipe, total and per portion, computed from the user's offline food-composition table "
    "(CREA, ANSES-CIQUAL, USDA FoodData Central CSV / folder, or any CSV with one food per row and values per 100 g): "
    "energy kcal, protein, fat, saturated fat, carbohydrate, sugars, fibre, salt and sodium when the table has them, "
    "plus the extra columns asked. Each food is matched to a table row by name (shown, so it can be corrected); "
    "volumes and pieces become grams through typical densities / piece weights, and a food with no weight is not "
    "counted. Without `table` it uses the setting cooking.food_table (or data/cooking/food_table.csv); with no "
    "table it says where to download one. Reads files only.")
NUTRITION_SCHEMA = _object({
    "items": {**INGREDIENTS, "description": "Foods with amounts: lines like '200 g farina' or objects {food, grams}"},
    "recipe": {"type": "string", "description": "A recipe file (formats of cooking_recipes): its ingredients are "
                                                "added, and its servings used when `servings` is not given"},
    "servings": {"type": "number", "description": "Portions, for the per-portion values (0, negative or omitted: "
                                                  "the recipe's servings, else no per-portion values)"},
    "table": {"type": "string", "description": "The food-composition table: a CSV file, or a FoodData Central CSV "
                                               "folder (food.csv, nutrient.csv, food_nutrient.csv)"},
    "nutrients": {"type": "array", "items": {"type": "string"},
                  "description": "Extra table columns to report: every column whose name contains one of these words"},
    "cup": CUP,
})

# --------------------------------------------------------------------------- cooking_recipes
RECIPES_DESCRIPTION = (
    "Reads recipes from files or folders (schema.org JSON-LD or a saved page, Cooklang .cook, Mealie JSON / zip, "
    "Paprika .paprikarecipe(s), text / Markdown) or from pasted text, and shows ingredients (parsed), steps, servings "
    "and the nutrition the source declares. Options: servings (scale to it), check (diet / allergen screening by "
    "ingredient name), pantry (rank the recipes by the share of ingredients in CarlEgid's pantry, with what is "
    "missing). Use cooking_recipe_page for a web address, cooking_export to write files, food_nutrition to compute "
    "nutrients. Reads only.")
RECIPES_SCHEMA = _object({
    "path": RECIPE_PATH, "paths": RECIPE_PATHS, "text": RECIPE_TEXT,
    "servings": {"type": "number", "minimum": 0,
                 "description": "Scale each recipe to this many servings (only recipes that state their servings; "
                                "0 = not scaled)"},
    "check": {**DIET_CHECK, "description": DIET_CHECK["description"] + "; an empty list = all 14 allergens"},
    "pantry": {"type": "boolean", "default": False,
               "description": "Rank the recipes by what CarlEgid's pantry holds (cooking_pantry)"},
    "staples": {"type": "array", "items": {"type": "string"},
                "description": "pantry: ingredients not counted (salt, oil...); without it the setting cooking.staples"},
    "limit": {"type": "integer", "minimum": 0,
              "description": "Most recipes read and shown; 0 or omitted: up to 200 are read and the first 20 shown"},
    "metric": {"type": "boolean", "default": False,
               "description": "When scaling: also rewrite cups / ounces as grams (through the density) or ml"},
})

# --------------------------------------------------------------------------- cooking_recipe_page
PAGE_DESCRIPTION = (
    "Reads one recipe from a web page the user gives: downloads the page (online, after the user's permission for "
    "recipe pages; up to 4 MB) and returns its schema.org Recipe data (ingredients, steps, servings, times) as JSON; "
    "when the page has none it uses recipe-scrapers when installed (availability: see doctor / capability "
    "discovery). For a page with no structured recipe, fetch_webpage gives its text. Cite the page. Writes nothing.")
PAGE_SCHEMA = _object({"url": {"type": "string", "description": "The page address (http:// or https://)"}}, ("url",))
PAGE_ANNOTATIONS = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=True)

# --------------------------------------------------------------------------- cooking_export
EXPORT_PROPERTIES = {
    "kind": {"type": "string", "enum": ["recipe", "meal_plan", "shopping_list"],
             "description": "What to write (each kind's arguments: find_tools 'cooking_export <kind>')"},
    "path": RECIPE_PATH, "paths": RECIPE_PATHS, "text": RECIPE_TEXT,
    "format": {"type": "string", "enum": ["cook", "jsonld", "md"], "default": "cook",
               "description": "recipe: Cooklang .cook, schema.org .jsonld or Markdown .md"},
    "servings": {"type": "number", "minimum": 0,
                 "description": "recipe: scale to it; meal_plan: servings per meal (0 or omitted: 2); shopping_list: "
                                "each recipe scaled to it (0 or omitted: as written)"},
    "days": {"type": "integer", "minimum": 0, "maximum": 31, "default": 7,
             "description": "meal_plan: days to plan, 1-31 (0 = 7)"},
    "meals": {"type": "array", "items": {"type": "string"}, "default": ["lunch", "dinner"],
              "description": "meal_plan: the meals of each day"},
    "start": {"type": "string", "format": "date", "description": "meal_plan: first day, YYYY-MM-DD (today when not "
                                                                 "given)"},
    "check": {**DIET_CHECK, "description": "meal_plan: keep only recipes that pass; " + DIET_CHECK["description"]},
    "use_pantry": {"type": "boolean", "default": False,
                   "description": "meal_plan / shopping_list: subtract what CarlEgid's pantry holds from the list"},
    "seed": {"type": "integer", "default": 0, "description": "meal_plan: rotates the order the recipes are used in"},
}
_SOURCES = ("path", "paths", "text")
EXPORT_OPERATIONS = {
    "recipe": OperationSpec("Each recipe read (up to 20) written as a new .cook, .jsonld or .md file",
                            _pick(EXPORT_PROPERTIES, _SOURCES + ("format", "servings"))),
    "meal_plan": OperationSpec(
        "A plan rotating the recipes over days x meals (meal_plan.md) and its shopping list (.md and .csv)",
        _pick(EXPORT_PROPERTIES, _SOURCES + ("days", "meals", "servings", "start", "check", "use_pantry", "seed"))),
    "shopping_list": OperationSpec("The summed shopping list of the recipes (.md and .csv)",
                                   _pick(EXPORT_PROPERTIES, _SOURCES + ("servings", "use_pantry"))),
}
EXPORT_DESCRIPTION = (
    "Writes NEW files in the chat's outputs folder (never replaces one) from recipes read from path / paths / text: "
    "kind recipe (each recipe as Cooklang, JSON-LD or Markdown, optionally scaled), meal_plan (a plan rotating the "
    "recipes over days and meals, with optional diet / allergen filtering, plus its shopping list) or shopping_list "
    "(the ingredients of the recipes summed, as .md and .csv). use_pantry subtracts what CarlEgid's pantry holds. To "
    "only read or check recipes use cooking_recipes. Offline.")
EXPORT_SCHEMA = _object(EXPORT_PROPERTIES, ("kind",))
EXPORT_ANNOTATIONS = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                     open_world_hint=False)

# --------------------------------------------------------------------------- cooking_pantry
PANTRY_ITEM = {
    "type": "object",
    "description": "One item: name, or a barcode looked up on Open Food Facts (online, with permission)",
    "properties": {
        "name": {"type": "string", "description": "The food"},
        "quantity": {"type": "number", "description": "Amount in `unit` (none = not counted)"},
        "unit": {"type": "string", "description": "Kitchen unit, e.g. 'g', 'l', 'cup'; empty = pieces"},
        "expiry": {"type": "string", "description": "Expiry date YYYY-MM-DD (DD/MM/YYYY, DD.MM.YYYY also read)"},
        "location": {"type": "string", "description": "Where it is kept, e.g. 'fridge'"},
        "barcode": {"type": "string", "description": "EAN / UPC digits"},
        "notes": {"type": "string", "description": "Free notes"},
    },
}
PANTRY_PROPERTIES = {
    "action": {"type": "string", "enum": ["list", "expiring", "add", "barcode", "use", "remove", "import_csv",
                                          "export_csv"],
               "description": "What to do (each action's arguments: find_tools 'cooking_pantry <action>')"},
    "items": {"type": "array", "items": PANTRY_ITEM,
              "description": "add: the items (same name, unit and expiry as a stored item = quantities added)"},
    "days": {"type": "integer", "minimum": 0,
             "description": "expiring: the window in days (0 or omitted: the setting cooking.expiry_warning_days)"},
    "name": {"type": "string", "description": "use: the food to take from the pantry"},
    "quantity": {"type": "number", "minimum": 0,
                 "description": "use: amount taken, earliest expiry first (0 takes nothing; omitted = the first "
                                "matching item is removed)"},
    "unit": {"type": "string", "description": "use: unit of quantity (converted between compatible units)"},
    "id": {"type": "string", "description": "remove: the item's id (as listed)"},
    "path": {"type": "string", "description": "import_csv: the user's pantry CSV (read only; Italian or English "
                                              "column names)"},
    "barcode": {"type": "string", "description": "barcode: the product's 8-14 digit barcode"},
}
PANTRY_OPERATIONS = {
    "list": OperationSpec("Every pantry item", _object({})),
    "expiring": OperationSpec("Items expiring within `days` or already expired",
                              _pick(PANTRY_PROPERTIES, ("days",))),
    "add": OperationSpec("Add items (a barcode without a name is looked up online)",
                         _pick(PANTRY_PROPERTIES, ("items",))),
    "barcode": OperationSpec("Look up a product on Open Food Facts (online, nothing stored)",
                             _pick(PANTRY_PROPERTIES, ("barcode",), ("barcode",))),
    "use": OperationSpec("Take an amount of a food, earliest expiry first; used-up items leave the pantry",
                         _pick(PANTRY_PROPERTIES, ("name", "quantity", "unit"), ("name",))),
    "remove": OperationSpec("Remove one item by id", _pick(PANTRY_PROPERTIES, ("id",), ("id",))),
    "import_csv": OperationSpec("Add the rows of the user's CSV (the file is only read)",
                                _pick(PANTRY_PROPERTIES, ("path",), ("path",))),
    "export_csv": OperationSpec("Write the pantry as a new CSV in the chat's outputs folder", _object({})),
}
PANTRY_DESCRIPTION = (
    "The pantry CarlEgid keeps on this computer (<data_dir>/cooking/pantry.csv; each change keeps the previous version "
    "as pantry.prev.csv): list, expiring, add, use (takes an amount, earliest expiry first), remove, import_csv (adds "
    "the rows of the user's CSV, which is only read), export_csv (a new file in the chat's outputs folder), barcode "
    "(product data from Open Food Facts: online, with the user's permission; only the barcode is sent). "
    "cooking_recipes pantry=true and cooking_export use_pantry read it.")
PANTRY_SCHEMA = _object(PANTRY_PROPERTIES, ("action",))
PANTRY_ANNOTATIONS = ToolAnnotations(read_only_hint=False, idempotent_hint=False, open_world_hint=True)
