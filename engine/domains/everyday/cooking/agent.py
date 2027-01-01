"""
The "cooking" domain agent (Cooking & Nutrition): recipes from the pantry, scaling and unit conversion, nutrition per
portion from the offline food-composition table, allergens and diets, weekly meal plans with the shopping list, the
pantry with expiry dates, food safety and home preserves with the botulism rules (unsafe methods refused).

Offered on demand only (engine/domains/framework/on_demand.py): specific phrases of the kitchen (scale a recipe, cups to grams,
meal plan, pantry, gluten-free, botulism, sott'olio, CIQUAL...), its file formats (Cooklang .cook, Paprika exports,
pantry CSV) or "@cooking"; a plain "a pomodoro sauce recipe" stays with the chat model. It OWNS CarlEgid's offline
food-composition table (engine/domains/everyday/cooking/foodtable.py): the Fitness agent reads it with food_nutrition, the Biology
agent with the same food_nutrition tool. The quick conversions and the food-safety chart stay in the main loop as keyword-only tools.
Logic in engine/domains/everyday/cooking, tools in engine/domains/everyday/cooking/tools.py, method in cooking.md. Owner only.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.everyday.fitness.agent import OPEN_FOOD_FACTS
from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, PATH, Dependency, OnlineService
from engine.core.settings import PROJECT_ROOT
from engine.domains.everyday.cooking.tools import AGENT_TOOLS, CookingConvertTool, CookingFoodSafetyTool  # noqa: F401  (main_tools: the .md)

RECIPE_PAGES = OnlineService(
    "recipe_pages", "Recipe web pages (the address the user gives)",
    "the structured recipe data of a page the user names", consent=False,
    note="Only the page the user gives is downloaded; the original is cited.")

FOOD_TABLE = PROJECT_ROOT / "data" / "cooking" / "food_table.csv"

AGENT = load_agent(
    Path(__file__).with_name("cooking.md"),
    agent_tools=AGENT_TOOLS,
    dependencies=(
        Dependency("food_table", "Food-composition table (CREA / CIQUAL / USDA FoodData Central)", PATH,
                   str(FOOD_TABLE),
                   "nutrition per portion, offline (or the path in cooking.food_table, or an FDC CSV folder)",
                   "CIQUAL: Licence Ouverte / Etalab 2.0; USDA FDC: CC0 (public domain); CREA: free consultation, "
                   "cite the source",
                   {"any": "download one table as CSV (https://ciqual.anses.fr, https://fdc.nal.usda.gov/"
                           "download-datasets \"Foundation\" or \"SR Legacy\" CSV, https://www.alimentinutrizione.it) "
                           f"and save it as \"{FOOD_TABLE}\" (or set cooking.food_table)"},
                   url="https://ciqual.anses.fr"),
        Dependency("recipe_scrapers", "recipe-scrapers", ENGINE, "recipe_scrapers",
                   "recipes from pages without schema.org data (500+ sites; parses the page already downloaded)",
                   "MIT", {"any": "python -m pip install recipe-scrapers   (in CarlEgid's engine environment)"},
                   url="https://github.com/hhursev/recipe-scrapers"),
    ),
    online=(OPEN_FOOD_FACTS, RECIPE_PAGES),
)
