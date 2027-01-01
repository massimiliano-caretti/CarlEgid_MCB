"""The FitnessFoodTool tool."""

from __future__ import annotations

from datetime import datetime

import httpx

from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import finish, to_json
from engine.domains.everyday.fitness.tool_schemas import (
    FOOD_ANNOTATIONS, FOOD_DESCRIPTION, FOOD_SCHEMA)

from engine.domains.everyday.fitness.tools.common import _FitnessTool


OFF_URL = "https://world.openfoodfacts.org/api/v2/product/{code}.json"
USER_AGENT = "CarlEgid/1.0 (local assistant; fitness agent barcode lookup)"
# Tests replace the transport (no real network in tests)
TRANSPORT: httpx.AsyncBaseTransport | None = None


# --------------------------------------------------------------------------- #
# Food by barcode (online, public)
# --------------------------------------------------------------------------- #

class FitnessFoodTool(_FitnessTool):
    name = "fitness_food"
    read_only = True
    description = FOOD_DESCRIPTION
    input_schema = FOOD_SCHEMA
    annotations = FOOD_ANNOTATIONS

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.framework import online
        from engine.domains.everyday.fitness.agent import OPEN_FOOD_FACTS

        code = "".join(ch for ch in str(arguments.get("barcode") or "") if ch.isdigit())
        if not 8 <= len(code) <= 14:
            return ToolResult.failure("a barcode has 8-14 digits")
        refusal = await online.ensure_online(context, OPEN_FOOD_FACTS, f"nutrition facts of barcode {code}")
        if refusal:
            return ToolResult.failure(refusal)
        try:
            async with httpx.AsyncClient(timeout=20, transport=TRANSPORT, headers={"User-Agent": USER_AGENT},
                                         follow_redirects=True) as client:
                response = await client.get(OFF_URL.format(code=code))
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            return ToolResult.failure(f"Open Food Facts not reachable: {exc}")
        product = data.get("product") if isinstance(data, dict) else None
        if not product or data.get("status") in (0, "failure"):
            return ToolResult.failure(f"barcode {code} not found in Open Food Facts")
        nutriments = product.get("nutriments") or {}
        per100 = {name: nutriments.get(f"{key}_100g") for name, key in (
            ("kcal", "energy-kcal"), ("protein_g", "proteins"), ("carbs_g", "carbohydrates"), ("sugars_g", "sugars"),
            ("fat_g", "fat"), ("saturated_fat_g", "saturated-fat"), ("fibre_g", "fiber"), ("salt_g", "salt"))}
        out = {"barcode": code, "name": product.get("product_name") or "", "brand": product.get("brands") or "",
               "per_100g": {k: v for k, v in per100.items() if v is not None},
               "source": f"Open Food Facts (ODbL), https://world.openfoodfacts.org/product/{code}",
               "retrieved": datetime.now().date().isoformat(),
               "note": "community data: check the label for exact values"}
        grams = arguments.get("grams")
        if grams:
            out["per_portion"] = {"grams": grams, **{k: round(float(v) * float(grams) / 100, 1)
                                                     for k, v in out["per_100g"].items()
                                                     if isinstance(v, (int, float))}}
        return finish(context, to_json(out))
