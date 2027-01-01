"""The cooking tools' schemas are the real contract under strict validation: the calls models make still pass, the
calls that cannot work are refused before the tool runs, and the operation catalogues match the tools' kinds."""

from __future__ import annotations

import pytest

from engine.domains.everyday.cooking.tools import (CookingConvertTool, CookingExportTool, CookingFoodSafetyTool,
                                                   CookingPantryTool, CookingRecipePageTool, CookingRecipesTool,
                                                   FoodNutritionTool)
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.operations import operation_specs


def _violations(tool, arguments):
    return tool_argument_check(tool, arguments, strict=True).violations


@pytest.mark.parametrize("tool, arguments", [
    (CookingConvertTool(), {"kind": "convert", "amount": "1", "from_unit": "cup", "to_unit": "g",
                            "ingredient": "flour"}),
    (CookingConvertTool(), {"kind": "temperature", "value": 180, "scale": "c", "fan": "true"}),
    (CookingConvertTool(), {"kind": "scale", "ingredients": ["2 eggs", {"food": "flour", "grams": 200}],
                            "from_servings": 4, "to_servings": 2, "metric": True}),
    (CookingFoodSafetyTool(), {"kind": "rules"}),
    (CookingFoodSafetyTool(), {"kind": "preserve", "food": "aglio", "method": "sott'olio"}),
    (CookingFoodSafetyTool(), {"kind": "preserve", "food": "pomodori", "method": "bagnomaria", "altitude_m": -20,
                               "jar_ml": 0}),
    (FoodNutritionTool(), {"items": ["160 g pasta", {"food": "sugar", "grams": 10}], "servings": 2}),
    (FoodNutritionTool(), {"items": "100 g pasta"}),
    (CookingRecipesTool(), {"path": "recipes", "check": [], "pantry": True, "servings": 4}),
    (CookingRecipePageTool(), {"url": "https://example.org/pancakes"}),
    (CookingExportTool(), {"kind": "meal_plan", "path": "r.cook", "days": 2, "servings": 2, "meals": "dinner"}),
    (CookingExportTool(), {"kind": "recipe", "text": "Ingredients\n200 g flour", "format": "MD"}),
    (CookingPantryTool(), {"action": "add", "items": [{"name": "latte", "quantity": "1", "unit": "l",
                                                       "expiry": "31/12/2026", "barcode": 8001234567890}]}),
    (CookingPantryTool(), {"action": "add"}),
    (CookingPantryTool(), {"action": "use", "name": "farina", "quantity": 200, "unit": "g"}),
    (CookingPantryTool(), {"action": "list"}),
])
def test_calls_models_make_still_validate(tool, arguments):
    assert _violations(tool, arguments) == []


@pytest.mark.parametrize("tool, arguments, missing", [
    (CookingConvertTool(), {"kind": "convert", "from_unit": "cup", "to_unit": "g"}, "amount"),
    (CookingConvertTool(), {"kind": "temperature"}, "value"),
    (CookingFoodSafetyTool(), {"kind": "cook_temperature"}, "food"),
    (CookingFoodSafetyTool(), {"kind": "preserve", "food": "aglio"}, "method"),
    (CookingPantryTool(), {"action": "remove"}, "id"),
    (CookingPantryTool(), {"action": "barcode"}, "barcode"),
    (CookingPantryTool(), {"action": "import_csv"}, "path"),
])
def test_calls_that_cannot_work_are_refused(tool, arguments, missing):
    problems = _violations(tool, arguments)
    assert problems and any(missing in problem for problem in problems)


def test_catalogues_cover_every_kind_and_annotations_are_facts():
    for tool, key in ((CookingConvertTool(), "kind"), (CookingFoodSafetyTool(), "kind"), (CookingExportTool(), "kind"),
                      (CookingPantryTool(), "action")):
        assert set(operation_specs(tool)) == set(tool.input_schema["properties"][key]["enum"])
        assert tool.operation_key == key
    assert CookingConvertTool().definition().annotations.to_mcp() == {
        "readOnlyHint": True, "idempotentHint": True, "openWorldHint": False}
    assert CookingRecipePageTool().definition().annotations.to_mcp()["openWorldHint"] is True
    pantry = CookingPantryTool().definition().annotations.to_mcp()
    assert pantry["openWorldHint"] is True and pantry["readOnlyHint"] is False
    export = CookingExportTool().definition().annotations.to_mcp()
    assert export["destructiveHint"] is False and export["openWorldHint"] is False


@pytest.mark.parametrize("tool, arguments", [            # values the code clamps, defaults or ignores
    (CookingExportTool(), {"kind": "meal_plan", "path": "r.cook", "days": 0, "servings": 0}),
    (CookingRecipesTool(), {"path": "recipes", "limit": 0, "servings": 0}),
    (FoodNutritionTool(), {"items": ["100 g pasta"], "servings": 0}),
    (FoodNutritionTool(), {"items": ["100 g pasta"], "servings": -2}),
    (CookingPantryTool(), {"action": "expiring", "days": 0}),
    (CookingPantryTool(), {"action": "use", "name": "farina", "quantity": 0}),
    (CookingFoodSafetyTool(), {"kind": "preserve", "food": "pomodori", "method": "bagnomaria", "ph": 15}),
    (CookingConvertTool(), {"kind": "temperature", "value": 350, "scale": "Fahrenheit"}),
])
def test_values_the_code_falls_back_on_pass(tool, arguments):
    assert _violations(tool, arguments) == []


@pytest.mark.parametrize("tool, arguments", [             # values the code rejects or that give a wrong result
    (CookingExportTool(), {"kind": "meal_plan", "path": "r.cook", "days": 40}),
    (CookingExportTool(), {"kind": "recipe", "path": "r.cook", "servings": -4}),
    (CookingConvertTool(), {"kind": "scale", "ingredients": ["2 eggs"], "factor": 0}),
    (CookingConvertTool(), {"kind": "convert", "amount": 1, "from_unit": "cup", "to_unit": "g",
                            "density_g_per_ml": -1}),
    (CookingFoodSafetyTool(), {"kind": "preserve", "food": "zucchine", "method": "bagnomaria", "ph": -1}),
    (CookingPantryTool(), {"action": "use", "name": "farina", "quantity": -100}),
    (CookingPantryTool(), {"action": "expiring", "days": -3}),
])
def test_values_the_code_rejects_stay_refused(tool, arguments):
    assert _violations(tool, arguments)
