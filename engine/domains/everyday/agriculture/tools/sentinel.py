"""The AgriSentinelTool tool."""

from __future__ import annotations

from datetime import date, timedelta

from engine.domains.everyday.agriculture import tool_schemas as schemas
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.everyday.agriculture.tools.common import _declared, _fetch, _options, _result


class AgriSentinelTool(DomainTool):
    name = "agri_sentinel"
    group = "web"
    read_only = True
    description = (
        "Searches the Copernicus Data Space catalogue for Sentinel-2 L2A scenes over a parcel (a point or a bbox) in "
        "a date range under a cloud-cover limit, after the user's consent (the parcel's position is sent): product "
        "names, dates, cloud cover, sizes, ids. It downloads nothing: the user downloads the bands B04 / B08 with "
        "their free Copernicus account, then geo_raster ndvi computes the NDVI."
    )
    annotations = ToolAnnotations(read_only_hint=True, open_world_hint=True)
    input_schema = schemas.SENTINEL_SCHEMA

    def remote_destination(self, arguments: dict, context: ToolContext) -> str:
        return "Copernicus Data Space (catalogue search with the parcel's position)"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.agriculture import AgricultureError, fields

        today = date.today()
        try:
            url = fields.copernicus_url(str(arguments.get("start") or (today - timedelta(days=30)).isoformat())[:10],
                                        str(arguments.get("end") or today.isoformat())[:10],
                                        arguments.get("latitude"), arguments.get("longitude"), arguments.get("bbox"),
                                        float(20 if arguments.get("max_cloud") is None else arguments["max_cloud"]), int(arguments.get("top") or 10))
        except (AgricultureError, ValueError, TypeError) as exc:
            return ToolResult.failure(f"query not valid: {exc}")
        base = str(_options(context).copernicus_catalogue_url or fields.CATALOGUE)
        url = base + url[len(fields.CATALOGUE):]
        refusal = await _declared(context, "copernicus", "search Sentinel-2 scenes over the parcel")
        if refusal:
            return ToolResult.failure(refusal)
        try:
            products = fields.parse_products(await _fetch(url, context))
        except Exception as exc:
            return ToolResult.failure(f"Copernicus catalogue not reached: {exc}")
        return _result("agri sentinel", {"products": products, "count": len(products)}, context,
                       ["source: Copernicus Data Space Ecosystem (ESA, free and open data, Copernicus licence)",
                        "download B04 (red) and B08 (NIR) at 10 m from the browser with the user's account, then "
                        "geo_raster ndvi {red_path, nir_path}"])
