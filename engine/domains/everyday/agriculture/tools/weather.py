"""The AgriWeatherTool tool."""

from __future__ import annotations

import asyncio
from datetime import date, timedelta

from engine.domains.everyday.agriculture import tool_schemas as schemas
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.everyday.agriculture.tools.common import _declared, _fetch, _geo, _options, _result


# --------------------------------------------------------------------------- #
# agri_weather
# --------------------------------------------------------------------------- #

async def _place(arguments: dict, context: ToolContext):
    """A weather Place (engine.integrations.weather) or a failure ToolResult: coordinates, a place name, or "here"."""
    from engine.tools.web.weather import find_place, here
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
    return await find_place(text, context, int(_geo(context).max_online_kb) * 1024)


class AgriWeatherTool(DomainTool):
    name = "agri_weather"
    group = "web"
    read_only = True
    MODES = schemas.WEATHER_MODES
    description = (
        "Agricultural weather computations for a place from Open-Meteo data (the forecast and the ERA5 reanalysis "
        "archive; contacts open-meteo.com, announced to the user; a place name may be geocoded online too). mode: "
        "water (FAO-56 ET0 x Kc balance with the rain forecast: when and how much to irrigate), et0 (daily FAO-56 ET0 "
        "computed by CarlEgid next to Open-Meteo's), gdd (season degree days), frost (last / first frost statistics "
        "of past years), chill (chilling hours, Utah units), winkler / huglin (a past season), disease (downy mildew "
        "3-10 rule, olive fly degree days), spray (spraying windows in the next 72 h). Each property's description "
        "names the modes that read it. Place: coordinates, a name, or the home place. The data are model values for "
        "a grid cell (ERA5 9-25 km): the user's station (agri_station) is closer to the field; for numbers the user "
        "already has use agri_compute. Writes no files."
    )
    annotations = ToolAnnotations(read_only_hint=True, open_world_hint=True)
    operation_key = "mode"
    operations = schemas.WEATHER_OPERATIONS
    input_schema = schemas.WEATHER_SCHEMA

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.agriculture import AgricultureError

        mode = str(arguments.get("mode") or "")
        if mode not in self.MODES:
            return ToolResult.failure(f"mode: one of {', '.join(self.MODES)}")
        place = await _place(arguments, context)
        if isinstance(place, ToolResult):
            return place
        geo = _geo(context)
        try:
            plan = self._plan(mode, arguments, place.latitude, str(geo.forecast_url), str(geo.archive_url))
        except (AgricultureError, ValueError, TypeError) as exc:
            return ToolResult.failure(f"not computed: {exc}")
        refusal = await _declared(context, "open_meteo", f"agricultural weather ({mode}) for "
                                                         f"{place.name or 'the place asked'}")
        if refusal:
            return ToolResult.failure(refusal)
        try:
            answers = [await _fetch(url(place.latitude, place.longitude), context) for url in plan]
        except Exception as exc:                          # timeouts, HTTP errors, too large, not JSON
            return ToolResult.failure(f"Open-Meteo not reached: {exc}")
        notes = [f"place: {place.title()} ({place.source})",
                 "weather: Open-Meteo (open-meteo.com, CC BY 4.0): forecasts are model output; the ERA5 archive is "
                 "a 9-25 km reanalysis (a valley or a coast can differ: a station of the user is better)"]
        try:
            result, more = await asyncio.to_thread(self._compute, mode, arguments, answers, place, context)
        except (AgricultureError, KeyError, TypeError, ValueError) as exc:
            return ToolResult.failure(f"not computed: {exc}")
        return _result(f"agri weather {mode}", result, context, notes + more)

    def _plan(self, mode: str, arguments: dict, latitude: float, forecast_base: str, archive_base: str) -> list:
        """The Open-Meteo URLs to fetch, as functions of (lat, lon)."""
        from engine.domains.everyday.agriculture import AgricultureError, weather

        today = date.today()
        past = max(0, min(92, int(arguments.get("past_days") if arguments.get("past_days") is not None else 7)))
        days = max(1, min(16, int(arguments.get("days") or 7)))
        if mode in ("water", "et0", "disease", "spray"):
            if mode == "water" and arguments.get("start"):
                since = (today - date.fromisoformat(str(arguments["start"])[:10])).days
                past = max(past, min(since, 92)) if since > 0 else past
            return [lambda lat, lon: weather.forecast_url(forecast_base, lat, lon, past, days)]
        if mode == "gdd":
            start = date.fromisoformat(str(arguments.get("start") or f"{today.year}-01-01")[:10])
            if start >= today:
                raise AgricultureError("the season start must be in the past")
            if (today - start).days <= 92:
                gap = (today - start).days
                return [lambda lat, lon: weather.forecast_url(forecast_base, lat, lon, gap, days)]
            archive_end = (today - timedelta(days=6)).isoformat()
            return [lambda lat, lon: weather.archive_url(archive_base, lat, lon, start.isoformat(), archive_end, False),
                    lambda lat, lon: weather.forecast_url(forecast_base, lat, lon, 6, days)]
        if mode == "frost":
            years = max(1, min(30, int(arguments.get("years") or 10)))
            first, last = today.year - years, today.year - 1
            return [lambda lat, lon: weather.archive_url(archive_base, lat, lon, f"{first}-01-01", f"{last}-12-31",
                                                         False)]
        if mode == "chill":
            start = str(arguments.get("start") or f"{today.year - 1}-11-01")[:10]
            end = str(arguments.get("end") or min(today - timedelta(days=6), date(today.year, 2, 28)).isoformat())[:10]
            if (date.fromisoformat(end) - date.fromisoformat(start)).days > 200:
                raise AgricultureError("chill: at most 200 days")
            return [lambda lat, lon: weather.archive_url(archive_base, lat, lon, start, end, True)]
        year = int(arguments.get("year") or (today.year - 1))
        start, end = (f"{year}-04-01", f"{year}-10-31") if latitude >= 0 else (f"{year - 1}-10-01", f"{year}-04-30")
        if date.fromisoformat(end) > today - timedelta(days=6):
            raise AgricultureError(f"the {year} season is not over yet in the archive: give a past year")
        return [lambda lat, lon: weather.archive_url(archive_base, lat, lon, start, end, False)]

    def _compute(self, mode: str, arguments: dict, answers: list[dict], place, context: ToolContext):
        from engine.domains.everyday.agriculture import crops, et0, risk, thermal, water, weather

        notes: list[str] = []
        lat = place.latitude
        if mode in ("water", "et0", "disease", "spray"):
            data = answers[0]
            altitude = data.get("elevation")
            if altitude is None:
                altitude = place.elevation_m or 0.0
                notes.append("altitude of the model cell not given: the place's altitude used")
            days, hours, own = weather.open_meteo_days(data)
            if mode == "spray":
                options = _options(context)
                today = date.today().isoformat()
                upcoming = [h for h in hours if str(h.get("time"))[:10] >= today][:72]
                return risk.spray_windows(upcoming, options.spray_wind_min_ms, options.spray_wind_max_ms,
                                          options.spray_temp_max_c, options.spray_temp_min_c, options.spray_rh_min,
                                          int(options.spray_rain_free_hours), options.spray_gust_max_ms), notes
            if mode == "disease":
                daily = [{"date": d["date"], "tmax": d["tmax"], "tmin": d["tmin"], "tmean": d["tmean"],
                          "rain": d["rain"]} for d in days]
                return {"downy_mildew": risk.downy_mildew_310(daily, arguments.get("shoots_cm"), arguments.get("bbch")),
                        "olive_fly_window": risk.olive_fly(daily)}, notes + [
                    "olive fly: degree days of this window only; for the season use mode gdd with preset olive_fly"]
            table, differences = [], []
            for row in days:
                if row.get("partial"):
                    table.append({"date": row["date"], "et0_mm": None, "note": "partial day", "rain_mm": row["rain"]})
                    continue
                value = et0.et0_daily(row["tmax"], row["tmin"], lat, float(altitude), row["date"], rs=row["rs"],
                                      ea=row["ea"], wind=row["wind"], wind_height=weather.WIND_HEIGHT_OPEN_METEO)
                entry = {"date": row["date"], "et0_mm": value["et0_mm_day"], "rain_mm": row["rain"],
                         "tmax": row["tmax"], "tmin": row["tmin"]}
                if own.get(row["date"]) is not None:
                    entry["et0_open_meteo_mm"] = own[row["date"]]
                    differences.append(value["et0_mm_day"] - float(own[row["date"]]))
                table.append(entry)
            notes.append(f"{et0.SOURCE}: Rs from the hourly shortwave radiation, ea from the hourly dew point, wind "
                         "converted from 10 m to 2 m (eq. 47), G = 0")
            if differences:
                mean = sum(differences) / len(differences)
                notes.append(f"cross-check: CarlEgid's ET0 minus Open-Meteo's own FAO-56 ET0 = {mean:+.2f} mm/day on "
                             f"average over {len(differences)} days")
            if mode == "et0":
                return {"days": table}, notes
            if not arguments.get("crop"):
                return {"days": table, "note": "give the crop (and its season start) for the irrigation need"}, notes
            balance_days = [{"date": r["date"], "et0": r["et0_mm"], "rain": r["rain_mm"]} for r in table]
            start = str(arguments.get("start") or "")
            key = crops.crop_key(str(arguments["crop"]))
            kc_fixed = None
            if not start:
                info = crops.crop_info(key)
                kc_fixed = info["kc_mid"]
                notes.append(f"season start not given: Kc mid ({kc_fixed}) used for every day; give the planting / "
                             "leaf-out date for the Kc curve")
            balance = water.water_balance(
                balance_days, key, start or None, arguments.get("stage_lengths"), arguments.get("texture") or "loam",
                initial_depletion_mm=float(arguments.get("initial_depletion_mm") or 0.0),
                method=str(arguments.get("method") or "drip"), kc_fixed=kc_fixed, area_m2=arguments.get("area_m2"),
                plants=arguments.get("plants"))
            if not arguments.get("texture"):
                notes.append("soil texture not given: loam assumed (FAO-56 Table 19): ask the user")
            if not arguments.get("initial_depletion_mm"):
                notes.append("the balance starts at field capacity on the first past day (after rain or an "
                             "irrigation): give initial_depletion_mm or a soil-moisture reading otherwise")
            today = date.today().isoformat()
            balance["next_irrigations"] = [d for d in balance["days"] if d.get("irrigate_net_mm") and d["date"] >= today]
            return balance, notes
        if mode == "gdd":
            rows: dict[str, dict] = {}
            for answer in answers:
                for row in weather.daily_rows(answer):
                    if row["date"] not in rows and row.get("tmax") is not None:
                        rows[row["date"]] = row
            base, upper = arguments.get("base_c"), arguments.get("upper_c")
            if arguments.get("preset"):
                preset = thermal.BASES[str(arguments["preset"])]
                base, upper = preset[0], preset[1]
                notes.append(f"base {base} °C, upper {upper} °C: {preset[2]}")
            if base is None:
                raise ValueError("give base_c (from the crop's / pest's source) or a preset: "
                                 + ", ".join(thermal.BASES))
            result = thermal.gdd_series(sorted(rows.values(), key=lambda r: r["date"]), float(base),
                                        None if upper is None else float(upper), str(arguments.get("method") or "average"),
                                        str(arguments.get("start") or "")[:10] or None, None,
                                        arguments.get("target"))
            today = date.today().isoformat()
            result["to_date"] = next((r["cumulative"] for r in reversed(result["daily"]) if r["date"] <= today), 0)
            result["daily"] = result["daily"][-21:]
            notes.append("past days from the ERA5 archive / the forecast's past days, then the forecast days")
            return result, notes
        if mode == "frost":
            rows = weather.daily_rows(answers[0])
            return thermal.frost_statistics(rows, 0.0, lat), notes
        if mode == "chill":
            hours = [{"time": h["time"], "temperature": h["temperature"]} for h in weather.hourly_rows(answers[0])]
            return thermal.chilling(hours), notes
        rows = weather.daily_rows(answers[0])
        year = int(arguments.get("year") or (date.today().year - 1))
        if mode == "winkler":
            return thermal.winkler(rows, lat, year), notes
        return thermal.huglin(rows, lat, year), notes
