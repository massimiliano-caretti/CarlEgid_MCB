"""The GeoEarthquakesTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.humanities.geography.tool_schemas import (
    EARTHQUAKES_INPUT_SCHEMA,
)

from engine.domains.humanities.geography.tools.common import _declared, _result, _settings


class GeoEarthquakesTool(DomainTool):
    name = "geo_earthquakes"
    group = "web"
    read_only = True
    description = (
        "Lists earthquakes from the USGS catalogue (online FDSN event service, public, declared before use): around "
        "latitude / longitude within radius_km, or in a bbox [west, south, east, north], or worldwide; period "
        "starttime / endtime or the last days; magnitude range; order; limit. Each event: UTC time, magnitude, depth, "
        "place, coordinates, felt reports, PAGER alert, link. Magnitude energy / comparisons: geo_compute seismic."
    )
    annotations = ToolAnnotations(open_world_hint=True)
    input_schema = EARTHQUAKES_INPUT_SCHEMA

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.geography import GeographyError, fetch_json, seismo

        options = _settings(context)
        try:
            url = seismo.query_url(arguments, options.earthquake_url)
        except (GeographyError, TypeError, ValueError) as exc:
            return ToolResult.failure(f"query not valid: {exc}")
        refusal = await _declared(context, "usgs_earthquakes", "earthquakes of the area and period asked")
        if refusal:
            return ToolResult.failure(refusal)
        try:
            events = seismo.parse_events(await fetch_json(url, int(options.max_online_kb) * 1024))
        except Exception as exc:
            return ToolResult.failure(f"USGS catalogue not reached: {exc}")
        magnitudes = [e["magnitude"] for e in events if isinstance(e["magnitude"], (int, float))]
        result = {**seismo.count_summary(events, seismo.limit_of(arguments), str(arguments.get("order") or "time")),
                  "largest_magnitude": max(magnitudes) if magnitudes else None, "events": events}
        return _result("geo earthquakes", result, context,
                       ["source: USGS Earthquake Hazards Program, FDSN event service (public domain); for Italy "
                        "INGV (terremoti.ingv.it) is the reference catalogue", f"query: {url}"])
