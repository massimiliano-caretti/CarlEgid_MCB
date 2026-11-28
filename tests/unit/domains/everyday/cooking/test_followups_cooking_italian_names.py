"""
Food tables with English names (CIQUAL alim_nom_eng, USDA) and Italian food names: when the name as written is not
found, its English lookup names from the curated offline list (engine/domains/everyday/cooking/data/food_terms_it_en.json) are tried
before the closest-name guess. Lookup only: the answer shows the matched table row and the English name that found
it; a name the table writes directly (an Italian CREA table) is matched as before, and an unknown food stays NOT FOUND.
"""

from __future__ import annotations

import json

import pytest

from engine.domains.everyday.cooking import foodtable

CIQUAL = ("alim_nom_fr;alim_nom_eng;Energie, Règlement UE N° 1169/2011 (kcal/100 g);Protéines, N x facteur de Jones "
          "(g/100 g);Lipides (g/100 g);Glucides (g/100 g);Sodium (mg/100 g)\n"
          "Riz blanc, cru;Rice, white, raw;354;7,5;0,9;79;5\n"
          "Riz blanc, cuit, non salé;Rice, white, cooked, unsalted;145;2,9;0,3;31,7;1\n"
          "Riz complet, cuit;Rice, brown, cooked;152;3,5;1,1;31;2\n"
          "Pomme de terre, bouillie;Potato, boiled;80;1,8;0,1;17;3\n"
          "Tomate, crue;Tomato, raw;19;0,9;0,3;2,5;5\n"
          "Poulet, filet, grillé;Chicken, breast, grilled;150;31;2,5;0;60\n"
          "Huile d'olive vierge extra;Olive oil, extra virgin;900;0;100;0;tr\n"
          "Lait demi-écrémé;Milk, semi-skimmed;46;3,3;1,6;4,8;40\n"
          "Oeuf, dur;Egg, hard-boiled;134;13;9;0,5;130\n"
          "Lentille, cuite;Lentils, cooked;125;10;0,5;17;2\n")


@pytest.fixture()
def table(tmp_path):
    path = tmp_path / "ciqual.csv"
    path.write_text(CIQUAL, encoding="utf-8")
    loaded = foodtable.load(path)
    assert loaded.name_column == "alim_nom_eng"
    return loaded


@pytest.mark.parametrize("italian, row", [
    ("riso bianco cotto", "Rice, white, cooked, unsalted"),
    ("Riso bianco crudo", "Rice, white, raw"),
    ("riso integrale cotto", "Rice, brown, cooked"),
    ("patate bollite", "Potato, boiled"),
    ("pomodori crudi", "Tomato, raw"),
    ("petto di pollo alla griglia", "Chicken, breast, grilled"),
    ("olio extravergine di oliva", "Olive oil, extra virgin"),
    ("latte parzialmente scremato", "Milk, semi-skimmed"),
    ("uova sode", "Egg, hard-boiled"),
    ("lenticchie cotte", "Lentils, cooked"),
])
def test_italian_names_find_the_english_row(table, italian, row):
    found, via = foodtable.find_food(italian, table.rows, table.name_column)
    assert found is not None and found["alim_nom_eng"] == row, (italian, via, foodtable.english_names(italian))
    assert via                                                       # found through an English lookup name


def test_report_shows_the_matched_row_and_the_lookup_name(table):
    results = foodtable.nutrition(table, [{"food": "riso bianco cotto", "grams": 200},
                                          {"food": "caviale", "grams": 10}])
    assert results[0].matched == "Rice, white, cooked, unsalted"
    assert foodtable.totals(results)["energy_kcal"] == pytest.approx(290)
    assert "NOT FOUND" in results[1].flags[0] and results[1].matched == ""
    text = foodtable.report(table, results)
    assert 'riso bianco cotto 200 g = table row "Rice, white, cooked, unsalted" (looked up in English as "rice white ' \
           'cooked"' in text


def test_english_names_and_direct_matches_are_unchanged(table):
    found, via = foodtable.find_food("rice, white, raw", table.rows, table.name_column)
    assert found["alim_nom_eng"] == "Rice, white, raw" and via == ""
    assert foodtable.english_names("caviale") == [] and foodtable.english_names("") == []


def test_term_list_is_curated_offline_data():
    data = json.loads(foodtable.FOOD_TERMS.read_text(encoding="utf-8"))
    terms = data["terms"]
    assert len(terms) >= 300 and all(isinstance(v, list) and v and all(isinstance(x, str) for x in v)
                                     for v in terms.values())
    for state in ("cotto", "crudo", "bollito", "fritto", "al forno", "alla griglia", "al vapore"):
        assert state in terms
    assert foodtable.english_names("Caffè") == ["coffee"]                  # accents removed
    assert foodtable.english_names("albicocche secche")[0] == "apricot dried"   # plural forms
