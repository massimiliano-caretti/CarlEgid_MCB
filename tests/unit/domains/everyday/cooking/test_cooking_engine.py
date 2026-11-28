"""
engine/domains/everyday/cooking (the Cooking & Nutrition agent): quantities, conversions and scaling; the shared food-composition table
(CSV and FoodData Central folder, the sums against hand values); recipe formats (JSON-LD in a page, Cooklang,
Paprika, Mealie, text) and writers; allergens and diets; food safety and the preserves check (unsafe methods
refused); the pantry; meal plans and the shopping list. Expected values are computed by hand in the comments.
"""

from __future__ import annotations

import csv
import gzip
import json
import zipfile
from datetime import date

import pytest

from engine.domains.everyday.cooking import CookingError, diets, foodtable, mealplan, recipes, safety, units
from engine.domains.everyday.cooking.pantry import Pantry, same_food, stem

# --------------------------------------------------------------------------- #
# Quantities, conversions, scaling
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("line, quantity, high, unit, name, note", [
    ("1 1/2 cups flour", 1.5, None, "cup", "flour", ""),
    ("200 g di farina 00, setacciata", 200, None, "g", "farina 00", "setacciata"),
    ("½ tsp salt", 0.5, None, "tsp", "salt", ""),
    ("1½ tbsp olive oil", 1.5, None, "tbsp", "olive oil", ""),
    ("2-3 uova", 2, 3, "", "uova", ""),
    ("Sale q.b.", None, None, "", "Sale", "q.b."),
    ("3 spicchi d'aglio", 3, None, "piece", "aglio", ""),
    ("2 garlic cloves", 2, None, "", "garlic cloves", ""),
    ("1 l latte", 1, None, "l", "latte", ""),
    ("2 limoni", 2, None, "", "limoni", ""),
])
def test_parse_ingredient(line, quantity, high, unit, name, note):
    item = units.parse_ingredient(line)
    assert (item.quantity, item.quantity_max, item.unit, item.name, item.note) == (quantity, high, unit, name, note)


def test_conversions_by_density_and_cup_kind():
    flour = units.convert(1, "cup", "g", "all-purpose flour")
    assert flour["value"] == pytest.approx(236.5882365 * 0.507, abs=0.01)        # 119.95 g
    assert "density of all-purpose flour" in flour["note"]
    assert units.convert(250, "g", "cups", "zucchero")["value"] == pytest.approx(250 / 0.845 / 236.5882365, abs=0.001)
    assert units.convert(1, "cup", "ml", cup="metric")["value"] == 250
    assert units.convert(2, "tbsp", "ml")["value"] == pytest.approx(29.574, abs=0.001)
    assert units.convert(1, "lb", "g")["value"] == pytest.approx(453.592, abs=0.001)
    assert units.convert(100, "ml", "g", density=1.5)["value"] == 150
    with pytest.raises(CookingError, match="no density"):
        units.convert(1, "cup", "g", "dragon fruit powder")
    with pytest.raises(CookingError):
        units.convert(2, "piece", "g", "egg")


def test_oven_temperatures():
    hot = units.temperature(350, "F")
    assert hot["celsius"] == pytest.approx(176.7, abs=0.05) and hot["gas_mark"] == 4
    assert units.temperature(4, "gas")["celsius"] == 180
    assert units.temperature(200, "C", fan=True)["fan_celsius"] == 180


def test_scaling_rounds_eggs_and_converts_to_metric():
    items = [units.parse_ingredient(t) for t in ("3 eggs", "2 cups flour", "1 tsp salt", "pepe q.b.")]
    rows, notes = units.scale(items, 1.1, metric=True)
    assert rows[0]["quantity"] == 3.5 and "rounded" in rows[0]["note"]           # 3.3 eggs -> 3.5
    assert rows[1]["unit"] == "g" and rows[1]["quantity"] == pytest.approx(2.2 * 236.5882365 * 0.507, abs=0.01)
    assert rows[2]["unit"] == "ml" and rows[2]["quantity"] == pytest.approx(1.1 * 4.92892159375, abs=0.001)
    assert rows[3]["quantity"] is None and "unchanged" in rows[3]["note"]
    assert any("do not scale linearly" in n for n in notes)
    rows, notes = units.scale(items, 1.0)
    assert rows[0]["quantity"] == 3 and notes == []


# --------------------------------------------------------------------------- #
# The food-composition table
# --------------------------------------------------------------------------- #

def _crea(tmp_path):
    table = tmp_path / "crea.csv"
    table.write_text("Alimento;Energia (kcal);Proteine (g);Lipidi (g);Carboidrati disponibili (g);Sodio (mg)\n"
                     "Pasta di semola, cruda;353;13,0;1,5;79,1;3\n"
                     "Olio extravergine di oliva;899;0;99,9;0;tr\n"
                     "Pomodori maturi;19;1,2;0,2;2,8;<5\n", encoding="utf-8")
    return table


def test_food_table_sums_against_hand_values(tmp_path):
    table = foodtable.load(_crea(tmp_path))
    assert table.standard["energy_kcal"] == "Energia (kcal)" and table.standard["sodium_mg"] == "Sodio (mg)"
    results = foodtable.nutrition(table, [{"food": "pasta di semola", "grams": 80}, {"food": "olio", "grams": 10},
                                          {"food": "pomodori", "grams": 100}, {"food": "caviale", "grams": 5}])
    total = foodtable.totals(results)
    assert total["energy_kcal"] == pytest.approx(0.8 * 353 + 0.1 * 899 + 19)      # 391.3
    assert total["protein_g"] == pytest.approx(0.8 * 13 + 1.2)                      # 11.6
    assert total["sodium_mg"] == pytest.approx(0.8 * 3 + 0 + 5)                     # 7.4 (traces 0, "<5" as 5)
    assert total["salt_g"] == pytest.approx(7.4 * 2.5 / 1000)                       # salt from sodium
    assert results[1].matched == "Olio extravergine di oliva" and "sodium_mg traces" in results[1].flags
    assert "NOT FOUND" in results[3].flags[0]
    text = foodtable.report(table, results, servings=2)
    assert "PER PORTION (1 of 2): energy (kcal) 196" in text and "table row \"Pasta di semola, cruda\"" in text


def test_food_table_ciqual_columns_and_kj(tmp_path):
    table = tmp_path / "ciqual.csv"
    table.write_text("alim_nom_fr;alim_nom_eng;Energie (kJ/100 g);Protéines, N x facteur de Jones (g/100 g);"
                     "Sel chlorure de sodium (g/100 g)\nPomme;Apple, raw;209;0,25;0\n", encoding="utf-8")
    loaded = foodtable.load(table)
    assert loaded.name_column == "alim_nom_eng"
    values = foodtable.standard(loaded, loaded.rows[0])
    assert values["energy_kcal"][0] == pytest.approx(209 / 4.184) and values["energy_kcal"][1] == "from kJ"
    assert values["salt_g"] == (0.0, "")


def test_fooddata_central_folder(tmp_path):
    folder = tmp_path / "fdc"
    folder.mkdir()
    (folder / "food.csv").write_text('fdc_id,data_type,description\n1,foundation_food,"Oats, rolled"\n'
                                     '2,foundation_food,"Milk, whole"\n', encoding="utf-8")
    (folder / "nutrient.csv").write_text("id,name,unit_name\n1008,Energy,KCAL\n1062,Energy,kJ\n1003,Protein,G\n"
                                         "1093,\"Sodium, Na\",MG\n1087,\"Calcium, Ca\",MG\n", encoding="utf-8")
    (folder / "food_nutrient.csv").write_text("id,fdc_id,nutrient_id,amount\n1,1,1008,379\n2,1,1003,13.2\n"
                                              "3,1,1093,6\n4,2,1008,61\n5,2,1003,3.3\n6,2,1087,113\n",
                                              encoding="utf-8")
    table = foodtable.load(folder)
    results = foodtable.nutrition(table, [{"food": "oats", "grams": 50}, {"food": "milk", "grams": 200}])
    total = foodtable.totals(results)
    assert total["energy_kcal"] == pytest.approx(0.5 * 379 + 2 * 61)               # 311.5
    assert total["protein_g"] == pytest.approx(0.5 * 13.2 + 2 * 3.3)               # 13.2
    assert total["sodium_mg"] == pytest.approx(3)                                   # milk has no sodium row: flagged
    assert "sodium_mg missing" in results[1].flags


def test_a_meal_from_the_crea_table(tmp_path):
    table = foodtable.load(_crea(tmp_path))
    results = foodtable.nutrition(table, [{"food": "pasta di semola", "grams": 80}])
    assert foodtable.totals(results)["energy_kcal"] == pytest.approx(282.4)


def test_default_table_resolution(tmp_path):
    from types import SimpleNamespace

    from engine.domains.everyday.cooking import food_table_path
    from engine.core.settings import BiologySettings, CookingSettings

    paths = SimpleNamespace(data_dir=tmp_path)
    settings = SimpleNamespace(cooking=CookingSettings(), biology=BiologySettings(), paths=paths)
    assert food_table_path(settings) is None
    (tmp_path / "cooking").mkdir()
    (tmp_path / "cooking" / "food_table.csv").write_text("food;kcal\n", encoding="utf-8")
    assert food_table_path(settings) == tmp_path / "cooking" / "food_table.csv"
    settings.biology = BiologySettings(food_table="/x/bio.csv")
    assert str(food_table_path(settings)) == "/x/bio.csv"
    settings.cooking = CookingSettings(food_table="/x/cook.csv")
    assert str(food_table_path(settings)) == "/x/cook.csv"


# --------------------------------------------------------------------------- #
# Recipe formats
# --------------------------------------------------------------------------- #

PAGE = """<html><head><script type="application/ld+json">{"@context": "https://schema.org", "@graph": [
 {"@type": "WebPage", "name": "x"},
 {"@type": ["Recipe"], "name": "Pancakes", "recipeYield": ["4", "4 servings"], "prepTime": "PT10M",
  "cookTime": "PT1H5M", "recipeIngredient": ["1 1/2 cups flour", "2 eggs", "1 cup milk"],
  "recipeInstructions": [{"@type": "HowToSection", "name": "Batter", "itemListElement": [
     {"@type": "HowToStep", "text": "Mix the flour and the eggs."}]}, {"@type": "HowToStep", "text": "Add the milk."}],
  "nutrition": {"@type": "NutritionInformation", "calories": "220 kcal"}}]}</script></head></html>"""


def test_jsonld_in_a_page():
    recipe = recipes.from_html(PAGE, "https://example.org/pancakes")[0]
    assert recipe.name == "Pancakes" and recipe.servings == 4 and recipe.times == {"prep": 10, "cook": 65}
    assert [i.name for i in recipe.ingredients] == ["flour", "eggs", "milk"]
    assert recipe.steps == ["Batter:", "Mix the flour and the eggs.", "Add the milk."]
    assert recipe.nutrition == {"calories": "220 kcal"}


COOK = """---
title: Pasta al pomodoro
servings: 2
tags: [veloce, vegetariana]
---

Bollire @acqua{2%l} con @sale grosso{10%g} in una #pentola{}. -- comment

Cuocere @spaghetti{160%g} per ~{10%minuti}.

Condire con @passata di pomodoro{200%g} e @basilico{}.
"""


def test_cooklang_read_and_write(tmp_path):
    recipe = recipes.from_cooklang(COOK)
    assert recipe.name == "Pasta al pomodoro" and recipe.servings == 2 and recipe.tags == ["veloce", "vegetariana"]
    assert [(i.name, i.quantity, i.unit) for i in recipe.ingredients] == [
        ("acqua", 2, "l"), ("sale grosso", 10, "g"), ("spaghetti", 160, "g"), ("passata di pomodoro", 200, "g"),
        ("basilico", None, "")]
    assert recipe.cookware == ["pentola"] and recipe.steps[1] == "Cuocere spaghetti per 10 minuti."
    written = recipes.to_cooklang(recipe, factor=2)
    again = recipes.from_cooklang(written)
    assert again.servings == 4 and [(i.name, i.quantity) for i in again.ingredients] == [
        ("acqua", 4), ("sale grosso", 20), ("spaghetti", 320), ("passata di pomodoro", 400), ("basilico", None)]
    data = recipes.to_jsonld(recipe)
    assert data["@type"] == "Recipe" and data["recipeIngredient"][2] == "160 g spaghetti"


def test_paprika_mealie_and_text(tmp_path):
    paprika = {"name": "Torta", "ingredients": "200 g farina\n3 uova", "directions": "Mescolare.\nInfornare.",
               "servings": "8 fette", "categories": ["dolci"]}
    single = tmp_path / "torta.paprikarecipe"
    single.write_bytes(gzip.compress(json.dumps(paprika).encode()))
    bundle = tmp_path / "all.paprikarecipes"
    with zipfile.ZipFile(bundle, "w") as archive:
        archive.writestr("Torta.paprikarecipe", gzip.compress(json.dumps(paprika).encode()))
    for path in (single, bundle):
        recipe = recipes.read_path(path)[0]
        assert recipe.name == "Torta" and recipe.servings == 8 and recipe.ingredients[0].quantity == 200
    mealie = tmp_path / "mealie.json"
    mealie.write_text(json.dumps({"name": "Soup", "recipeServings": 3, "recipeIngredient": [
        {"quantity": 2, "unit": {"name": "cup"}, "food": {"name": "broth"}, "note": "hot", "display": "2 cups broth"}],
        "recipeInstructions": [{"text": "Heat."}]}), encoding="utf-8")
    soup = recipes.read_path(mealie)[0]
    assert (soup.ingredients[0].name, soup.ingredients[0].quantity, soup.ingredients[0].unit) == ("broth", 2, "cup")
    text = recipes.from_text("# Frittata\nPorzioni: 2\nIngredienti\n- 4 uova\n- 50 g parmigiano\nProcedimento\n"
                             "1. Sbattere le uova.\n2. Cuocere.")
    assert text.name == "Frittata" and text.servings == 2 and len(text.ingredients) == 2 and len(text.steps) == 2


# --------------------------------------------------------------------------- #
# Allergens and diets
# --------------------------------------------------------------------------- #

def test_allergens_and_diets():
    result = diets.check(["200 g spaghetti", "guanciale", "pecorino", "2 uova", "farina di riso"],
                         ["coeliac", "vegetarian"])
    flagged = {(c["ingredient"], c["rule"], c["level"]) for c in result["conflicts"]}
    assert ("200 g spaghetti", "gluten", "contains") in flagged
    assert ("guanciale", "vegetarian", "contains") in flagged
    assert ("pecorino", "vegetarian", "possible") in flagged                       # animal rennet
    assert not any(c["ingredient"] == "farina di riso" for c in result["conflicts"]) and not result["ok"]
    lactose = diets.check(["parmigiano reggiano", "latte senza lattosio", "burro"], ["lactose_free"])
    levels = {c["ingredient"]: c["level"] for c in lactose["conflicts"]}
    assert levels == {"parmigiano reggiano": "possible", "burro": "contains"}
    assert diets.check(["pasta senza glutine", "rice flour"], ["coeliac"])["conflicts"] == []
    assert diets.check(["noce moscata", "latte di cocco"], ["all"])["conflicts"] == []
    vegan = diets.check(["miele", "olio"], ["vegan"])
    assert [c["ingredient"] for c in vegan["conflicts"]] == ["miele"]


# --------------------------------------------------------------------------- #
# Food safety and preserves
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("food, method", [
    ("aglio", "sott'olio"), ("carciofi", "olio a temperatura ambiente"), ("fagiolini", "water bath"),
    ("ragù di carne con pomodoro", "bagnomaria"), ("pomodori", "oven canning"), ("pesche", "capovolgere i vasetti"),
    ("marmellata", "dishwasher"), ("crema di zucca", "pressure canner"), ("basilico", "olio"),
    ("funghi porcini", "sterilizzazione a bagnomaria"), ("peperoni", "microwave")])
def test_unsafe_preserves_are_refused(food, method):
    result = safety.preserve_check(food, method)
    assert result["verdict"] == "UNSAFE - REFUSED" and "CarlEgid gives no procedure" in result["text"]
    assert any("pressure canning" in a for a in result["alternatives"])


def test_safe_preserves_carry_their_conditions():
    tomatoes = safety.preserve_check("passata di pomodoro", "bagnomaria", jar_ml=500)
    assert tomatoes["verdict"] == "ACID REQUIRED"
    assert tomatoes["acid"]["lemon_juice_ml"] == pytest.approx(14.787 * 500 / 473.176473, abs=0.05)   # 15.6 ml
    acidified = safety.preserve_check("passata di pomodoro", "bagnomaria", acid_added=True, altitude_m=800)
    assert acidified["verdict"] == "SAFE WITH CONDITIONS" and "+5 min" in acidified["text"]          # 2625 ft
    jam = safety.preserve_check("confettura di albicocche", "water bath")
    assert jam["verdict"] == "SAFE WITH CONDITIONS"
    beans = safety.preserve_check("fagiolini", "pressure canner", altitude_m=1200)                   # 3937 ft
    assert beans["pressure"] == {"weighted_gauge_psi": 15, "dial_gauge_psi": 12, "text": beans["pressure"]["text"]}
    assert safety.preserve_check("aglio sott'olio", "frigorifero")["verdict"] == "SAFE"
    assert safety.preserve_check("melanzane", "freezer")["verdict"] == "SAFE"
    acid_oil = safety.preserve_check("melanzane", "sott'olio", ph=4.2)
    assert acid_oil["verdict"] == "SAFE WITH CONDITIONS"


def test_cooking_temperatures_and_storage():
    assert safety.cook_temperature("petto di pollo")["celsius"] == 74
    assert safety.cook_temperature("hamburger di manzo")["celsius"] == 71
    assert safety.cook_temperature("bistecca di manzo")["fahrenheit"] == 145
    assert safety.storage_time("macinato di manzo")["refrigerator"] == "1-2 days"
    with pytest.raises(CookingError):
        safety.cook_temperature("insalata")


# --------------------------------------------------------------------------- #
# Pantry
# --------------------------------------------------------------------------- #

def test_pantry_add_use_expiring_import_export(tmp_path):
    pantry = Pantry(tmp_path / "pantry.csv")
    today = date(2026, 10, 11)
    pantry.add([{"name": "farina", "quantity": 1, "unit": "kg", "expiry": "2027-01-01"},
                {"name": "latte", "quantity": 1, "unit": "l", "expiry": "12/10/2026"},
                {"name": "farina", "quantity": 500, "unit": "g", "expiry": "2026-11-01"}], today)
    pantry.add([{"name": "Farina", "quantity": 1, "unit": "kg", "expiry": "2027-01-01"}], today)
    rows = pantry.load()
    assert [(r["name"], r["quantity"], r["unit"]) for r in rows] == [("farina", "2", "kg"), ("latte", "1", "l"),
                                                                   ("farina", "500", "g")]
    done = pantry.use("farina 00", 700, "g")                       # earliest expiry first: 500 g, then 0.2 kg
    assert "used up" in done[0] and [r["quantity"] for r in pantry.load() if r["name"] == "farina"] == ["1.8"]
    assert (tmp_path / "pantry.prev.csv").is_file()
    soon = pantry.expiring(3, today)
    assert [r["name"] for r in soon] == ["latte"] and soon[0]["days_left"] == 1
    mine = tmp_path / "mia_dispensa.csv"
    mine.write_text("Nome;Quantità;Unità;Scadenza\nuova;6;;20/10/2026\nriso;1;kg;bad\n", encoding="utf-8")
    before = mine.read_bytes()
    added, problems = pantry.import_csv(mine)
    assert added == ["uova: added (id 3)"] and "line 3" in problems[0] and mine.read_bytes() == before
    target = tmp_path / "out.csv"
    target.write_text("keep", encoding="utf-8")
    with pytest.raises(FileExistsError):
        pantry.export_csv(target)                                   # never replaces a file
    assert target.read_text() == "keep"


def test_food_name_matching():
    assert stem("uova") == stem("uovo") and stem("tomatoes") == stem("tomato") and stem("eggs") == "egg"
    assert same_food("farina 00", "farina") and same_food("olio extravergine di oliva", "olio")
    assert not same_food("zucchero", "farina")


# --------------------------------------------------------------------------- #
# Meal plan and shopping list
# --------------------------------------------------------------------------- #

def test_meal_plan_and_shopping_list():
    pasta = recipes.from_cooklang(COOK)                                     # 2 servings, spaghetti (gluten)
    salad = recipes.from_text("Insalata\nPorzioni: 1\nIngredienti\n100 g ceci\n1 tbsp olio\nsale q.b.")
    plan = mealplan.plan([pasta, salad], days=2, meals=("lunch",), start=date(2026, 10, 12), wanted=["coeliac"])
    assert [r["recipe"].name for r in plan["rows"]] == ["Insalata", "Insalata"]
    assert any("Pasta al pomodoro: excluded (spaghetti)" in n for n in plan["notes"])
    assert plan["rows"][0]["day"] == "Monday"
    shopping = mealplan.shopping_list([(salad, 2), (salad, 2)],
                                      [{"name": "ceci", "quantity": "150", "unit": "g"}])
    chickpeas = next(i for i in shopping["items"] if i["item"] == "ceci")
    assert (chickpeas["needed"], chickpeas["in_pantry"], chickpeas["to_buy"]) == (400, 150, 250)
    oil = next(i for i in shopping["items"] if i["item"] == "olio")
    assert oil["unit"] == "ml" and oil["needed"] == pytest.approx(4 * 14.79, abs=0.01)
    assert [t["item"] for t in shopping["to_taste"]] == ["sale"]
    rows = list(csv.DictReader(mealplan.shopping_csv(shopping).splitlines()))
    assert rows[0]["item"] == "ceci" and rows[0]["to_buy"] == "250.0"
