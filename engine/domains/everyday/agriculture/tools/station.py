"""The AgriStationTool tool."""

from __future__ import annotations

import asyncio

from engine.domains.everyday.agriculture import tool_schemas as schemas
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, resolve_target
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.everyday.agriculture.tools.common import _options, _result


# --------------------------------------------------------------------------- #
# Station exports, identification, parcels
# --------------------------------------------------------------------------- #

class AgriStationTool(DomainTool):
    name = "agri_station"
    group = "science"
    read_only = True
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path",)
    description = (
        "Reads a weather-station export (Ecowitt, Weather Underground, Davis WeatherLink, or any delimited text with a "
        "date / time column and a temperature column; humidity, dew point, wind, gust, solar radiation and rain when "
        "present; °F, mph, km/h, knots and inches converted) into daily rows; computes FAO-56 Penman-Monteith ET0 "
        "when latitude is given (missing radiation estimated from the temperature range, FAO-56 eq. 50) and the "
        "degree-day total with base_c. Returns the columns recognised and the last 62 days. Reads the local file "
        "only, writes nothing; for the forecast or archive weather of a place use agri_weather."
    )
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
    input_schema = schemas.STATION_SCHEMA

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.agriculture import AgricultureError, et0, thermal, weather

        path = resolve_target(str(arguments.get("path") or ""), self.path_base(context))
        if not path.is_file():
            return ToolResult.failure(f"file not found: {path}")
        try:
            data = await asyncio.to_thread(weather.read_station, path, int(_options(context).max_station_rows),
                                           arguments.get("units"))
            days = data["days"]
            notes = list(data["notes"])
            result: dict = {"columns": data["columns"], "days": len(days)}
            if arguments.get("latitude") is not None:
                rows = [dict(d, tmax=d["tmax"], tmin=d["tmin"]) for d in days if not d.get("partial")]
                series = et0.et0_series(rows, float(arguments["latitude"]), float(arguments.get("altitude") or 0),
                                        float(arguments.get("wind_height") or 10.0))
                by_date = {s["date"]: s["et0_mm_day"] for s in series}
                for day in days:
                    day["et0_mm"] = by_date.get(day["date"])
                notes.append(f"{et0.SOURCE}, anemometer at {float(arguments.get('wind_height') or 10):g} m (eq. 47)")
            else:
                notes.append("ET0 needs the station's latitude (and altitude)")
            if arguments.get("base_c") is not None:
                gdd = thermal.gdd_series(days, float(arguments["base_c"]),
                                         None if arguments.get("upper_c") is None else float(arguments["upper_c"]))
                result["gdd_total"] = gdd["total_gdd"]
            result["daily"] = days[-62:]
            if len(days) > 62:
                notes.append(f"the last 62 of {len(days)} days shown")
        except (AgricultureError, OSError, ValueError, KeyError) as exc:
            return ToolResult.failure(f"station file not read: {exc}")
        return _result("agri station", result, context, notes)
