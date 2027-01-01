"""
Allergens and diets of a recipe, by ingredient name (Italian and English): the 14 allergens of EU Regulation
1169/2011 Annex II and the diets coeliac (gluten-free), lactose-free, vegetarian and vegan.

A SCREENING, never a guarantee: a name says nothing about cross-contamination, the brand or the recipe of a
ready-made product. "contains" = the ingredient is the allergen; "possible" = it often contains it (soy sauce,
stock, wine vinegar...) or depends on the product. Ingredients written as free of it ("senza glutine",
"lactose-free", "gluten-free pasta") are not flagged. The labels and the certified products decide.
"""

from __future__ import annotations

import re
import unicodedata

CONTAINS, POSSIBLE = "contains", "possible"

# allergen -> label, [(level, pattern)] (matched on the lower-case, accent-free name, whole words)
ALLERGENS: dict[str, tuple[str, list[tuple[str, str]]]] = {
    "gluten": ("cereals containing gluten", [
        (CONTAINS, r"wheat|frumento|grano(?! saraceno)|semol[ae]|semolina|durum|spelt|farro|kamut|barley|orzo|rye|"
                   r"segale|triticale|couscous|cous cous|bulgur|seitan|panko|breadcrumbs?|pangrattato|pane|bread|"
                   r"brioche|pasta(?! di (?:riso|mais|legumi|ceci|lenticchie|mandorle|pistacchio|nocciole|acciughe|olive|sesamo))|spaghetti|penne|lasagn[ae]|tagliatelle|"
                   r"fettuccine|noodles|crackers?|biscott[io]|cookies?|malto|malt|pizza|piadin[ae]|flour|"
                   r"farina(?! di (?:riso|mais|mandorle|ceci|grano saraceno|castagne|cocco|lupini|tapioca|patate|"
                   r"sorgo|miglio|quinoa|amaranto|teff|nocciole|lenticchie|piselli|soia))|beer|birra"),
        (POSSIBLE, r"oats?|avena|soy sauce|salsa di soia|gnocchi|stock cubes?|dado|brodo|seasoning|gravy|"
                   r"baking powder|lievito per dolci|chocolate|cioccolato"),
    ]),
    "crustaceans": ("crustaceans", [(CONTAINS, r"shrimps?|prawns?|crabs?|lobsters?|crayfish|langoustines?|gamber\w*|"
                                               r"scampi|granchi\w*|aragost\w*|astic\w*|mazzancoll\w*|canocchi\w*")]),
    "eggs": ("eggs", [(CONTAINS, r"eggs?|uov[ao]|tuorl[io]|album[ei]|mayonnaise|maionese|meringu?e|meringh?[ae]|"
                                 r"frittata|carbonara")]),
    "fish": ("fish", [(CONTAINS, r"fish|salmon|tuna|cod|anchov(?:y|ies)|sardines?|mackerel|trout|sea bass|pesce|"
                                 r"salmone|tonno|merluzzo|baccala|stoccafisso|acciughe|alici|sardin[ae]|sgombro|"
                                 r"trota|branzino|spigola|orata|colatura|bottarga|fish sauce"),
                      (POSSIBLE, r"worcestershire|caesar dressing")]),
    "peanuts": ("peanuts", [(CONTAINS, r"peanuts?|arachid[ie]|noccioline")]),
    "soy": ("soybeans", [(CONTAINS, r"soy|soya|soia|tofu|tempeh|edamame|miso|tamari")]),
    "milk": ("milk and dairy (lactose)", [
        (CONTAINS, r"(?<!coconut )(?<!almond )(?<!oat )(?<!rice )(?<!soy )milk(?!\s+(?:of )?(?:coconut|almond))|"
                   r"latte(?! di (?:cocco|mandorla|mandorle|soia|riso|avena))|(?<!peanut )(?<!cocoa )(?<!almond )(?<!nut )butter(?!milk)(?! ?beans?)|"
                   r"burro(?! di (?:arachidi|cacao|cocco))|buttermilk|latticello|(?<!coconut )(?<!sour )cream(?! of tartar)|sour cream|panna|cheese|formaggi?o?|yogh?urt|"
                   r"ricotta|mozzarella|parmesan|parmigiano|grana|pecorino|mascarpone|gorgonzola|stracchino|"
                   r"besciamella|bechamel|whey|siero di latte|ghee|casein\w*|kefir|burrata|scamorza|fontina|provola|"
                   r"taleggio|crescenza|feta|cheddar|brie|camembert|emmental\w*|asiago|robiola|caciocavallo"),
    ]),
    "nuts": ("tree nuts", [(CONTAINS, r"almonds?|mandorl[ae]|hazelnuts?|nocciol[ae]|walnuts?|noci(?! moscata| di cocco)|"
                                      r"noce(?! moscata| di (?:cocco|burro))|cashews?|anacardi|pecans?|brazil nuts?|"
                                      r"pistachios?|pistacchi\w*|macadamia|marzipan|marzapane|frangipane|amaretti|"
                                      r"gianduia|nutella|praline|pralinato")]),
    "celery": ("celery", [(CONTAINS, r"celery|celeriac|sedano")]),
    "mustard": ("mustard", [(CONTAINS, r"mustard|senape|mostarda")]),
    "sesame": ("sesame", [(CONTAINS, r"sesame|sesamo|tahini|tahina|gomasio|hummus")]),
    "sulphites": ("sulphites (over 10 mg/kg)", [
        (CONTAINS, r"sulph?ites?|solfiti|wine|vino|marsala|porto|sherry"),
        (POSSIBLE, r"vinegar|aceto|dried apricots?|albicocche secche|raisins|uvetta|sultanas"),
    ]),
    "lupin": ("lupin", [(CONTAINS, r"lupin[ei]?|lupini")]),
    "molluscs": ("molluscs", [(CONTAINS, r"mussels?|cozze|clams?|vongole|oysters?|ostrich[ae]|squids?|calamar[io]|"
                                         r"totani|octopus|polpo|polipo|cuttlefish|seppi[ae]|scallops?|capesante|"
                                         r"snails?|lumache|escargots?|telline|fasolari")]),
}

MEAT = (r"beef|pork|chicken|turkey|lamb|veal|ham|bacon|prosciutto|pancetta|guanciale|salam[ei]|salami|salsicc\w*|"
        r"sausages?|mortadella|speck|bresaola|manzo|maiale|pollo|tacchino|agnello|vitello|coniglio|rabbit|duck|"
        r"anatra|meat|carne|macinato|ragu|chorizo|lardo|lard|strutto|gelatin[ae]?|colla di pesce|anchovy paste|"
        r"brodo di (?:carne|pollo|manzo)|chicken stock|beef stock")
MEAT_POSSIBLE = r"stock|brodo|dado|rennet|caglio|worcestershire|parmigiano|parmesan|grana|pecorino|gorgonzola"
VEGAN_EXTRA = r"honey|miele|beeswax|propoli"
# Flours with no gluten written in English ("rice flour"): removed before the gluten words are searched
GLUTEN_FREE_FLOURS = (r"(?:rice|corn|almond|chickpea|gram|buckwheat|coconut|potato|tapioca|cassava|sorghum|millet|"
                      r"teff|quinoa|chestnut|lupin|soy|soya)\s+flour|cornflour|cornstarch|corn starch")
# Aged hard cheeses with no lactose left (<0.1 g/100 g, as their consortia declare): fine on a lactose-free diet
LACTOSE_FREE_CHEESES = r"parmigiano(?: reggiano)?|parmesan|grana padano"
GLUTEN_FREE_WORDS = r"senza glutine|gluten[- ]free|certified gluten|certificat[ao] senza glutine"
LACTOSE_FREE_WORDS = r"senza lattosio|lactose[- ]free|delattosat\w*"

DIETS = {"coeliac": "gluten", "celiac": "gluten", "gluten_free": "gluten", "lactose_free": "lactose",
         "vegetarian": "vegetarian", "vegan": "vegan"}


def fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", str(text or "").lower())
                   if not unicodedata.combining(c))


def _search(pattern: str, text: str) -> str:
    match = re.search(rf"(?<!\w)(?:{pattern})(?!\w)", text)
    return match.group(0) if match else ""


def allergens_of(name: str) -> list[tuple[str, str, str]]:
    """[(allergen, level, matched word)] of one ingredient name."""
    text = fold(name)
    found = []
    for key, (_, rules) in ALLERGENS.items():
        if key == "gluten" and _search(GLUTEN_FREE_WORDS, text):
            continue
        searched = re.sub(GLUTEN_FREE_FLOURS, " ", text) if key == "gluten" else text
        for level, pattern in rules:
            word = _search(pattern, searched)
            if word:
                found.append((key, level, word))
                break
    return found


def check(ingredients: list[str], wanted: list[str]) -> dict:
    """
    wanted: diets (coeliac, lactose_free, vegetarian, vegan) and / or allergens (gluten, milk, nuts, ...; "all" = the
    14). Returns {"conflicts": [{ingredient, rule, level, word}], "checked": [...], "unknown": [...], "ok": bool}.
    """
    rules, unknown = [], []
    for raw in wanted or ["all"]:
        key = fold(raw).strip().replace("-", "_").replace(" ", "_")
        key = {"senza_glutine": "coeliac", "celiachia": "coeliac", "senza_lattosio": "lactose_free",
               "vegetariano": "vegetarian", "vegano": "vegan", "lactose": "lactose_free", "dairy": "milk",
               "tree_nuts": "nuts", "frutta_a_guscio": "nuts", "glutine": "gluten", "latte": "milk",
               "uova": "eggs", "pesce": "fish", "arachidi": "peanuts", "soia": "soy", "sedano": "celery",
               "senape": "mustard", "sesamo": "sesame", "solfiti": "sulphites", "lupini": "lupin",
               "molluschi": "molluscs", "crostacei": "crustaceans", "sulfites": "sulphites"}.get(key, key)
        if key == "all":
            rules += list(ALLERGENS)
        elif key in DIETS:
            rules.append(DIETS[key])
        elif key in ALLERGENS:
            rules.append(key)
        else:
            unknown.append(raw)
    rules = list(dict.fromkeys(rules))
    conflicts = []
    for ingredient in ingredients:
        text = fold(ingredient)
        hits = {key: (level, word) for key, level, word in allergens_of(ingredient)}
        for rule in rules:
            if rule == "lactose" and "milk" in hits and not _search(LACTOSE_FREE_WORDS, text):
                level, word = hits["milk"]
                if _search(LACTOSE_FREE_CHEESES, text):
                    level, word = POSSIBLE, word + " (aged hard cheese: no lactose left, as its consortium declares)"
                conflicts.append({"ingredient": ingredient, "rule": rule, "level": level, "word": word})
            elif rule in ALLERGENS and rule in hits:
                level, word = hits[rule]
                conflicts.append({"ingredient": ingredient, "rule": rule, "level": level, "word": word})
            elif rule in ("vegetarian", "vegan"):
                word = _search(MEAT, text) or next((w for k, (lv, w) in hits.items()
                                                    if k in ("fish", "crustaceans", "molluscs")), "")
                if word:
                    conflicts.append({"ingredient": ingredient, "rule": rule, "level": CONTAINS, "word": word})
                    continue
                if rule == "vegan":
                    word = _search(VEGAN_EXTRA, text) or next((w for k, (lv, w) in hits.items()
                                                               if k in ("milk", "eggs")), "")
                    if word:
                        conflicts.append({"ingredient": ingredient, "rule": rule, "level": CONTAINS, "word": word})
                        continue
                word = _search(MEAT_POSSIBLE, text)
                if word:
                    conflicts.append({"ingredient": ingredient, "rule": rule, "level": POSSIBLE,
                                      "word": word + " (stock / animal rennet: check the product)"})
    return {"checked": rules, "unknown": unknown, "conflicts": conflicts,
            "ok": not any(c["level"] == CONTAINS for c in conflicts)}


def report(result: dict, title: str = "") -> str:
    lines = [f"Allergen / diet check{' of ' + title if title else ''}: " + ", ".join(result["checked"])]
    if result["unknown"]:
        lines.append("Not known (ignored): " + ", ".join(result["unknown"]))
    if not result["conflicts"]:
        lines.append("No ingredient flagged by name.")
    for conflict in result["conflicts"]:
        lines.append(f"- {conflict['ingredient']}: {conflict['level'].upper()} {conflict['rule']} "
                     f"(\"{conflict['word']}\")")
    lines.append("Screening by ingredient names only: read the labels (cross-contamination, ready-made products); "
                 "for coeliac disease use certified gluten-free products.")
    return "\n".join(lines)
