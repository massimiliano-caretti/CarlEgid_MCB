"""
Weather data for the agriculture computations: the Open-Meteo requests (forecast with past days, ERA5 archive) and
the user's weather-station exports, reduced to the daily rows the FAO-56 and degree-day code reads:
{date, tmax, tmin, tmean, ea, rh_max, rh_min, wind (m/s at the station / model height), rs (MJ m-2), rain (mm)}.

Open-Meteo (open-meteo.com, CC BY 4.0, anonymous): hourly temperature, dew point, humidity, wind (m/s at 10 m),
shortwave radiation (W m-2, mean of the preceding hour) and precipitation; its own daily FAO-56 ET0 is kept as a
cross-check of CarlEgid's computation. Days with fewer than 24 hours are partial and say so.

Station exports (CSV / TSV, header names matched case-insensitively, units read from the header):
  Ecowitt ("Outdoor Temperature(℃)", "Outdoor Humidity(%)", "Dew Point(℃)", "Wind(m/s)", "Solar Rad(w/m2)",
  "Daily Rain(mm)"...), Weather Underground ("Temperature", "Dew Point", "Humidity", "Speed", "Gust", "Solar",
  "Precip. Accum."), Davis WeatherLink ("Temp Out", "Hi Temp", "Low Temp", "Out Hum", "Dew Pt.", "Wind Speed",
  "Solar Rad.", "Rain"; two header rows merged) and any CSV with similar names. °F, mph, km/h, knots and inches are
  converted; a header without units is read as metric and the result says so.
"""

from __future__ import annotations

import csv
import io
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

from engine.domains.everyday.agriculture import AgricultureError
from engine.domains.everyday.agriculture.et0 import svp

HOURLY = ("temperature_2m", "relative_humidity_2m", "dew_point_2m", "wind_speed_10m", "wind_gusts_10m",
          "shortwave_radiation", "precipitation")
FORECAST_EXTRA = ("precipitation_probability",)
DAILY = ("et0_fao_evapotranspiration", "precipitation_sum", "temperature_2m_max", "temperature_2m_min",
         "temperature_2m_mean")
WIND_HEIGHT_OPEN_METEO = 10.0


def forecast_url(base: str, lat: float, lon: float, past_days: int = 7, forecast_days: int = 7) -> str:
    query = {"latitude": f"{lat:.4f}", "longitude": f"{lon:.4f}", "hourly": ",".join(HOURLY + FORECAST_EXTRA),
             "daily": ",".join(DAILY), "wind_speed_unit": "ms", "timezone": "auto",
             "past_days": max(0, min(92, int(past_days))), "forecast_days": max(1, min(16, int(forecast_days)))}
    return f"{base}?{urlencode(query)}"


def archive_url(base: str, lat: float, lon: float, start: str, end: str, hourly: bool = True) -> str:
    query = {"latitude": f"{lat:.4f}", "longitude": f"{lon:.4f}", "start_date": start, "end_date": end,
             "daily": ",".join(DAILY), "wind_speed_unit": "ms", "timezone": "auto"}
    if hourly:
        query["hourly"] = ",".join(HOURLY)
    return f"{base}?{urlencode(query)}"


def hourly_rows(data: dict) -> list[dict]:
    """The hourly part of an Open-Meteo answer as rows {time, temperature, rh, tdew, wind, gust, rs_wm2, rain}."""
    if data.get("error"):
        raise AgricultureError(f"Open-Meteo: {data.get('reason') or 'error'}")
    hourly = data.get("hourly") or {}
    times = hourly.get("time") or []

    def column(name):
        values = hourly.get(name) or []
        return [values[i] if i < len(values) else None for i in range(len(times))]

    t, rh, td, wind, gust, rad, rain, prob = (column(n) for n in (
        "temperature_2m", "relative_humidity_2m", "dew_point_2m", "wind_speed_10m", "wind_gusts_10m",
        "shortwave_radiation", "precipitation", "precipitation_probability"))
    return [{"time": times[i], "temperature": t[i], "rh": rh[i], "tdew": td[i], "wind": wind[i], "gust": gust[i],
             "rs_wm2": rad[i], "rain": rain[i], "rain_probability": prob[i]} for i in range(len(times))]


def _mean(values: list[float]) -> float | None:
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def daily_from_hourly(hours: list[dict], expected_per_day: int = 24) -> list[dict]:
    """Daily rows from hourly (or any regular sub-daily) records; ea = mean of e°(Tdew) (else of e°(T) RH)."""
    days: dict[str, list[dict]] = {}
    for row in hours:
        days.setdefault(str(row.get("time"))[:10], []).append(row)
    out = []
    for day, rows in sorted(days.items()):
        temps = [float(r["temperature"]) for r in rows if r.get("temperature") is not None]
        if not temps:
            continue
        eas = []
        for r in rows:
            if r.get("tdew") is not None:
                eas.append(svp(float(r["tdew"])))
            elif r.get("rh") is not None and r.get("temperature") is not None:
                eas.append(svp(float(r["temperature"])) * float(r["rh"]) / 100)
        rhs = [float(r["rh"]) for r in rows if r.get("rh") is not None]
        rad = _mean([float(r["rs_wm2"]) for r in rows if r.get("rs_wm2") is not None])
        rains = [float(r["rain"]) for r in rows if r.get("rain") is not None]
        tmax = max(float(r.get("tmax_record", r["temperature"])) for r in rows if r.get("temperature") is not None)
        tmin = min(float(r.get("tmin_record", r["temperature"])) for r in rows if r.get("temperature") is not None)
        row = {"date": day, "tmax": round(tmax, 2), "tmin": round(tmin, 2), "tmean": round(_mean(temps), 2),
               "ea": round(_mean(eas), 4) if eas else None,
               "rh_max": max(rhs) if rhs else None, "rh_min": min(rhs) if rhs else None,
               "wind": round(_mean([float(r["wind"]) for r in rows if r.get("wind") is not None]) or 0, 3)
               if any(r.get("wind") is not None for r in rows) else None,
               "rs": round(rad * 0.0864, 3) if rad is not None else None,       # W m-2 mean -> MJ m-2 day-1
               "rain": round(sum(rains), 2) if rains else None, "records": len(rows)}
        if len(rows) < expected_per_day:
            row["partial"] = True
        out.append(row)
    return out


def daily_rows(data: dict) -> list[dict]:
    """The daily part of an Open-Meteo answer as rows {date, tmax, tmin, tmean, rain, et0_open_meteo}."""
    if data.get("error"):
        raise AgricultureError(f"Open-Meteo: {data.get('reason') or 'error'}")
    daily = data.get("daily") or {}
    times = daily.get("time") or []

    def value(name, i):
        values = daily.get(name) or []
        return values[i] if i < len(values) else None

    return [{"date": d, "tmax": value("temperature_2m_max", i), "tmin": value("temperature_2m_min", i),
             "tmean": value("temperature_2m_mean", i), "rain": value("precipitation_sum", i),
             "et0_open_meteo": value("et0_fao_evapotranspiration", i)} for i, d in enumerate(times)]


def open_meteo_days(data: dict) -> tuple[list[dict], list[dict], dict]:
    """(daily rows from the hourly data, hourly rows, Open-Meteo's own daily ET0 by date)."""
    hours = hourly_rows(data)
    days = daily_from_hourly(hours)
    daily = data.get("daily") or {}
    own = {d: v for d, v in zip(daily.get("time") or [], daily.get("et0_fao_evapotranspiration") or [])}
    return days, hours, own


# --------------------------------------------------------------------------- #
# Station exports
# --------------------------------------------------------------------------- #

FIELDS = (  # (field, header patterns) in priority order; the first matching column wins
    ("time", r"^(date ?/ ?time|datetime|timestamp|time|date|data|ora|obs.? time)\b"),
    ("tmax_record", r"\b(hi(gh)? temp|temp(erature)? ?(hi|high|max))"),
    ("tmin_record", r"\b(lo(w)? temp|temp(erature)? ?(lo|low|min))"),
    ("temperature", r"(outdoor temp|temp out|outtemp|^temp(erature)?\b|air temp|temperatura)"),
    ("tdew", r"(dew ?p(oin)?t|dewpoint|punto di rugiada)"),
    ("rh", r"(outdoor hum|out hum|^hum(idity)?\b|^rh\b|umidit)"),
    ("gust", r"(gust|hi speed|raffica)"),
    # not "Wind Chill", "Wind Dir", "Wind Run", "Direzione vento" (review 2026-10-29)
    ("wind", r"^(?!.*(chill|dir|gust|run|raffica))(wind( speed)?\b|speed\b|.*windspeed|.*vento)"),
    ("rs_wm2", r"(solar ?rad|^solar\b|radiation|radiazione)"),
    ("rain_daily", r"(daily rain|rain ?day|precip\.? ?accum|pioggia giornaliera)"),
    ("rain", r"(^rain\b(?!.*(rate|event|week|month|year|hour|total))|^precip(itation)?\b(?!.*rate)|^pioggia\b)"),
)


def _unit(header: str) -> str:
    h = header.lower()
    for unit, pattern in (("F", r"°f|℉|\(f\)|\bdeg ?f\b|\bfahrenheit"), ("mph", r"mph"), ("kmh", r"km/h|kmh|kph"),
                          ("kn", r"knots?|\bkn\b|\bkt\b"), ("in", r"\(in\)|\bin/|\binch|\bin\b\)?$"),
                          ("ms", r"m/s"), ("C", r"°c|℃|\(c\)"), ("mm", r"\bmm\b")):
        if re.search(pattern, h):
            return unit
    return ""


def _convert(field: str, value: float, unit: str) -> float:
    if field in ("temperature", "tdew", "tmax_record", "tmin_record") and unit == "F":
        return (value - 32) * 5 / 9
    if field in ("wind", "gust"):
        return value * {"mph": 0.44704, "kmh": 1 / 3.6, "kn": 0.514444}.get(unit, 1.0)
    if field in ("rain", "rain_daily") and unit == "in":
        return value * 25.4
    return value


def _parse_time(text: str) -> str | None:
    text = text.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M", "%Y-%m-%dT%H:%M:%S",
                "%Y-%m-%dT%H:%M", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%m/%d/%y %I:%M %p", "%m/%d/%Y %I:%M %p",
                "%m/%d/%y %H:%M", "%d.%m.%Y %H:%M", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt).isoformat(timespec="minutes")
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text).isoformat(timespec="minutes")
    except ValueError:
        return None


def _number(text: str) -> float | None:
    text = str(text or "").strip().replace(",", ".")
    if text in ("", "--", "---", "n/a", "NA", "null"):
        return None
    match = re.match(r"^-?\d+(\.\d+)?", text)
    return float(match.group(0)) if match else None


def read_station(path: Path, max_rows: int = 500_000, units: dict | None = None) -> dict:
    """A station export -> {daily rows, the columns recognised with their units, notes}."""
    raw = path.read_bytes()[:200 * 1024 * 1024]
    text = raw.decode("utf-8-sig", errors="replace")
    lines = [line for line in text.splitlines() if line.strip()]
    if len(lines) < 2:
        raise AgricultureError(f"{path.name}: no data rows")
    delimiter = max(("\t", ";", ","), key=lambda d: lines[0].count(d))
    rows = list(csv.reader(io.StringIO("\n".join(lines)), delimiter=delimiter))
    header = [h.strip() for h in rows[0]]
    body = rows[1:]
    # Davis WeatherLink: two header rows ("Temp", "Out" / "Hi", "Temp" ...): merged when row 2 has no time
    if body and not _parse_time(" ".join(body[0][:2])) and not _parse_time(body[0][0] if body[0] else ""):
        header = [f"{a} {b}".strip() for a, b in zip(header, [c.strip() for c in body[0]] + [""] * len(header))]
        body = body[1:]
    columns: dict[str, tuple[int, str]] = {}
    for field, pattern in FIELDS:
        used = {i for i, _ in columns.values()}
        candidates = [i for i, name in enumerate(header) if i not in used and re.search(pattern, name.lower())]
        if field != "time":
            # a column of numbers first (a "Wind" column of directions "NNW" is passed over), and for the wind the
            # one that says "speed" (review 2026-10-29)
            numeric = [i for i in candidates if any(i < len(r) and _number(r[i]) is not None for r in body[:50])]
            candidates = numeric or candidates
            if field == "wind":
                candidates.sort(key=lambda i: "speed" not in header[i].lower())
        if candidates:
            columns[field] = (candidates[0], (units or {}).get(field) or _unit(header[candidates[0]]))
    if "time" not in columns:
        raise AgricultureError(f"{path.name}: no date / time column (header: {', '.join(header[:20])})")
    if "temperature" not in columns and "tmax_record" not in columns:
        raise AgricultureError(f"{path.name}: no temperature column (header: {', '.join(header[:20])})")
    time_index = columns["time"][0]
    second_column_time = (time_index + 1 < len(header) and re.match(r"^(time|ora)\b", header[time_index + 1].lower()))
    records, bad = [], 0
    for cells in body[:max_rows]:
        if len(cells) <= time_index:
            continue
        stamp = cells[time_index] + (" " + cells[time_index + 1] if second_column_time and len(cells) > time_index + 1
                                     else "")
        when = _parse_time(stamp)
        if when is None:
            bad += 1
            continue
        record = {"time": when}
        for field, (index, unit) in columns.items():
            if field == "time" or index >= len(cells):
                continue
            value = _number(cells[index])
            if value is not None:
                record[field] = _convert(field, value, unit)
        if "temperature" not in record and "tmax_record" in record and "tmin_record" in record:
            record["temperature"] = (record["tmax_record"] + record["tmin_record"]) / 2
        records.append(record)
    if not records:
        raise AgricultureError(f"{path.name}: no readable rows")
    records.sort(key=lambda r: r["time"])
    per_day = _records_per_day(records)
    rain_note = "no rain column"
    if "rain_daily" in columns:
        rain_note = f"rain: daily maximum of the cumulative column '{header[columns['rain_daily'][0]]}'"
        for record in records:
            record.pop("rain", None)
    elif "rain" in columns:
        rain_note = f"rain: sum of the interval column '{header[columns['rain'][0]]}'"
    days = daily_from_hourly(records, per_day)
    if "rain_daily" in columns:
        maxima: dict[str, float] = {}
        for record in records:
            if record.get("rain_daily") is not None:
                day = record["time"][:10]
                maxima[day] = max(maxima.get(day, 0.0), record["rain_daily"])
        for row in days:
            row["rain"] = round(maxima[row["date"]], 2) if row["date"] in maxima else None
    notes = [rain_note, f"{len(records)} records, about {per_day} per day"]
    unitless = [f for f, (_, unit) in columns.items() if not unit and f not in ("time", "rh")]
    if unitless:
        notes.append("no unit in the header of " + ", ".join(unitless) + ": read as metric (°C, m/s, mm, W/m2); "
                     "say so to the user")
    if bad:
        notes.append(f"{bad} rows with an unreadable time were skipped")
    if "rs_wm2" not in columns:
        notes.append("no solar radiation: ET0 will estimate it from the temperature range (FAO-56 eq. 50)")
    return {"days": days, "columns": {f: header[i] + (f" [{u}]" if u else "") for f, (i, u) in columns.items()},
            "notes": notes}


def _records_per_day(records: list[dict]) -> int:
    counts: dict[str, int] = {}
    for record in records:
        counts[record["time"][:10]] = counts.get(record["time"][:10], 0) + 1
    values = sorted(counts.values())
    return values[len(values) // 2] if values else 24
