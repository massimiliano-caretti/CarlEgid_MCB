"""
Engine side of the "Cooking & Nutrition" agent (engine/domains/everyday/cooking/agent.py, the tools in
engine/domains/everyday/cooking/tools.py). Every number is computed here, never by the model.

  units      quantities written in recipes ("1 1/2 cups", "200 g", "½ tsp"), unit conversion (cups / spoons <-> grams
             through the density of the ingredient), recipe scaling, oven temperatures (°C, °F, gas mark)
  foodtable  THE offline food-composition table of CarlEgid (CREA, ANSES-CIQUAL, USDA FoodData Central, or any CSV
             with one food per row): this agent owns it; the Fitness and Biology agents read it through the same
             module (food_nutrition)
  recipes    recipe files: schema.org Recipe JSON-LD (also inside a web page), Cooklang .cook, Mealie and Paprika
             exports, plain text; writers for .cook, JSON-LD and Markdown
  diets      the 14 EU allergens (Regulation 1169/2011, Annex II) and the diets (coeliac, lactose-free, vegetarian,
             vegan) by ingredient name: a screening, never a guarantee (labels decide)
  pantry     the pantry kept on this computer (<data_dir>/cooking/pantry.csv): quantities, expiry dates, barcodes
  mealplan   weekly meal plans from the user's recipes and the shopping list (minus the pantry)
  safety     cooking temperatures and storage times from official charts, and the home-preserving check with the
             botulism rules: unsafe methods are refused
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any


class CookingError(ValueError):
    """A computation that cannot be made with the data given (the text says why, for the user)."""


def cooking_settings(settings: Any):
    from engine.core.settings import CookingSettings

    return getattr(settings, "cooking", None) or CookingSettings()


def data_folder(settings: Any) -> Path:
    """<paths.data_dir>/cooking: CarlEgid's own cooking data (the pantry; the food table when the user puts it here)."""
    base = getattr(getattr(settings, "paths", None), "data_dir", None) or Path("data")
    return Path(base) / "cooking"


def food_table_path(settings: Any) -> Path | None:
    """
    The food-composition table to use when a call gives none: cooking.food_table, else biology.food_table (older
    setting, same table), else <data_dir>/cooking/food_table.csv or the FoodData Central folder
    <data_dir>/cooking/fooddata_central when the user put one there. None = no table on this computer.
    """
    configured = str(getattr(cooking_settings(settings), "food_table", "") or "").strip()
    if not configured:
        configured = str(getattr(getattr(settings, "biology", None), "food_table", "") or "").strip()
    if configured:
        return Path(os.path.expanduser(configured))
    folder = data_folder(settings)
    for candidate in (folder / "food_table.csv", folder / "fooddata_central"):
        if candidate.exists():
            return candidate
    return None


def pantry_path(settings: Any) -> Path:
    return data_folder(settings) / "pantry.csv"
