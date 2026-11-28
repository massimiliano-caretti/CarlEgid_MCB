"""The GeoPlaceTool tool."""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.humanities.geography.tool_schemas import (
    PLACE_INPUT_SCHEMA,
)

from engine.domains.humanities.geography.tools.common import _agent, _declared, _result, _settings


class GeoPlaceTool(DomainTool):
    name = "geo_place"
    group = "web"
    read_only = True
    description = (
        "Finds a place's coordinates from its name (query, optional country) or the places near a point (latitude, "
        "longitude): the offline GeoNames file when installed (availability: see doctor / capability discovery), "
        "else OpenStreetMap Nominatim online (declared before use); source chooses. Returns names, coordinates and "
        "the source. Weather of a place: geo_weather with these coordinates."
    )
    annotations = ToolAnnotations(open_world_hint=True)
    input_schema = PLACE_INPUT_SCHEMA

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        import os

        from engine.domains.humanities.geography import fetch_json, places

        options = _settings(context)
        query = str(arguments.get("query") or "").strip()
        lat, lon = arguments.get("latitude"), arguments.get("longitude")
        if not query and (lat is None or lon is None):
            return ToolResult.failure("give a query (place name) or latitude and longitude")
        limit = max(1, min(20, int(arguments.get("limit") or 5)))
        source = str(arguments.get("source") or "auto").lower()
        dump = Path(os.path.expanduser(str(options.geonames_file or "")))
        if source in ("auto", "offline") and dump.is_file():
            try:
                rows = await asyncio.to_thread(
                    places.geonames_search, dump, query, str(arguments.get("country") or ""), limit) if query else \
                    await asyncio.to_thread(places.geonames_nearest, dump, float(lat), float(lon), limit)
            except Exception as exc:
                return ToolResult.failure(f"GeoNames file not read: {exc}")
            if rows or source == "offline":
                return _result("geo place", {"places": rows}, context,
                               [f"source: GeoNames ({dump.name}, offline; CC BY 4.0, geonames.org)"])
        elif source == "offline":
            from engine.domains.framework import dependencies
            dep = next(d for d in _agent().dependencies if d.key == "geonames")
            return ToolResult.failure("No offline place file: " + dependencies.missing_message(dep))
        refusal = await _declared(context, "nominatim", f"place search: {query}" if query else
                                  "the places near a point")
        if refusal:
            return ToolResult.failure(refusal)
        url = places.nominatim_search_url(query, str(arguments.get("country") or ""), limit, options.nominatim_url) \
            if query else places.nominatim_reverse_url(float(lat), float(lon), options.nominatim_url)
        try:
            rows = places.parse_nominatim(await fetch_json(url))
        except Exception as exc:
            return ToolResult.failure(f"Nominatim not reached: {exc}")
        return _result("geo place", {"places": rows}, context,
                       ["source: OpenStreetMap Nominatim (data © OpenStreetMap contributors, ODbL)"])
