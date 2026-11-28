"""The GeoWeatherTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.humanities.geography.tool_schemas import (
    WEATHER_INPUT_SCHEMA, WEATHER_MODES,
)

from engine.domains.humanities.geography.tools.common import _declared, _result, _settings


# --------------------------------------------------------------------------- #
# Online sources
# --------------------------------------------------------------------------- #

class GeoWeatherTool(DomainTool):
    name = "geo_weather"
    group = "web"
    read_only = True
    MODES = WEATHER_MODES
    annotations = ToolAnnotations(open_world_hint=True)
    description = (
        "Weather and climate of a place from Open-Meteo (online, free public service, declared before use): forecast "
        "(1-16 days), current conditions, hourly (first 48 hours), history (past days from the ERA5 reanalysis, "
        "start / end dates) or normals (monthly climate normals of up to 30 years from 1940, with the Köppen class "
        "computed by CarlEgid). Place: latitude / longitude; without them the home place of Settings, else the "
        "approximate place of this computer's IP (the result says which). Forecasts are model output. Place names "
        "to coordinates: geo_place; offline calculations (dew point, Köppen from your own data): geo_compute."
    )
    input_schema = WEATHER_INPUT_SCHEMA

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from datetime import date

        from engine.domains.science.astronomy import resolve_place
        from engine.domains.humanities.geography import GeographyError, climate, fetch_json, meteo

        mode = str(arguments.get("mode") or "forecast").lower()
        if mode not in self.MODES:
            return ToolResult.failure(f"mode: one of {', '.join(self.MODES)}")
        place = resolve_place(arguments, context.services)
        if place.data is None:
            return ToolResult.failure("; ".join(place.notes) or "no place")
        lat, lon = place.data["latitude"], place.data["longitude"]
        options = _settings(context)
        if mode in ("history", "normals"):
            if mode == "normals":
                last = int(arguments.get("end_year") or date.today().year - 1)
                first = int(arguments.get("start_year") or last - 9)
                if not 1940 <= first <= last or last - first > 29:
                    return ToolResult.failure("normals: years from 1940, at most 30 years")
                start, end = f"{first}-01-01", f"{last}-12-31"
            else:
                start, end = str(arguments.get("start") or ""), str(arguments.get("end") or arguments.get("start") or "")
                if not start:
                    return ToolResult.failure("history needs start (and end) dates, YYYY-MM-DD")
            url = meteo.archive_url(lat, lon, start, end, options.archive_url)
        else:
            days = int(arguments.get("days") or (1 if mode == "current" else 3))
            url = meteo.forecast_url(lat, lon, days, hourly=mode == "hourly", base=options.forecast_url)
        refusal = await _declared(context, "open_meteo", f"weather {mode} for lat {lat:.3f}, lon {lon:.3f}")
        if refusal:
            return ToolResult.failure(refusal)
        try:
            data = await fetch_json(url, int(options.max_online_kb) * 1024)
        except GeographyError as exc:
            return ToolResult.failure(f"Open-Meteo not reached: {exc}")
        except Exception as exc:
            return ToolResult.failure(f"Open-Meteo not reached: {exc}")
        notes = [f"place: {place.data.get('name') or 'point'} (lat {lat:.4f}, lon {lon:.4f}) from {place.source}",
                 "source: Open-Meteo (open-meteo.com, CC BY 4.0); forecasts are model output, not certainties"]
        notes += place.notes
        try:
            if mode in ("history", "normals"):
                daily = data.get("daily") or {}
                if data.get("error"):
                    raise GeographyError(str(data.get("reason")))
                if mode == "normals":
                    normals = climate.monthly_normals(daily.get("time") or [], daily.get("temperature_2m_mean") or [],
                                                      daily.get("precipitation_sum") or [])
                    normals["koppen"] = climate.koppen(normals["temperature_c"], normals["precipitation_mm"], lat)
                    notes.append("ERA5 reanalysis via Open-Meteo's archive (about 9-25 km cells: a valley or a coast "
                                 "can differ from the cell); WMO normals use 30 years")
                    return _result("geo weather normals", normals, context, notes)
                rows = [{"date": d, **{k: daily[k][i] for k in daily if k != "time" and i < len(daily[k])}}
                        for i, d in enumerate(daily.get("time") or [])]
                notes.append("ERA5 reanalysis via Open-Meteo's archive (past days; the last ~5 days may be missing)")
                return _result("geo weather history", {"daily": rows[:400], "units": data.get("daily_units")},
                               context, notes)
            summary = meteo.summarise_forecast(data)
            if mode == "current":
                summary.pop("daily", None)
            return _result(f"geo weather {mode}", summary, context, notes)
        except GeographyError as exc:
            return ToolResult.failure(f"not computed: {exc}")
