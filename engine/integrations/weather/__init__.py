"""
Weather of a place for the main loop's `weather` tool (engine/tools/web/weather.py): the place, the Open-Meteo
request, a compact text table and a chart drawn by CarlEgid itself. The model never copies numbers by hand: the
table is what it reports, the chart is a file the tool makes.

  place      a name -> the offline GeoNames file when the user installed it (geography.geonames_file), else the
             Open-Meteo geocoding API (first match, its country shown, the other matches listed so the model can ask);
             "here" / nothing -> engine.domains.science.astronomy.resolve_place (the home place of Settings, else the IP place known
             by the location service, refreshed once when `location.lookup` allows automatic lookups)
  request    one Open-Meteo forecast call: hourly + daily + current values, past_days 0-92, forecast_days 1-16,
             timezone=auto (every time is the place's local time)
  table      units stated once, a daily summary, hourly rows at a step that keeps the table short
  chart      a PNG with one panel per requested variable: Matplotlib when the engine's Python has it, else Pillow
             (engine.formats.geodata.render.line_charts), so a chart is always possible

The Open-Meteo client pieces shared with the Geography agent live in engine.domains.humanities.geography.meteo (weather codes) and
engine.domains.humanities.geography.fetch_json (bounded size and time, CarlEgid's user agent).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
SOURCE_LINE = ("Source: Open-Meteo (open-meteo.com), weather data CC BY 4.0; forecasts are model output, not "
               "certainties.")
MAX_FORECAST_DAYS, MAX_PAST_DAYS = 16, 92
MAX_HOURLY_ROWS = 72                       # the hourly table keeps one row every N hours to stay under this
HOURLY_STEPS = (1, 2, 3, 6, 12, 24)


@dataclass(frozen=True)
class Variable:
    api: str                  # Open-Meteo hourly variable
    column: str               # header in the hourly table
    label: str                # chart panel title
    chart: bool = True        # drawn in the chart (directions and sky codes are not)


VARIABLES: dict[str, Variable] = {
    "temperature": Variable("temperature_2m", "temp", "Temperature"),
    "apparent_temperature": Variable("apparent_temperature", "feels", "Feels like"),
    "precipitation": Variable("precipitation", "rain", "Precipitation"),
    "precipitation_probability": Variable("precipitation_probability", "rain%", "Precipitation probability"),
    "wind": Variable("wind_speed_10m", "wind", "Wind speed"),
    "gusts": Variable("wind_gusts_10m", "gusts", "Wind gusts"),
    "wind_direction": Variable("wind_direction_10m", "dir", "Wind direction", chart=False),
    "humidity": Variable("relative_humidity_2m", "RH", "Relative humidity"),
    "cloud_cover": Variable("cloud_cover", "cloud", "Cloud cover"),
    "weather": Variable("weather_code", "sky", "Sky", chart=False),
}
DEFAULT_VARIABLES = ("temperature", "precipitation", "precipitation_probability", "wind", "gusts", "wind_direction",
                     "humidity", "weather")
ALIASES = {"temp": "temperature", "temperatura": "temperature", "feels_like": "apparent_temperature",
           "rain": "precipitation", "pioggia": "precipitation", "rain_probability": "precipitation_probability",
           "wind_speed": "wind", "vento": "wind", "wind_gusts": "gusts", "raffiche": "gusts",
           "relative_humidity": "humidity", "umidita": "humidity", "umidità": "humidity", "clouds": "cloud_cover",
           "sky": "weather", "weather_code": "weather"}
DAILY = ("weather_code", "temperature_2m_min", "temperature_2m_max", "precipitation_sum",
         "precipitation_probability_max", "wind_speed_10m_max", "wind_gusts_10m_max", "wind_direction_10m_dominant")
HERE_WORDS = {"", "here", "qui", "qua", "where i am", "my location", "current location", "dove sono", "dove mi trovo",
              "la mia posizione", "ici", "aqui", "aquí", "hier"}
COUNTRY_ALIASES = {"uk": "gb", "united kingdom": "gb", "regno unito": "gb", "great britain": "gb",
                   "gran bretagna": "gb", "inghilterra": "england", "usa": "us", "united states": "us",
                   "stati uniti": "us", "italia": "it", "italy": "it"}
COMPASS = ("N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW")


class WeatherError(RuntimeError):
    """A place or an answer that could not be used (the message is for the model)."""


@dataclass
class Place:
    latitude: float
    longitude: float
    name: str = ""
    country: str = ""
    elevation_m: float | None = None
    source: str = ""                                       # how it was found, said in the result
    alternatives: list[str] = field(default_factory=list)  # other matches of an ambiguous name
    private: bool = False                                  # the computer's own place for a network user: no coordinates

    def title(self) -> str:
        name = ", ".join(p for p in (self.name, self.country) if p) or "the point"
        if self.private:
            return name
        elevation = f", {self.elevation_m:.0f} m" if isinstance(self.elevation_m, (int, float)) else ""
        return f"{name} (lat {self.latitude:.4f}, lon {self.longitude:.4f}{elevation})"


# --------------------------------------------------------------------------- #
# Arguments
# --------------------------------------------------------------------------- #

def is_here(place: str | None) -> bool:
    from engine.domains.humanities.geography.places import fold
    return fold(str(place or "")).strip(" .?!") in HERE_WORDS


def variables_of(requested: Any) -> list[str]:
    """The variables asked (aliases accepted, unknown names refused); none = the defaults."""
    if isinstance(requested, str):
        requested = [part for part in requested.replace(";", ",").split(",")]
    names: list[str] = []
    for item in requested or []:
        key = str(item).strip().lower().replace(" ", "_").replace("-", "_")
        key = ALIASES.get(key, key)
        if key not in VARIABLES:
            raise WeatherError(f"unknown variable {item!r}: use {', '.join(VARIABLES)}")
        if key not in names:
            names.append(key)
    return names or list(DEFAULT_VARIABLES)


def clamp_days(days: Any, past_days: Any) -> tuple[int, int]:
    try:
        forecast = int(days if days not in (None, "") else 3)
        past = int(past_days or 0)
    except (TypeError, ValueError) as exc:
        raise WeatherError("days and past_days are whole numbers") from exc
    return max(1, min(MAX_FORECAST_DAYS, forecast)), max(0, min(MAX_PAST_DAYS, past))


# --------------------------------------------------------------------------- #
# Place search
# --------------------------------------------------------------------------- #

def split_place(text: str) -> tuple[str, str]:
    """'Oxford, UK' -> ('Oxford', 'UK'): the geocoder wants the name alone, the rest narrows the matches."""
    name, _, hint = str(text).partition(",")
    return name.strip(), hint.strip()


def geocoding_url(name: str, count: int = 10, base: str = GEOCODING_URL) -> str:
    return f"{base}?{urlencode({'name': name, 'count': count, 'language': 'en', 'format': 'json'})}"


def _hint_matches(row: dict, hint: str) -> bool:
    from engine.domains.humanities.geography.places import fold

    wanted = fold(hint)
    wanted = COUNTRY_ALIASES.get(wanted, wanted)
    fields = (row.get("country"), row.get("country_code"), row.get("admin1"), row.get("admin2"))
    return any(wanted and fold(str(value or "")) == wanted for value in fields)


def _describe(row: dict) -> str:
    region = row.get("admin1") or ""
    country = row.get("country") or row.get("country_code") or ""
    return f"{row.get('name')} ({', '.join(p for p in (region, country) if p)})"


def choose_place(rows: list[dict], query: str, source: str) -> Place:
    """The first match (after the hint after a comma, when given); the others listed for an ambiguous name."""
    name, hint = split_place(query)
    if hint:
        narrowed = [row for row in rows if _hint_matches(row, hint)]
        rows = narrowed or rows
    if not rows:
        raise WeatherError(f"no place called {name!r} was found: check the spelling or give the coordinates")
    first = rows[0]
    region = first.get("admin1") or ""
    country = ", ".join(p for p in (region, first.get("country") or first.get("country_code") or "") if p)
    others = [_describe(row) for row in rows[1:6]
              if (row.get("country_code"), row.get("admin1")) != (first.get("country_code"), first.get("admin1"))]
    return Place(float(first["latitude"]), float(first["longitude"]), str(first.get("name") or name), country,
                 first.get("elevation") if first.get("elevation") is not None else first.get("elevation_m"),
                 source, others[:4])


def parse_geocoding(data: Any) -> list[dict]:
    if not isinstance(data, dict):
        raise WeatherError("the geocoding answer is not readable")
    if data.get("error"):
        raise WeatherError(f"Open-Meteo geocoding: {data.get('reason') or 'error'}")
    return [row for row in data.get("results") or []
            if isinstance(row, dict) and row.get("latitude") is not None and row.get("longitude") is not None]


# --------------------------------------------------------------------------- #
# Forecast request and parsing
# --------------------------------------------------------------------------- #

def forecast_url(place: Place, days: int, past_days: int, imperial: bool = False, base: str = "") -> str:
    from engine.domains.humanities.geography.meteo import FORECAST_URL

    hourly = ",".join(v.api for v in VARIABLES.values())
    query = {"latitude": f"{place.latitude:.4f}", "longitude": f"{place.longitude:.4f}", "hourly": hourly,
             "daily": ",".join(DAILY), "current": hourly, "timezone": "auto", "forecast_days": days,
             "past_days": past_days}
    if imperial:
        query.update(temperature_unit="fahrenheit", wind_speed_unit="mph", precipitation_unit="inch")
    return f"{base or FORECAST_URL}?{urlencode(query)}"


@dataclass
class Forecast:
    timezone: str
    utc_offset_s: int
    times: list[str]                         # local ISO times of the hours
    hourly: dict[str, list]                  # variable key -> values, same length as times (None where missing)
    hourly_units: dict[str, str]
    daily: list[dict]                        # one dict per day (date + the DAILY values)
    daily_units: dict[str, str]
    current: dict | None
    elevation_m: float | None


def _column(values: Any, length: int) -> list:
    """A value list of exactly `length` items: a short or broken list is padded with None, never shifted."""
    values = list(values) if isinstance(values, (list, tuple)) else []
    return (values + [None] * length)[:length]


def parse_forecast(data: Any) -> Forecast:
    if not isinstance(data, dict):
        raise WeatherError("the forecast answer is not readable")
    if data.get("error"):
        raise WeatherError(f"Open-Meteo: {data.get('reason') or 'error'}")
    hourly = data.get("hourly") or {}
    times = [str(t) for t in hourly.get("time") or []]
    if not times:
        raise WeatherError("Open-Meteo returned no hourly values for this place")
    units = data.get("hourly_units") or {}
    series = {key: _column(hourly.get(v.api), len(times)) for key, v in VARIABLES.items()}
    series_units = {key: str(units.get(v.api) or "") for key, v in VARIABLES.items()}
    daily_raw = data.get("daily") or {}
    days = [str(d) for d in daily_raw.get("time") or []]
    daily_columns = {name: _column(daily_raw.get(name), len(days)) for name in DAILY}
    daily = [{"date": day, **{name: daily_columns[name][i] for name in DAILY}} for i, day in enumerate(days)]
    current = data.get("current") if isinstance(data.get("current"), dict) else None
    return Forecast(str(data.get("timezone") or "UTC"), int(data.get("utc_offset_seconds") or 0), times, series,
                    series_units, daily, {k: str(v) for k, v in (data.get("daily_units") or {}).items()}, current,
                    data.get("elevation"))


# --------------------------------------------------------------------------- #
# Text table
# --------------------------------------------------------------------------- #

def compass(degrees: Any) -> str:
    try:
        return COMPASS[int((float(degrees) % 360) / 22.5 + 0.5) % 16]
    except (TypeError, ValueError):
        return "-"


def _cell(key: str, value: Any) -> str:
    from engine.domains.humanities.geography.meteo import describe_code

    if value is None:
        return "-"
    if key == "wind_direction":
        return compass(value)
    if key == "weather":
        return describe_code(value)
    if isinstance(value, float):
        return f"{value:.1f}".rstrip("0").rstrip(".") if abs(value) < 1000 else f"{value:.0f}"
    return str(value)


def _offset_text(seconds: int) -> str:
    sign = "+" if seconds >= 0 else "-"
    hours, minutes = divmod(abs(int(seconds)) // 60, 60)
    return f"UTC{sign}{hours:02d}:{minutes:02d}"


def hourly_step(rows: int) -> int:
    """Hours between two table rows: a round step when one fits, else whole days (long past + future ranges)."""
    fitting = next((s for s in HOURLY_STEPS if rows / s <= MAX_HOURLY_ROWS), None)
    return fitting or 24 * -(-rows // (24 * MAX_HOURLY_ROWS))


def _rows(lines: list[list[str]]) -> list[str]:
    widths = [max(len(row[i]) for row in lines) for i in range(len(lines[0]))]
    return ["  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip() for row in lines]


def table(forecast: Forecast, variables: list[str], past_days: int) -> str:
    """The compact text the model reads: units, now, one line per day, hourly rows."""
    units = forecast.hourly_units
    unit_parts = [f"{VARIABLES[key].column} {units.get(key)}" for key in variables
                  if units.get(key) and key not in ("weather", "wind_direction")
                  and not VARIABLES[key].column.endswith(units.get(key))]
    out = [f"Times: local time of the place ({forecast.timezone}, {_offset_text(forecast.utc_offset_s)}).",
           "Units: " + (", ".join(unit_parts) or "-") + (", dir = wind from" if "wind_direction" in variables else "")
           + "."]
    current = forecast.current or {}
    if current:
        now = [f"{VARIABLES[key].column} {_cell(key, current.get(VARIABLES[key].api))}" for key in variables]
        out.append(f"Now ({str(current.get('time') or '').replace('T', ' ')}): " + ", ".join(now))
    if forecast.daily:
        du = forecast.daily_units
        header = ["date", "sky", f"min {du.get('temperature_2m_min', '')}", f"max {du.get('temperature_2m_max', '')}",
                  f"rain {du.get('precipitation_sum', '')}", "rain%", f"wind max {du.get('wind_speed_10m_max', '')}",
                  "gusts max", "dir"]
        lines = [[h.strip() for h in header]]
        for day in forecast.daily:
            lines.append([day["date"], _cell("weather", day["weather_code"]), _cell("t", day["temperature_2m_min"]),
                          _cell("t", day["temperature_2m_max"]), _cell("p", day["precipitation_sum"]),
                          _cell("p", day["precipitation_probability_max"]), _cell("w", day["wind_speed_10m_max"]),
                          _cell("g", day["wind_gusts_10m_max"]),
                          _cell("wind_direction", day["wind_direction_10m_dominant"])])
        out += ["", "Daily:"] + _rows(lines)
    indices = list(range(len(forecast.times)))
    now_text = str(current.get("time") or "")
    if past_days == 0 and now_text:
        hour = now_text[:13]                                 # from the current hour on: the past hours are not news
        indices = [i for i in indices if forecast.times[i][:13] >= hour] or indices
    step = hourly_step(len(indices))
    indices = indices[::step]
    lines = [["time"] + [VARIABLES[key].column for key in variables]]
    for i in indices:
        lines.append([forecast.times[i].replace("T", " ")] + [_cell(key, forecast.hourly[key][i]) for key in variables])
    out += ["", f"Hourly ({'every hour' if step == 1 else f'every {step} hours'}; the chart has every hour):"]
    out += _rows(lines)
    return "\n".join(out)


# --------------------------------------------------------------------------- #
# Chart
# --------------------------------------------------------------------------- #

def chartable(variables: list[str]) -> list[str]:
    return [key for key in variables if VARIABLES[key].chart]


def _parse_time(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def draw_chart(forecast: Forecast, variables: list[str], title: str, target: Path, width: int = 1000) -> Path:
    """One panel per variable over the hours (local time). Matplotlib when installed in the engine, else Pillow."""
    keys = chartable(variables)
    if not keys:
        raise WeatherError("none of the variables asked can be drawn (wind direction and sky are table-only)")
    try:
        import matplotlib  # noqa: F401
    except ImportError:
        return _draw_pillow(forecast, keys, title, target, width)
    return _draw_matplotlib(forecast, keys, title, target, width)


def _panel_label(forecast: Forecast, key: str) -> str:
    unit = forecast.hourly_units.get(key) or ""
    return f"{VARIABLES[key].label} ({unit})" if unit else VARIABLES[key].label


def _draw_pillow(forecast: Forecast, keys: list[str], title: str, target: Path, width: int) -> Path:
    from engine.formats.geodata.render import line_charts

    xs = list(range(len(forecast.times)))
    ticks = [(float(i), forecast.times[i][5:10]) for i in xs if forecast.times[i][11:13] == "00"]
    if len(xs) <= 96:                                       # a few days: noon labelled too
        ticks += [(float(i), "12:00") for i in xs if forecast.times[i][11:13] == "12"]
    panels = [(_panel_label(forecast, key), xs, forecast.hourly[key]) for key in keys]
    return line_charts(panels, f"local time ({forecast.timezone})", target, width, title, sorted(ticks))


def _draw_matplotlib(forecast: Forecast, keys: list[str], title: str, target: Path, width: int) -> Path:
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.dates import AutoDateLocator, DateFormatter
    from matplotlib.figure import Figure

    times = [_parse_time(t) for t in forecast.times]
    figure = Figure(figsize=(width / 100, 1.9 * len(keys) + 0.8), dpi=100)
    FigureCanvasAgg(figure)                                  # no pyplot: safe outside the main thread
    axes = figure.subplots(len(keys), 1, sharex=True, squeeze=False)[:, 0]
    colours = ("#d62728", "#1f77b4", "#2ca02c", "#ff7f0e", "#9467bd", "#17becf", "#8c564b", "#7f7f7f")
    for index, (axis, key) in enumerate(zip(axes, keys)):
        points = [(t, v) for t, v in zip(times, forecast.hourly[key]) if t is not None]
        values = [v if v is not None else float("nan") for _, v in points]
        moments = [t for t, _ in points]
        colour = colours[index % len(colours)]
        if key == "precipitation":
            axis.bar(moments, values, width=1 / 24, color=colour, align="edge")
        else:
            axis.plot(moments, values, color=colour, linewidth=1.6)
        axis.set_ylabel(_panel_label(forecast, key), fontsize=8)
        axis.grid(True, alpha=0.3)
    axes[-1].xaxis.set_major_locator(AutoDateLocator())
    axes[-1].xaxis.set_major_formatter(DateFormatter("%d/%m %H:%M"))
    axes[-1].set_xlabel(f"local time ({forecast.timezone})", fontsize=8)
    figure.suptitle(title[:150], fontsize=10)
    figure.autofmt_xdate()
    target.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(target, format="png")
    return target
