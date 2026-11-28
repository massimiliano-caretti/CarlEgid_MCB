"""
Meteorology: the usual calculations with their formulas named, and the Open-Meteo client (forecast, current
conditions, the ERA5 archive for past days and climate normals). Open-Meteo is free, anonymous and keyless for
non-commercial use (CC BY 4.0 data): the tool declares the use first (online.ensure_online) and cites it.

Formulas (temperatures in °C unless named):
  dew point / relative humidity   Magnus form, Alduchov & Eskridge (1996): a = 17.625, b = 243.04 °C
  heat index                      NWS Rothfusz regression with its adjustments (Steadman's simple form below 80 °F)
  wind chill                      Environment Canada / NWS 2001 (T <= 10 °C, wind > 4.8 km/h)
  humidex                         Masterton & Richardson (1979)
  sea-level pressure              barometric reduction with the standard lapse rate (0.0065 K/m)
  standard atmosphere             ICAO / ISA troposphere (0-11 km)
  cloud base                      Espy: ~125 m per °C of dew-point depression (convective cloud base)
  Beaufort                        WMO wind-speed bands (m/s, 10 m)
  potential temperature           Poisson's equation, R/cp = 0.2857
"""

from __future__ import annotations

import math
from urllib.parse import urlencode

from engine.domains.humanities.geography import GeographyError

MAGNUS_A, MAGNUS_B = 17.625, 243.04
BEAUFORT_UPPER_MS = (0.5, 1.6, 3.4, 5.5, 8.0, 10.8, 13.9, 17.2, 20.8, 24.5, 28.5, 32.7)
BEAUFORT_NAMES = ("calm", "light air", "light breeze", "gentle breeze", "moderate breeze", "fresh breeze",
                  "strong breeze", "near gale", "gale", "strong gale", "storm", "violent storm", "hurricane force")
WMO_CODES = {0: "clear sky", 1: "mainly clear", 2: "partly cloudy", 3: "overcast", 45: "fog",
             48: "depositing rime fog", 51: "light drizzle", 53: "moderate drizzle", 55: "dense drizzle",
             56: "light freezing drizzle", 57: "dense freezing drizzle", 61: "slight rain", 63: "moderate rain",
             65: "heavy rain", 66: "light freezing rain", 67: "heavy freezing rain", 71: "slight snow fall",
             73: "moderate snow fall", 75: "heavy snow fall", 77: "snow grains", 80: "slight rain showers",
             81: "moderate rain showers", 82: "violent rain showers", 85: "slight snow showers",
             86: "heavy snow showers", 95: "thunderstorm", 96: "thunderstorm with slight hail",
             99: "thunderstorm with heavy hail"}
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
DAILY = ("weather_code", "temperature_2m_max", "temperature_2m_min", "precipitation_sum",
         "precipitation_probability_max", "wind_speed_10m_max", "wind_gusts_10m_max", "wind_direction_10m_dominant",
         "sunrise", "sunset", "uv_index_max")
CURRENT = ("temperature_2m", "relative_humidity_2m", "apparent_temperature", "precipitation", "weather_code",
           "cloud_cover", "pressure_msl", "wind_speed_10m", "wind_direction_10m", "wind_gusts_10m")
HOURLY = ("temperature_2m", "relative_humidity_2m", "dew_point_2m", "precipitation_probability", "precipitation",
          "weather_code", "pressure_msl", "cloud_cover", "wind_speed_10m", "wind_direction_10m")
ARCHIVE_DAILY = ("temperature_2m_mean", "temperature_2m_max", "temperature_2m_min", "precipitation_sum")


# --------------------------------------------------------------------------- #
# Calculations
# --------------------------------------------------------------------------- #

def dew_point(temperature_c: float, relative_humidity: float) -> float:
    rh = float(relative_humidity)
    if not 0 < rh <= 100:
        raise GeographyError("relative humidity must be in (0, 100] %")
    gamma = math.log(rh / 100) + MAGNUS_A * temperature_c / (MAGNUS_B + temperature_c)
    return MAGNUS_B * gamma / (MAGNUS_A - gamma)


def relative_humidity(temperature_c: float, dew_point_c: float) -> float:
    return 100 * math.exp(MAGNUS_A * dew_point_c / (MAGNUS_B + dew_point_c)
                          - MAGNUS_A * temperature_c / (MAGNUS_B + temperature_c))


def heat_index(temperature_c: float, relative_humidity_pct: float) -> float:
    """NWS heat index (°C) from air temperature and relative humidity."""
    t = temperature_c * 9 / 5 + 32
    rh = float(relative_humidity_pct)
    simple = 0.5 * (t + 61.0 + (t - 68.0) * 1.2 + rh * 0.094)
    if (simple + t) / 2 < 80:
        hi = simple
    else:
        hi = (-42.379 + 2.04901523 * t + 10.14333127 * rh - 0.22475541 * t * rh - 6.83783e-3 * t * t
              - 5.481717e-2 * rh * rh + 1.22874e-3 * t * t * rh + 8.5282e-4 * t * rh * rh - 1.99e-6 * t * t * rh * rh)
        if rh < 13 and 80 <= t <= 112:
            hi -= (13 - rh) / 4 * math.sqrt((17 - abs(t - 95)) / 17)
        elif rh > 85 and 80 <= t <= 87:
            hi += (rh - 85) / 10 * (87 - t) / 5
    return (hi - 32) * 5 / 9


def wind_chill(temperature_c: float, wind_kmh: float) -> float | None:
    """Wind chill (°C); None outside its validity (T > 10 °C or wind <= 4.8 km/h)."""
    if temperature_c > 10 or wind_kmh <= 4.8:
        return None
    v = wind_kmh ** 0.16
    return 13.12 + 0.6215 * temperature_c - 11.37 * v + 0.3965 * temperature_c * v


def humidex(temperature_c: float, dew_point_c: float) -> float:
    vapour = 6.11 * math.exp(5417.7530 * (1 / 273.16 - 1 / (273.15 + dew_point_c)))
    return temperature_c + 0.5555 * (vapour - 10)


def sea_level_pressure(station_hpa: float, elevation_m: float, temperature_c: float) -> float:
    h = float(elevation_m)
    return station_hpa * (1 - 0.0065 * h / (temperature_c + 0.0065 * h + 273.15)) ** -5.257


def standard_atmosphere(altitude_m: float) -> dict:
    h = float(altitude_m)
    if not -500 <= h <= 11_000:
        raise GeographyError("the standard troposphere formula covers -500 .. 11,000 m")
    temperature = 15.0 - 0.0065 * h
    pressure = 1013.25 * (1 - 2.25577e-5 * h) ** 5.25588
    density = pressure * 100 / (287.05 * (temperature + 273.15))
    return {"temperature_c": round(temperature, 2), "pressure_hpa": round(pressure, 2),
            "density_kg_m3": round(density, 4)}


def cloud_base_m(temperature_c: float, dew_point_c: float) -> float:
    return max(0.0, 125.0 * (temperature_c - dew_point_c))


def beaufort(wind_ms: float) -> tuple[int, str]:
    force = next((i for i, upper in enumerate(BEAUFORT_UPPER_MS) if wind_ms < upper), 12)
    return force, BEAUFORT_NAMES[force]


def potential_temperature(temperature_c: float, pressure_hpa: float) -> float:
    return (temperature_c + 273.15) * (1000 / pressure_hpa) ** 0.2857 - 273.15


def calculate(quantity: str, args: dict) -> dict:
    """One named calculation with its inputs (the tool's 'meteo' operation)."""
    def need(*names):
        try:
            return [float(args[n]) for n in names]
        except (KeyError, TypeError, ValueError) as exc:
            raise GeographyError(f"{quantity} needs {', '.join(names)}") from exc

    if quantity == "dew_point":
        t, rh = need("temperature_c", "relative_humidity")
        return {"dew_point_c": round(dew_point(t, rh), 2), "formula": "Magnus (Alduchov & Eskridge 1996)"}
    if quantity == "relative_humidity":
        t, td = need("temperature_c", "dew_point_c")
        return {"relative_humidity_pct": round(relative_humidity(t, td), 1), "formula": "Magnus"}
    if quantity == "heat_index":
        t, rh = need("temperature_c", "relative_humidity")
        return {"heat_index_c": round(heat_index(t, rh), 1), "formula": "NWS Rothfusz regression"}
    if quantity == "wind_chill":
        t, v = need("temperature_c", "wind_kmh")
        value = wind_chill(t, v)
        return {"wind_chill_c": None if value is None else round(value, 1), "formula": "Environment Canada / NWS 2001",
                "note": "" if value is not None else "not defined above 10 °C or below 4.8 km/h"}
    if quantity == "humidex":
        t, td = need("temperature_c", "dew_point_c")
        return {"humidex": round(humidex(t, td), 1), "formula": "Masterton & Richardson (1979)"}
    if quantity == "sea_level_pressure":
        p, h, t = need("station_pressure_hpa", "elevation_m", "temperature_c")
        return {"sea_level_pressure_hpa": round(sea_level_pressure(p, h, t), 1),
                "formula": "barometric reduction, lapse rate 0.0065 K/m"}
    if quantity == "standard_atmosphere":
        (h,) = need("altitude_m")
        return {**standard_atmosphere(h), "formula": "ICAO standard atmosphere (troposphere)"}
    if quantity == "cloud_base":
        t, td = need("temperature_c", "dew_point_c")
        return {"cloud_base_m_above_ground": round(cloud_base_m(t, td)), "formula": "Espy, 125 m/°C"}
    if quantity == "beaufort":
        (v,) = need("wind_ms")
        force, name = beaufort(v)
        return {"beaufort": force, "description": name, "formula": "WMO Beaufort bands"}
    if quantity == "potential_temperature":
        t, p = need("temperature_c", "pressure_hpa")
        return {"potential_temperature_c": round(potential_temperature(t, p), 2), "formula": "Poisson, R/cp = 0.2857"}
    raise GeographyError("meteo quantity: dew_point, relative_humidity, heat_index, wind_chill, humidex, "
                         "sea_level_pressure, standard_atmosphere, cloud_base, beaufort, potential_temperature")


# --------------------------------------------------------------------------- #
# Open-Meteo
# --------------------------------------------------------------------------- #

def forecast_url(lat: float, lon: float, days: int = 3, hourly: bool = False, base: str = FORECAST_URL) -> str:
    query = {"latitude": f"{lat:.4f}", "longitude": f"{lon:.4f}", "daily": ",".join(DAILY),
             "current": ",".join(CURRENT), "timezone": "auto", "forecast_days": max(1, min(16, int(days)))}
    if hourly:
        query["hourly"] = ",".join(HOURLY)
    return f"{base}?{urlencode(query)}"


def archive_url(lat: float, lon: float, start: str, end: str, base: str = ARCHIVE_URL) -> str:
    query = {"latitude": f"{lat:.4f}", "longitude": f"{lon:.4f}", "start_date": start, "end_date": end,
             "daily": ",".join(ARCHIVE_DAILY), "timezone": "auto"}
    return f"{base}?{urlencode(query)}"


def describe_code(code) -> str:
    try:
        return WMO_CODES.get(int(code), f"code {code}")
    except (TypeError, ValueError):
        return ""


def summarise_forecast(data: dict, hourly_limit: int = 48) -> dict:
    """The parts of an Open-Meteo answer the model reads: current conditions, one row per day, optional hours."""
    if data.get("error"):
        raise GeographyError(f"Open-Meteo: {data.get('reason') or 'error'}")
    units = data.get("daily_units") or {}
    result: dict = {"place": {"latitude": data.get("latitude"), "longitude": data.get("longitude"),
                              "elevation_m": data.get("elevation"), "timezone": data.get("timezone")}}
    current = data.get("current") or {}
    if current:
        result["current"] = {**current, "weather": describe_code(current.get("weather_code")),
                             "units": data.get("current_units") or {}}
    daily = data.get("daily") or {}
    rows = []
    for i, day in enumerate(daily.get("time") or []):
        row = {"date": day}
        for key, values in daily.items():
            if key != "time" and i < len(values):
                row[key] = values[i]
        row["weather"] = describe_code(row.get("weather_code"))
        rows.append(row)
    result["daily"] = rows
    result["daily_units"] = {k: v for k, v in units.items() if k != "time"}
    hourly = data.get("hourly") or {}
    if hourly.get("time"):
        hours = []
        for i, moment in enumerate(hourly["time"][:hourly_limit]):
            hours.append({"time": moment, **{k: v[i] for k, v in hourly.items() if k != "time" and i < len(v)}})
        result["hourly"] = hours
    return result
