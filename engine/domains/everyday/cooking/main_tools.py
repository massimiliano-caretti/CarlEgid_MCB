"""
The Cooking & Nutrition agent's main-loop tools (cooking.md `main_tools`, I217 M2 g): cooking_convert and
cooking_food_safety, and the base class every cooking tool shares (engine/domains/everyday/cooking/tools.py imports
them from here). Kept apart so that creating the main-loop tools at startup imports this module only, not the
recipe readers, the pantry, the HTTP client and the exports; units and safety tables load when a tool runs.
"""

from __future__ import annotations

from engine.domains.everyday.cooking import CookingError
from engine.domains.everyday.cooking import tool_schemas as ts
from engine.domains.framework.domain_tool import DomainTool, finish, to_json
from engine.tools.framework.base import ToolContext, ToolResult


def _ingredients(values) -> list:
    """Ingredient lines or objects -> units.Ingredient."""
    from engine.domains.everyday.cooking.units import Ingredient, parse_ingredient, unit_of

    items = []
    for value in values or []:
        if isinstance(value, dict):
            name = str(value.get("food") or value.get("name") or value.get("ingredient") or "")
            if value.get("grams") is not None:
                items.append(Ingredient(text=f"{value['grams']} g {name}", name=name, quantity=float(value["grams"]),
                                        unit="g"))
                continue
            quantity = value.get("quantity")
            items.append(Ingredient(text=str(value.get("text") or name), name=name,
                                    quantity=float(quantity) if quantity not in (None, "") else None,
                                    unit=unit_of(value.get("unit") or "")))
        elif str(value).strip():
            items.append(parse_ingredient(str(value)))
    return items


class _CookingTool(DomainTool):
    group = "files"
    owner_only = True


# --------------------------------------------------------------------------- #
# Conversions and scaling (main loop + agent)
# --------------------------------------------------------------------------- #

class CookingConvertTool(_CookingTool):
    name = "cooking_convert"
    read_only = True
    description = ts.CONVERT_DESCRIPTION
    input_schema = ts.CONVERT_SCHEMA
    operations = ts.CONVERT_OPERATIONS
    operation_key = "kind"
    annotations = ts.OFFLINE_READ

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.cooking import units

        kind = str(arguments.get("kind") or "")
        cup = str(arguments.get("cup") or "us")
        try:
            if kind == "convert":
                result = units.convert(float(arguments.get("amount")), str(arguments.get("from_unit") or ""),
                                       str(arguments.get("to_unit") or ""), str(arguments.get("ingredient") or ""),
                                       arguments.get("density_g_per_ml"), cup)
                return finish(context, to_json(result))
            if kind == "temperature":
                return finish(context, to_json(units.temperature(float(arguments.get("value")),
                                                                str(arguments.get("scale") or "C"),
                                                                bool(arguments.get("fan")))))
            if kind == "scale":
                factor = arguments.get("factor")
                if factor is None:
                    before, after = arguments.get("from_servings"), arguments.get("to_servings")
                    if not before or not after:
                        raise CookingError("give factor, or from_servings and to_servings")
                    factor = float(after) / float(before)
                rows, notes = units.scale(_ingredients(arguments.get("ingredients")), float(factor),
                                          bool(arguments.get("metric")), cup)
                text = "\n".join(["Scaled ingredients (x" + units.fmt(float(factor)) + "):"]
                                 + ["- " + units.ingredient_text(row) for row in rows] + notes)
                return finish(context, text)
        except (CookingError, ValueError, TypeError) as exc:
            return ToolResult.failure(f"cooking_convert {kind}: {exc}")
        return ToolResult.failure("kind: convert, scale or temperature")


# --------------------------------------------------------------------------- #
# Food safety and preserves (main loop + agent)
# --------------------------------------------------------------------------- #

class CookingFoodSafetyTool(_CookingTool):
    name = "cooking_food_safety"
    read_only = True
    description = ts.SAFETY_DESCRIPTION
    input_schema = ts.SAFETY_SCHEMA
    operations = ts.SAFETY_OPERATIONS
    operation_key = "kind"
    annotations = ts.OFFLINE_READ

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.cooking import safety

        kind = str(arguments.get("kind") or "")
        food = str(arguments.get("food") or "")
        try:
            if kind == "rules":
                return finish(context, "\n".join(f"- {r}" for r in safety.GENERAL_RULES) + f"\nSource: {safety.FSIS}")
            if kind == "cook_temperature":
                return finish(context, to_json(safety.cook_temperature(food)))
            if kind == "storage":
                return finish(context, to_json(safety.storage_time(food)))
            if kind == "preserve":
                result = safety.preserve_check(
                    food, str(arguments.get("method") or ""),
                    float(arguments["ph"]) if arguments.get("ph") is not None else None,
                    bool(arguments.get("acid_added")), float(arguments.get("altitude_m") or 0),
                    float(arguments.get("jar_ml") or 0), bool(arguments.get("tested_recipe")))
                if result["verdict"].startswith("UNSAFE"):
                    result["instruction"] = ("Refuse this method: do not give steps, times or tips for it; explain the "
                                             "botulism risk and offer the safe alternatives listed.")
                return finish(context, to_json(result))
        except (CookingError, ValueError, TypeError) as exc:
            return ToolResult.failure(f"cooking_food_safety {kind}: {exc}")
        return ToolResult.failure("kind: cook_temperature, storage, rules or preserve")
