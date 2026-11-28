"""
Weekly meal plans from the user's own recipes and the shopping list.

plan() assigns recipes to the meals of the days: only recipes that pass the diet / allergen check, rotating through
them so that a recipe comes back only after the others were used (deterministic: the same recipes give the same plan;
`seed` shifts the rotation). No dish is invented: with too few recipes the plan says so and repeats.

shopping_list() sums the ingredients of the planned meals, each scaled from the recipe's servings to the plan's
servings, in base units (g, ml, pieces; cups and spoons converted to ml, kept apart from grams unless the density is
known), merges the same food written differently ("uova" and "uovo", "farina 00" and "farina": digits are ignored), and
subtracts what the pantry holds in compatible units. Ingredients without a quantity ("sale q.b.") are listed apart.
"""

from __future__ import annotations

import csv
import io
from datetime import date, timedelta

from engine.domains.everyday.cooking import CookingError
from engine.domains.everyday.cooking.diets import check
from engine.domains.everyday.cooking.pantry import _ratio, stems
from engine.domains.everyday.cooking.recipes import Recipe
from engine.domains.everyday.cooking.units import COUNT, MASS, VOLUME, fmt, to_base

MEALS = ("lunch", "dinner")
DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def allowed(recipes: list[Recipe], wanted: list[str]) -> tuple[list[Recipe], list[str]]:
    """The recipes that pass the diet / allergen check ('possible' hits pass, flagged). (kept, excluded notes)."""
    if not wanted:
        return list(recipes), []
    kept, excluded = [], []
    for recipe in recipes:
        result = check([i.text or i.name for i in recipe.ingredients], wanted)
        if result["ok"]:
            kept.append(recipe)
        else:
            words = sorted({c["word"] for c in result["conflicts"] if c["level"] == "contains"})
            excluded.append(f"{recipe.name}: excluded ({', '.join(words)})")
    return kept, excluded


def plan(recipes: list[Recipe], days: int = 7, meals: tuple[str, ...] = MEALS, start: date | None = None,
         wanted: list[str] | None = None, seed: int = 0) -> dict:
    if not 1 <= int(days) <= 31:
        raise CookingError("days: 1-31")
    kept, excluded = allowed(recipes, list(wanted or []))
    if not kept:
        raise CookingError("no recipe passes the diet / allergen check: " + "; ".join(excluded[:10]))
    start = start or date.today()
    slots = [(start + timedelta(days=d), meal) for d in range(int(days)) for meal in meals]
    order = kept[seed % len(kept):] + kept[:seed % len(kept)]
    rows = [{"date": day.isoformat(), "day": DAY_NAMES[day.weekday()], "meal": meal,
             "recipe": order[index % len(order)]} for index, (day, meal) in enumerate(slots)]
    notes = list(excluded)
    if len(kept) < len(slots):
        notes.append(f"{len(kept)} recipes for {len(slots)} meals: recipes repeat (give more recipes for variety)")
    return {"rows": rows, "notes": notes, "recipes": kept}


def _key(name: str) -> str:
    return " ".join(sorted(stems(name))) or name.lower().strip()


def shopping_list(meals: list[tuple[Recipe, float]], pantry_rows: list[dict] | None = None, cup: str = "us") -> dict:
    """meals: [(recipe, servings wanted)] -> {"items": [...], "to_taste": [...], "notes": [...]}."""
    totals: dict[tuple[str, str], dict] = {}
    to_taste: dict[str, str] = {}
    notes = []
    for recipe, servings in meals:
        factor = 1.0
        if recipe.servings and servings:
            factor = float(servings) / float(recipe.servings)
        elif servings and not recipe.servings:
            notes.append(f"{recipe.name}: the recipe does not say its servings, quantities taken as written")
        for item in recipe.ingredients:
            base = to_base(item, cup)
            name = item.name or item.text
            if base is None:
                to_taste.setdefault(_key(name), name)
                continue
            kind, amount = base
            key = (_key(name), kind)
            entry = totals.setdefault(key, {"name": name, "kind": kind, "amount": 0.0, "recipes": []})
            entry["amount"] += amount * factor
            if recipe.name not in entry["recipes"]:
                entry["recipes"].append(recipe.name)
    items = []
    for (key, kind), entry in sorted(totals.items(), key=lambda kv: kv[1]["name"].lower()):
        unit = {MASS: "g", VOLUME: "ml", COUNT: ""}[kind]
        need = entry["amount"]
        have = 0.0
        for row in pantry_rows or []:
            if _key(row["name"]) != key and not (stems(row["name"]) <= set(key.split()) and stems(row["name"])):
                continue
            if row.get("quantity") in ("", None):
                continue
            ratio = _ratio(unit, row.get("unit") or "")
            if ratio:
                have += float(row["quantity"]) / ratio
        buy = max(need - have, 0.0)
        items.append({"item": entry["name"], "needed": round(need, 2), "in_pantry": round(have, 2),
                      "to_buy": round(buy, 2), "unit": unit, "recipes": ", ".join(entry["recipes"])})
    in_pantry = {_key(r["name"]) for r in pantry_rows or []}
    taste = [{"item": name, "in_pantry": key in in_pantry} for key, name in sorted(to_taste.items())]
    return {"items": items, "to_taste": taste, "notes": notes}


def plan_markdown(result: dict, servings: float) -> str:
    lines = [f"# Meal plan ({fmt(servings)} servings per meal)", "", "| date | day | meal | recipe |",
             "|---|---|---|---|"]
    for row in result["rows"]:
        lines.append(f"| {row['date']} | {row['day']} | {row['meal']} | {row['recipe'].name} |")
    if result["notes"]:
        lines += ["", "Notes:"] + [f"- {n}" for n in result["notes"]]
    return "\n".join(lines) + "\n"


def shopping_markdown(shopping: dict) -> str:
    lines = ["# Shopping list", "", "| item | to buy | needed | in pantry | for |", "|---|---|---|---|---|"]
    for item in shopping["items"]:
        unit = item["unit"]
        lines.append(f"| {item['item']} | {fmt(item['to_buy'])} {unit} | {fmt(item['needed'])} {unit} | "
                     f"{fmt(item['in_pantry'])} {unit} | {item['recipes']} |")
    if shopping["to_taste"]:
        lines += ["", "Without a quantity (check you have them): " + ", ".join(
            t["item"] + (" (in pantry)" if t["in_pantry"] else "") for t in shopping["to_taste"])]
    lines += [f"- {n}" for n in shopping["notes"]]
    return "\n".join(lines) + "\n"


def shopping_csv(shopping: dict) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=["item", "to_buy", "unit", "needed", "in_pantry", "recipes"])
    writer.writeheader()
    for item in shopping["items"]:
        writer.writerow({k: item[k] for k in writer.fieldnames})
    for item in shopping["to_taste"]:
        writer.writerow({"item": item["item"], "to_buy": "", "unit": "", "needed": "q.b.",
                         "in_pantry": "yes" if item["in_pantry"] else "", "recipes": ""})
    return out.getvalue()
