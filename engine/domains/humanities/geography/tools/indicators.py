"""The GeoIndicatorsTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.humanities.geography.tool_schemas import (
    INDICATORS_INPUT_SCHEMA,
)

from engine.domains.humanities.geography.tools.common import _declared, _result, _settings


class GeoIndicatorsTool(DomainTool):
    name = "geo_indicators"
    group = "web"
    read_only = True
    description = (
        "Development indicators of countries by year from the World Bank WDI API (online, public, declared before "
        "use): countries (ISO3 codes such as 'ITA;FRA', or 'all'), an indicator code (population, density, GDP per "
        "head, life expectancy...), optional start_year / end_year. Returns the country, year and value rows and "
        "the count of years without data."
    )
    annotations = ToolAnnotations(open_world_hint=True)
    input_schema = INDICATORS_INPUT_SCHEMA

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.geography import GeographyError, fetch_json, places

        try:
            url = places.world_bank_url(str(arguments.get("countries") or ""), str(arguments.get("indicator") or ""),
                                        arguments.get("start_year"), arguments.get("end_year"))
        except GeographyError as exc:
            return ToolResult.failure(str(exc))
        refusal = await _declared(context, "world_bank", f"indicator {arguments.get('indicator')}")
        if refusal:
            return ToolResult.failure(refusal)
        try:
            limit = int(_settings(context).max_online_kb) * 1024
            result = places.parse_world_bank(await places.fetch_world_bank(url, lambda u: fetch_json(u, limit)))
        except Exception as exc:
            return ToolResult.failure(f"World Bank data not fetched: {exc}")
        notes = [f"source: {result['source']}", f"query: {url}"] + ([result["truncated"]] if "truncated" in result else [])
        return _result("geo indicators", result, context, notes)
