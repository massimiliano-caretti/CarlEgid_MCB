"""
The `weather` tool: the weather of a named place or of "here", as a compact table and, on request, a chart drawn by
CarlEgid (engine/integrations/weather). It replaces the fragile path "search the web, read a weather page, retype the hourly
values into a plotting script": the numbers come from Open-Meteo and are never copied by the model.

Online use is declared before each contact (engine.domains.framework.online.ensure_online, a status line: Open-Meteo is
public and anonymous, no consent dialog), like the Geography agent's geo_weather, which shares the Open-Meteo client
and the settings (geography.forecast_url / geocoding_url / max_online_kb). Offered in the main loop by keyword only
(engine/agents/tool_choice/tool_selector/) and among the Geography agent's tools.
"""

from __future__ import annotations

import asyncio
from datetime import date
from pathlib import Path

from engine.domains.framework.spec import OnlineService
from engine.tools.framework.base import Tool, ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import Presence, SettingsView

RESULT_NOTE = ("Report these values as they are (never retype them into a script: for a chart call weather with "
               "chart: true); say which place was used and, if other places share the name, ask which one was meant.")


def _settings(context: ToolContext):
    from engine.domains.humanities.geography import geography_settings
    services: SettingsView = context.services
    return geography_settings(services.settings)


async def _declare(context: ToolContext, service: OnlineService, purpose: str) -> str:
    from engine.domains.framework import online
    return await online.ensure_online(context, service, purpose)


def _open_meteo(geocoding: bool = False) -> OnlineService:
    """The declared Open-Meteo services (listed among the Geography agent's online sources)."""
    from engine.domains.humanities.geography.agent import OPEN_METEO, OPEN_METEO_GEOCODING
    return OPEN_METEO_GEOCODING if geocoding else OPEN_METEO


class WeatherTool(Tool):
    name = "weather"
    group = "web"
    read_only = True
    description = (
        "Weather of a place from open-meteo.com (ONLINE, CC BY 4.0): now, daily summary and hourly values (temperature, "
        "feels-like, rain and its probability, wind, gusts, humidity, clouds, sky) in local time. chart=true also "
        "draws a PNG chart in outputs/: never retype these numbers into a plotting script."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "place": {"type": "string", "description": "e.g. 'Oxford, UK'; empty/'here': the user's"},
            "latitude": {"type": "number", "description": "Degrees (with longitude)"},
            "longitude": {"type": "number", "description": "Degrees east"},
            "days": {"type": "integer", "default": 3, "description": "Days ahead, clamped 1-16"},
            "past_days": {"type": "integer", "default": 0, "description": "Clamped 0-92"},
            "variables": {"type": "array", "items": {"type": "string"},
                          "description": "temperature, apparent_temperature, precipitation, precipitation_probability, "
                                         "wind, gusts, wind_direction, humidity, cloud_cover, weather"},
            "chart": {"type": "boolean", "description": "PNG chart"},
            "units": {"type": "string", "default": "metric", "description": "metric, imperial; others: metric"},
        },
    }
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=True)
    harness_arguments = {"place": ""}            # the user's place, the default days (harness_announced.py)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.geography import fetch_json
        from engine.integrations.weather import (SOURCE_LINE, WeatherError, clamp_days, forecast_url, parse_forecast, table,
                                    variables_of)

        try:
            variables = variables_of(arguments.get("variables"))
            days, past_days = clamp_days(arguments.get("days"), arguments.get("past_days"))
        except WeatherError as exc:
            return ToolResult.failure(str(exc))
        options = _settings(context)
        limit = int(options.max_online_kb) * 1024
        place = await self._place(arguments, context, limit)
        if isinstance(place, ToolResult):
            return place
        url = forecast_url(place, days, past_days, str(arguments.get("units") or "").lower() == "imperial",
                           options.forecast_url)
        refusal = await _declare(context, _open_meteo(), f"weather of {place.name or 'the place asked'}")
        if refusal:
            return ToolResult.failure(refusal)
        try:
            forecast = parse_forecast(await fetch_json(url, limit))
        except WeatherError as exc:
            return ToolResult.failure(f"weather not available: {exc}")
        except Exception as exc:                      # timeouts, HTTP errors, an answer too large or not JSON
            return _unreachable(exc)
        if place.elevation_m is None:
            place.elevation_m = forecast.elevation_m
        lines = [f"Weather for {place.title()} — fetched by CarlEgid.", f"Place: {place.source}."]
        if place.alternatives:
            lines.append("Other places with this name: " + "; ".join(place.alternatives)
                         + " (add the country or region to the place to choose).")
        from engine.integrations.weather.summary import summary
        parts = summary(forecast, getattr(context, "language", "") or "") if past_days == 0 else []
        if parts:                     # computed and in the person's language: a small model copies, never translates
            lines += ["Summary by part of the day (computed by CarlEgid in the person's language: give these as "
                      "they are, words and numbers):", *parts, ""]
        lines += [table(forecast, variables, past_days)]
        files: list[Path] = []
        if arguments.get("chart"):
            chart_line, chart = await self._chart(forecast, variables, place, context)
            lines.append(chart_line)
            files += [chart] if chart else []
        lines += [SOURCE_LINE, RESULT_NOTE]
        services: SettingsView = context.services
        return ToolResult(truncate("\n".join(lines), services.settings.agent.max_tool_output_chars),
                          files=files)

    async def _place(self, arguments: dict, context: ToolContext, limit: int):
        """The Place, or a failure ToolResult."""
        from engine.integrations.weather import Place, is_here

        latitude, longitude = arguments.get("latitude"), arguments.get("longitude")
        if latitude is not None and longitude is not None:
            try:
                return Place(float(latitude), float(longitude), str(arguments.get("place") or ""),
                             source="the coordinates given")
            except (TypeError, ValueError):
                return ToolResult.failure(f"invalid coordinates {latitude!r}, {longitude!r}")
        text = str(arguments.get("place") or "")
        if is_here(text):
            return await here(context)
        return await find_place(text, context, limit)

    async def _chart(self, forecast, variables, place, context: ToolContext) -> tuple[str, Path | None]:
        from engine.domains.humanities.geography.tools import _free_name
        from engine.integrations.weather import WeatherError, draw_chart

        target = _free_name(context.workspace / "outputs", f"weather_{place.name or 'place'}_{date.today()}", ".png")
        title = f"Weather - {place.title()} - Open-Meteo (CC BY 4.0)"     # plain dashes: the default font has no em dash
        try:
            chart = await asyncio.to_thread(draw_chart, forecast, variables, title, target)
        except (WeatherError, ValueError, OSError) as exc:
            return f"Chart not drawn: {exc}.", None
        return f"Chart (made by the tool, every hour): {chart}", chart


def _unreachable(exc: Exception) -> ToolResult:
    return ToolResult.failure(f"Open-Meteo not reached ({exc}). Nothing was fetched: do not estimate the weather from "
                              "memory; tell the user, try again later or use web_search.")


async def find_place(text: str, context: ToolContext, limit: int):
    """A place name: the offline GeoNames file when present, else the Open-Meteo geocoder (declared)."""
    from engine.domains.humanities.geography import fetch_json
    from engine.domains.humanities.geography.places import geonames_search
    from engine.integrations.weather import (GEOCODING_URL, WeatherError, choose_place, geocoding_url, parse_geocoding,
                                split_place)

    name, _ = split_place(text)
    options = _settings(context)
    geonames = Path(str(options.geonames_file or "")).expanduser() if options.geonames_file else None
    try:
        if geonames is not None and geonames.is_file():
            rows = await asyncio.to_thread(geonames_search, geonames, name, "", 10)
            if rows:
                return choose_place(rows, text, f"{name!r} found in the offline GeoNames file")
        refusal = await _declare(context, _open_meteo(geocoding=True), f"coordinates of {name!r}")
        if refusal:
            return ToolResult.failure(refusal)
        try:
            data = await fetch_json(geocoding_url(name, base=options.geocoding_url or GEOCODING_URL), limit)
        except Exception as exc:
            return _unreachable(exc)
        return choose_place(parse_geocoding(data), text,
                            f"{name!r} found by the Open-Meteo geocoder (first match)")
    except WeatherError as exc:
        return ToolResult.failure(str(exc))
    except Exception as exc:                          # an unreadable GeoNames file: say it, never guess a place
        return ToolResult.failure(f"place {name!r} not found: {exc}")


async def here(context: ToolContext):
    """
    "Here": the home place of Settings, else the IP place known by the location service. When none is known yet and
    `location.lookup` allows automatic lookups, the location service is asked once (no Wi-Fi scan); with the lookup
    off nothing is requested. A network user gets the computer's approximate place without its coordinates.
    """
    from engine.domains.science.astronomy import resolve_place
    from engine.integrations.weather import Place

    services: Presence = context.services
    resolved = resolve_place({}, services)
    location = getattr(services, "location", None)
    if resolved.data is None and location is not None and getattr(location, "automatic_lookup", False) \
            and not context.restricted:
        try:
            await location.current(force=True, include_wifi=False)
        except Exception:
            pass
        resolved = resolve_place({}, services)
    if resolved.data is None:
        reason = ("the location lookup is off (Settings: location.lookup)" if location is not None
                  and not getattr(location, "automatic_lookup", True) else "the user's place is not known")
        return ToolResult.failure(f"{reason}: ask the user for the place name (or set the home place in Settings: "
                                  "astronomy.latitude / longitude), then call weather with place")
    data = resolved.data
    source = resolved.source
    if "public IP" in source:
        source = "the approximate place of this computer's public IP (city level)"
    return Place(data["latitude"], data["longitude"], data.get("name") or "", source=source,
                 private=bool(context.restricted))
