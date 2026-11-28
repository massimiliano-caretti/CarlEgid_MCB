"""
Tools of the "Cooking & Nutrition" domain agent (engine/domains/everyday/cooking/agent.py; the computations are in
engine/domains/everyday/cooking). Every number they return is computed by code, never by the model.

  cooking_convert      units (cups / spoons / ounces <-> grams through the ingredient's density), recipe scaling,
                       oven temperatures (°C / °F / gas mark)                       [main loop too, keyword-only]
  cooking_food_safety  minimum cooking temperatures, storage times, the general rules, and the home-preserving check
                       with the botulism rules (unsafe methods REFUSED)            [main loop too, keyword-only]
  food_nutrition       nutrients of foods / a recipe per portion from CarlEgid's offline food-composition table
                       (owned by this agent; the Fitness agent uses it too)
  cooking_recipes      reads recipe files and folders (JSON-LD, Cooklang, Mealie, Paprika, text), scales them, checks
                       allergens / diets, ranks them by what the pantry holds
  cooking_recipe_page  a recipe page the user gives (online, declared): its schema.org Recipe data, or recipe-scrapers
                       when installed
  cooking_export       writes a recipe (.cook / JSON-LD / Markdown), a weekly meal plan and its shopping list (.md /
                       .csv) as NEW files in the chat's outputs folder
  cooking_pantry       the pantry on this computer: list, expiring, add (barcode via Open Food Facts), use, remove,
                       import a CSV (read only), export
"""

from __future__ import annotations

import asyncio
import json
from datetime import date
from pathlib import Path

import httpx

from engine.domains.everyday.cooking import CookingError, cooking_settings, food_table_path, pantry_path
from engine.domains.everyday.cooking import tool_schemas as ts
from engine.core.i18n import msg
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult
from engine.domains.framework.domain_tool import (DomainTool, finish, has_sensitive_path, megabytes,  # noqa: F401
                                                  readable_file, to_json)
from engine.tools.media.subtitles import unique_output
from engine.domains.everyday.cooking.main_tools import (  # noqa: F401  (re-exported: every old name stays here)
    CookingConvertTool, CookingFoodSafetyTool, _CookingTool, _ingredients)
from engine.core.service_views import SettingsView

OFF_URL = "https://world.openfoodfacts.org/api/v2/product/{code}.json"
USER_AGENT = "CarlEgid/1.0 (local assistant; cooking agent)"
MAX_PAGE_BYTES = 4 * 1024 * 1024
# Tests replace the transport (no real network in tests)
TRANSPORT: httpx.AsyncBaseTransport | None = None


def _readable(raw: str, context: ToolContext, folder_ok: bool = False) -> Path:
    services: SettingsView = context.services
    return readable_file(raw, context, max_bytes=megabytes(cooking_settings(services.settings).max_file_mb),
                         too_large="{name} is larger than cooking.max_file_mb", error=CookingError,
                         missing="not found: {path}", missing_error=CookingError, folder_ok=folder_ok)


def _recipes_from(arguments: dict, context: ToolContext) -> tuple[list, list[str]]:
    """Recipes of `path` / `paths` (files or folders) or `text`."""
    from engine.domains.everyday.cooking import recipes as rec

    raws = [arguments.get("path")] if arguments.get("path") else []
    raws += list(arguments.get("paths") or [])
    found, problems = [], []
    if raws:
        paths = [_readable(raw, context, folder_ok=True) for raw in raws]
        found, problems = rec.read_many(paths, int(arguments.get("limit") or 200))
    if arguments.get("text"):
        found.append(rec.from_text(str(arguments["text"]), "Recipe", "text given"))
    return found, problems


SENSITIVE_KEYS = ("path", "paths", "table", "recipe")     # the path arguments of the cooking tools


# --------------------------------------------------------------------------- #
# Nutrition from the food table (shared with the Fitness agent)
# --------------------------------------------------------------------------- #

NO_TABLE = ("No food-composition table on this computer: ask the user for one (free downloads: CREA Tabelle di "
            "composizione degli alimenti https://www.alimentinutrizione.it, ANSES-CIQUAL https://ciqual.anses.fr, USDA "
            "FoodData Central https://fdc.nal.usda.gov/download-datasets - Foundation or SR Legacy CSV) and give its "
            "path in `table`, or set cooking.food_table (or put it at data/cooking/food_table.csv).")


class FoodNutritionTool(_CookingTool):
    name = "food_nutrition"
    read_only = True
    path_scope = PATH_SCOPE_READ
    path_arguments = ("table", "recipe")
    reads_external_files = True
    description = ts.NUTRITION_DESCRIPTION
    input_schema = ts.NUTRITION_SCHEMA
    annotations = ts.OFFLINE_READ

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return has_sensitive_path(arguments, context, SENSITIVE_KEYS)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.cooking import foodtable, recipes, units

        services: SettingsView = context.services
        settings = services.settings
        raw = str(arguments.get("table") or "").strip()
        try:
            if raw:
                path = _readable(raw, context, folder_ok=True)
            else:
                path = food_table_path(settings)
                if path is None or not path.exists():
                    return ToolResult.failure(NO_TABLE)
            items = _ingredients(arguments.get("items"))
            servings = arguments.get("servings")
            if arguments.get("recipe"):
                recipe = recipes.read_path(_readable(str(arguments["recipe"]), context))[0]
                items += recipe.ingredients
                servings = servings or recipe.servings
            if not items:
                raise CookingError("give items or a recipe")
            cup = str(arguments.get("cup") or "us")
            weighed = []
            for item in items:
                grams, how = units.grams_of(item, cup)
                weighed.append({"food": item.name or item.text, "grams": grams, "how": how})
            await context.status(msg("Reading the food table {name}", name=path.name))
            table = await asyncio.to_thread(foodtable.load, path)
            results = foodtable.nutrition(table, weighed, arguments.get("nutrients"))
            text = foodtable.report(table, results, float(servings) if servings else None)
        except (CookingError, OSError, ValueError, IndexError) as exc:
            return ToolResult.failure(f"food_nutrition: {exc}")
        return finish(context, text + "\nComputed by CarlEgid's food-table calculator (engine/cooking/foodtable.py).")


# --------------------------------------------------------------------------- #
# Recipes
# --------------------------------------------------------------------------- #

class CookingRecipesTool(_CookingTool):
    name = "cooking_recipes"
    read_only = True
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path", "paths")
    reads_external_files = True
    description = ts.RECIPES_DESCRIPTION
    input_schema = ts.RECIPES_SCHEMA
    annotations = ts.OFFLINE_READ

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return has_sensitive_path(arguments, context, SENSITIVE_KEYS)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.cooking import diets, units
        from engine.domains.everyday.cooking.pantry import Pantry, same_food

        try:
            found, problems = await asyncio.to_thread(_recipes_from, arguments, context)
        except (CookingError, OSError) as exc:
            return ToolResult.failure(f"cooking_recipes: {exc}")
        if not found:
            return ToolResult.failure("no recipe read" + (": " + "; ".join(problems[:10]) if problems else ""))
        blocks = []
        services: SettingsView = context.services
        if arguments.get("pantry"):
            stock = Pantry(pantry_path(services.settings)).load()
            staples = [s.lower() for s in (arguments.get("staples") or cooking_settings(
                services.settings).staples)]
            ranked = []
            for recipe in found:
                names = [i.name or i.text for i in recipe.ingredients]
                needed = [n for n in names if not any(same_food(n, s) for s in staples)]
                have = [n for n in needed if any(same_food(n, r["name"]) for r in stock)]
                missing = [n for n in needed if n not in have]
                share = len(have) / len(needed) if needed else 1.0
                ranked.append((share, recipe.name, have, missing))
            ranked.sort(key=lambda r: (-r[0], len(r[3]), r[1]))
            lines = [f"Recipes by what the pantry holds ({len(stock)} items; staples ignored: {', '.join(staples)}):"]
            for share, name, have, missing in ranked[:30]:
                lines.append(f"- {name}: {share:.0%} in the pantry" + (f"; missing: {', '.join(missing)}"
                                                                      if missing else "; nothing missing"))
            blocks.append("\n".join(lines))
        for recipe in found[:int(arguments.get("limit") or 20)]:
            lines = [f"## {recipe.name}", f"source: {recipe.source}" if recipe.source else "",
                     f"servings: {units.fmt(recipe.servings)}" if recipe.servings else "servings: not given"]
            if recipe.times:
                lines.append("time (min): " + ", ".join(f"{k} {units.fmt(v)}" for k, v in recipe.times.items()))
            target = arguments.get("servings")
            if target and recipe.servings:
                rows, notes = units.scale(recipe.ingredients, float(target) / recipe.servings,
                                          bool(arguments.get("metric")))
                lines.append(f"Ingredients for {units.fmt(float(target))} servings:")
                lines += ["- " + units.ingredient_text(r) for r in rows] + notes
            else:
                if target:
                    lines.append("(the recipe does not say its servings: not scaled)")
                lines.append("Ingredients:")
                lines += [f"- {i.text}" for i in recipe.ingredients]
            if recipe.steps:
                lines.append("Steps:")
                lines += [f"{n}. {s}" for n, s in enumerate(recipe.steps, 1)]
            if recipe.nutrition:
                lines.append("Nutrition declared by the source (not computed): " + to_json(recipe.nutrition))
            if arguments.get("check") is not None:
                result = diets.check([i.text or i.name for i in recipe.ingredients], list(arguments.get("check")))
                lines.append(diets.report(result, recipe.name))
            blocks.append("\n".join(line for line in lines if line))
        if len(found) > int(arguments.get("limit") or 20):
            blocks.append(f"({len(found)} recipes read; shown {int(arguments.get('limit') or 20)})")
        if problems:
            blocks.append("Not read: " + "; ".join(problems[:10]))
        return finish(context, "\n\n".join(blocks))


class CookingRecipePageTool(_CookingTool):
    name = "cooking_recipe_page"
    read_only = True
    group = "web"
    description = ts.PAGE_DESCRIPTION
    input_schema = ts.PAGE_SCHEMA
    annotations = ts.PAGE_ANNOTATIONS

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.framework import dependencies, online
        from engine.domains.everyday.cooking.agent import AGENT, RECIPE_PAGES
        from engine.domains.everyday.cooking import recipes
        from engine.tools.web.web import HTTP_HEADERS, decode_body, network_limits, read_capped

        url = str(arguments.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            return ToolResult.failure("give the page address (http:// or https://)")
        refusal = await online.ensure_online(context, RECIPE_PAGES, f"the recipe page {url}")
        if refusal:
            return ToolResult.failure(refusal)
        try:
            async with httpx.AsyncClient(timeout=30, headers=HTTP_HEADERS, follow_redirects=True, transport=TRANSPORT,
                                         **network_limits(context)) as client:
                async with client.stream("GET", url) as response:
                    if response.status_code >= 400:
                        return ToolResult.failure(f"the page answered HTTP {response.status_code}")
                    data, _ = await read_capped(response, MAX_PAGE_BYTES)
            page = decode_body(response, data)
        except httpx.HTTPError as exc:
            return ToolResult.failure(f"page not reachable: {exc}")
        found = recipes.from_html(page, str(response.url))
        method = "schema.org Recipe data of the page"
        services: SettingsView = context.services
        if not found and not dependencies.require(AGENT, ["recipe_scrapers"], services.settings):
            try:
                found = [await asyncio.to_thread(_scrape, page, str(response.url))]
                method = "recipe-scrapers"
            except Exception as exc:                          # the library raises its own errors per site
                return ToolResult.failure(f"recipe-scrapers could not read this page: {exc}")
        if not found:
            hint = dependencies.require(AGENT, ["recipe_scrapers"], services.settings)
            return ToolResult.failure("no structured recipe in this page (no schema.org Recipe)"
                                      + (f"; {hint}" if hint else "") + ". fetch_webpage gives its text.")
        recipe = found[0]
        out = recipe.summary()
        out["read_with"] = method
        out["source"] = out["source"] or str(response.url)
        return finish(context, to_json(out))


def _scrape(page: str, url: str):
    """recipe-scrapers (optional, MIT) on the HTML already downloaded: it never fetches anything itself here."""
    from recipe_scrapers import scrape_html

    from engine.domains.everyday.cooking.recipes import Recipe, servings_of
    from engine.domains.everyday.cooking.units import parse_ingredient

    scraper = scrape_html(page, org_url=url)
    servings, text = servings_of(scraper.yields() or "")
    return Recipe(name=scraper.title() or "Recipe", ingredients=[parse_ingredient(i) for i in scraper.ingredients()],
                  steps=[s for s in scraper.instructions_list() if s.strip()], servings=servings, yield_text=text,
                  source=url, times={"total": float(scraper.total_time())} if scraper.total_time() else {})


# --------------------------------------------------------------------------- #
# Writers: recipe, meal plan, shopping list
# --------------------------------------------------------------------------- #

class CookingExportTool(_CookingTool):
    name = "cooking_export"
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path", "paths")
    reads_external_files = True
    description = ts.EXPORT_DESCRIPTION
    input_schema = ts.EXPORT_SCHEMA
    operations = ts.EXPORT_OPERATIONS
    operation_key = "kind"
    annotations = ts.EXPORT_ANNOTATIONS

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return has_sensitive_path(arguments, context, SENSITIVE_KEYS)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.cooking import mealplan, recipes
        from engine.domains.everyday.cooking.pantry import Pantry

        kind = str(arguments.get("kind") or "")
        outputs = context.workspace / "outputs"
        try:
            found, problems = await asyncio.to_thread(_recipes_from, arguments, context)
            if not found:
                raise CookingError("no recipe read" + (": " + "; ".join(problems[:5]) if problems else ""))
            servings = float(arguments["servings"]) if arguments.get("servings") else None
            services: SettingsView = context.services
            stock = Pantry(pantry_path(services.settings)).load() if arguments.get("use_pantry") else None
            files: list[Path] = []
            if kind == "recipe":
                fmt = str(arguments.get("format") or "cook")
                for recipe in found[:20]:
                    factor = servings / recipe.servings if servings and recipe.servings else 1.0
                    if fmt == "jsonld":
                        body, suffix = json.dumps(recipes.to_jsonld(recipe, factor), ensure_ascii=False, indent=2), \
                            ".jsonld"
                    elif fmt == "md":
                        body, suffix = recipes.to_markdown(recipe, factor), ".md"
                    else:
                        body, suffix = recipes.to_cooklang(recipe, factor), ".cook"
                    target = unique_output(outputs, recipe.name[:60] or "recipe", suffix)
                    target.write_text(body, encoding="utf-8")
                    files.append(target)
                text = "Written: " + ", ".join(f.name for f in files)
            elif kind in ("meal_plan", "shopping_list"):
                portions = servings or 2.0
                if kind == "meal_plan":
                    start = date.fromisoformat(arguments["start"]) if arguments.get("start") else None
                    meals = tuple(arguments.get("meals") or mealplan.MEALS)
                    result = mealplan.plan(found, int(arguments.get("days") or 7), meals, start,
                                           list(arguments.get("check") or []), int(arguments.get("seed") or 0))
                    chosen = [(row["recipe"], portions) for row in result["rows"]]
                    plan_md = mealplan.plan_markdown(result, portions)
                    target = unique_output(outputs, "meal_plan", ".md")
                    target.write_text(plan_md, encoding="utf-8")
                    files.append(target)
                else:
                    chosen = [(recipe, servings or recipe.servings or 0) for recipe in found]
                    plan_md = ""
                shopping = mealplan.shopping_list(chosen, stock)
                shop_md = mealplan.shopping_markdown(shopping)
                for suffix, body in ((".md", shop_md), (".csv", mealplan.shopping_csv(shopping))):
                    target = unique_output(outputs, "shopping_list", suffix)
                    target.write_text(body, encoding="utf-8")
                    files.append(target)
                text = (plan_md + "\n" if plan_md else "") + shop_md + "\nWritten: " + ", ".join(f.name for f in files)
            else:
                raise CookingError("kind: recipe, meal_plan or shopping_list")
        except (CookingError, OSError, ValueError) as exc:
            return ToolResult.failure(f"cooking_export {kind}: {exc}")
        if problems:
            text += "\nNot read: " + "; ".join(problems[:10])
        return finish(context, text, files)


# --------------------------------------------------------------------------- #
# Pantry
# --------------------------------------------------------------------------- #

class CookingPantryTool(_CookingTool):
    name = "cooking_pantry"
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path",)
    reads_external_files = True
    description = ts.PANTRY_DESCRIPTION
    input_schema = ts.PANTRY_SCHEMA
    operations = ts.PANTRY_OPERATIONS
    operation_key = "action"
    annotations = ts.PANTRY_ANNOTATIONS

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return has_sensitive_path(arguments, context, ("path",))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.cooking import pantry as store

        action = str(arguments.get("action") or "")
        services: SettingsView = context.services
        settings = services.settings
        pantry = store.Pantry(pantry_path(settings))
        try:
            if action == "list":
                return finish(context, store.table(pantry.load()))
            if action == "expiring":
                days = int(arguments.get("days") or cooking_settings(settings).expiry_warning_days)
                rows = pantry.expiring(days)
                return finish(context, f"Expiring within {days} days (or expired):\n" + store.table(rows)
                               if rows else f"Nothing expires within {days} days.")
            if action == "barcode":
                return await self._barcode(str(arguments.get("barcode") or ""), context)
            if action == "add":
                items = list(arguments.get("items") or [])
                for item in items:
                    if item.get("barcode") and not item.get("name"):
                        found = await self._lookup(str(item["barcode"]), context)
                        if isinstance(found, str):
                            return ToolResult.failure(found)
                        item["name"] = found["name"] or f"product {found['barcode']}"
                        item.setdefault("notes", ", ".join(found.get("allergens") or []))
                return finish(context, "\n".join(pantry.add(items)))
            if action == "use":
                quantity = arguments.get("quantity")
                return finish(context, "\n".join(pantry.use(str(arguments.get("name") or ""),
                                                             float(quantity) if quantity is not None else None,
                                                             str(arguments.get("unit") or ""))))
            if action == "remove":
                return finish(context, pantry.remove(str(arguments.get("id") or "")))
            if action == "import_csv":
                path = _readable(str(arguments.get("path") or ""), context)
                added, problems = pantry.import_csv(path)
                return finish(context, "\n".join(added + [f"skipped {p}" for p in problems]) or "nothing imported")
            if action == "export_csv":
                target = pantry.export_csv(unique_output(context.workspace / "outputs", "pantry", ".csv"))
                return finish(context, f"Written: {target.name}", [target])
        except (CookingError, OSError, ValueError, TypeError) as exc:
            return ToolResult.failure(f"cooking_pantry {action}: {exc}")
        return ToolResult.failure("action: list, expiring, add, barcode, use, remove, import_csv or export_csv")

    async def _lookup(self, barcode: str, context: ToolContext) -> dict | str:
        """Open Food Facts product (the barcode only is sent): a dict, or the problem as a string."""
        from engine.domains.framework import online
        from engine.domains.everyday.fitness.agent import OPEN_FOOD_FACTS

        code = "".join(ch for ch in barcode if ch.isdigit())
        if not 8 <= len(code) <= 14:
            return "a barcode has 8-14 digits"
        refusal = await online.ensure_online(context, OPEN_FOOD_FACTS, f"product data of barcode {code}")
        if refusal:
            return refusal
        try:
            async with httpx.AsyncClient(timeout=20, transport=TRANSPORT, headers={"User-Agent": USER_AGENT},
                                         follow_redirects=True) as client:
                response = await client.get(OFF_URL.format(code=code))
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            return f"Open Food Facts not reachable: {exc}"
        product = data.get("product") if isinstance(data, dict) else None
        if not product or data.get("status") in (0, "failure"):
            return f"barcode {code} not found in Open Food Facts"
        nutriments = product.get("nutriments") or {}
        return {"barcode": code, "name": product.get("product_name") or "", "brand": product.get("brands") or "",
                "quantity": product.get("quantity") or "",
                "allergens": [str(a).split(":")[-1] for a in product.get("allergens_tags") or []],
                "per_100g": {k: nutriments.get(f"{k}_100g") for k in ("energy-kcal", "proteins", "carbohydrates",
                                                                       "sugars", "fat", "saturated-fat", "fiber",
                                                                       "salt") if nutriments.get(f"{k}_100g") is not None},
                "source": f"Open Food Facts (ODbL), https://world.openfoodfacts.org/product/{code}",
                "note": "community data: check the label"}

    async def _barcode(self, barcode: str, context: ToolContext) -> ToolResult:
        found = await self._lookup(barcode, context)
        if isinstance(found, str):
            return ToolResult.failure(found)
        return finish(context, to_json(found))


AGENT_TOOLS = (CookingConvertTool, CookingFoodSafetyTool, FoodNutritionTool, CookingRecipesTool, CookingRecipePageTool,
               CookingExportTool, CookingPantryTool)
