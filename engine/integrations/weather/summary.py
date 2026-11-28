"""
The weather by part of the day, computed by CarlEgid in the person's language (live 2026-10-24, chat 00000000, 16:45:
with the right Open-Meteo table in front of it, qwen3.5:4b said "leggera grandine pesante" for "light drizzle", "chiaro
cielo" an hour early, and "vento debole" for a Sunday of 44 km/h wind and 82 km/h gusts: a small model translating
English sky words and reading 56 hourly rows makes mistakes a few lines of arithmetic do not).

  summary(forecast, language) -> lines like
    "today, evening (18:00-24:00): 12-14.7 °C; slight rain, light drizzle, dense drizzle; rain 6.7 mm (chance
     up to 100%); wind S-W up to 37 km/h (fresh breeze), gusts up to 68 km/h (gale)"
  one line per part of the day still ahead in the next two days: morning 06-12, afternoon 12-18, evening 18-24,
  night 00-06 (the current part starts at the current hour). Sky words and wind names (Beaufort) are the
  catalog's (interface/i18n), so the person's language comes with them; numbers are the forecast's own.
"""

from __future__ import annotations

from typing import Any

from engine.core.i18n import localized, mark, msg

PARTS = ((0, 6, mark("night")), (6, 12, mark("morning")), (12, 18, mark("afternoon")), (18, 24, mark("evening")))
DAY_WORDS = {0: mark("today"), 1: mark("tomorrow"), 2: mark("the day after tomorrow")}
LINE = mark("{period} ({start}-{end}): {temps} {tunit}; {sky}; rain {rain} mm (chance up to {chance}%); wind {dirs} "
            "up to {wind} {wunit} ({wind_name}), gusts up to {gust} {wunit} ({gust_name})")
PERIOD = mark("{day}, {part}")
MAX_SKY = 3
# Beaufort upper limits in km/h (WMO); the names of meteo.py
BEAUFORT_KMH = (1, 5, 11, 19, 28, 38, 49, 61, 74, 88, 102, 117)
BEAUFORT = (mark("calm"), mark("light air"), mark("light breeze"), mark("gentle breeze"), mark("moderate breeze"),
            mark("fresh breeze"), mark("strong breeze"), mark("near gale"), mark("gale"), mark("strong gale"),
            mark("storm"), mark("violent storm"), mark("hurricane force"))


# Open-Meteo's unit names -> the factor to km/h / mm: Beaufort is in km/h and the line says "mm" (review 2026-10-29)
TO_KMH = {"km/h": 1.0, "mp/h": 1.609344, "mph": 1.609344, "kn": 1.852, "m/s": 3.6}
TO_MM = {"mm": 1.0, "inch": 25.4, "in": 25.4}


def beaufort(kmh: float) -> str:
    return next((BEAUFORT[i] for i, upper in enumerate(BEAUFORT_KMH) if kmh < upper), BEAUFORT[-1])


def _number(value: float) -> str:
    return f"{value:.1f}".rstrip("0").rstrip(".")


def _word(text: str, language: str) -> str:
    return localized(msg(text), language)


def _sky(codes: list, language: str) -> str:
    from engine.domains.humanities.geography.meteo import describe_code

    names: list[str] = []                          # the conditions in the order they first appear
    for code in codes:
        name = describe_code(code) if code is not None else ""
        if name and name not in names:
            names.append(name)
    return ", ".join(_word(name, language) for name in names[:MAX_SKY]) or "-"


def _directions(values: list) -> str:
    from engine.integrations.weather import compass

    found: list[str] = []
    for value in values:
        point = compass(value) if value is not None else "-"
        if point != "-" and (not found or found[-1] != point):
            found.append(point)
    return f"{found[0]}-{found[-1]}" if len(found) > 1 and found[0] != found[-1] else (found[0] if found else "-")


def summary(forecast: Any, language: str = "", now: str = "") -> list[str]:
    """The lines of the module docstring ([] when the forecast has no hourly values from now on)."""
    times = forecast.times
    now = now or str((forecast.current or {}).get("time") or (times[0] if times else ""))
    if not times or len(now) < 13:
        return []
    today = now[:10]
    hourly = forecast.hourly
    units = forecast.hourly_units
    groups: dict[tuple[int, int], list[int]] = {}
    days = sorted({t[:10] for t in times})
    for index, time in enumerate(times):
        if time[:13] < now[:13] or time[:10] not in days:
            continue
        offset = days.index(time[:10]) - days.index(today) if today in days else 0
        hour = int(time[11:13])
        part = next(i for i, (start, end, _) in enumerate(PARTS) if start <= hour < end)
        if 0 <= offset <= 2:
            groups.setdefault((offset, part), []).append(index)
    lines = []
    for (offset, part), indices in sorted(groups.items())[:7]:
        def values(key: str) -> list[float]:
            return [float(v) for v in (hourly.get(key, [None] * len(times))[i] for i in indices) if v is not None]
        temps, rain, chance = values("temperature"), values("precipitation"), values("precipitation_probability")
        wind, gusts = values("wind"), values("gusts")
        if not temps:
            continue
        to_kmh = TO_KMH.get(str(units.get("wind") or "km/h").strip().lower(), 1.0)
        rain = [value * TO_MM.get(str(units.get("precipitation") or "mm").strip().lower(), 1.0) for value in rain]
        start, end, part_name = PARTS[part]
        first_hour = int(times[indices[0]][11:13])
        lines.append(localized(msg(
            LINE, period=localized(msg(PERIOD, day=_word(DAY_WORDS[offset], language), part=_word(part_name, language)),
                                   language),
            start=f"{max(start, first_hour):02d}:00", end=f"{end:02d}:00", tunit=units.get("temperature") or "°C",
            temps=_number(min(temps)) if min(temps) == max(temps) else f"{_number(min(temps))}-{_number(max(temps))}",
            sky=_sky([hourly.get("weather", [None] * len(times))[i] for i in indices], language),
            rain=_number(sum(rain)), chance=_number(max(chance)) if chance else "-",
            dirs=_directions([hourly.get("wind_direction", [None] * len(times))[i] for i in indices]),
            wind=_number(max(wind)) if wind else "-", wunit=units.get("wind") or "km/h",
            wind_name=_word(beaufort(max(wind) * to_kmh), language) if wind else "-",
            gust=_number(max(gusts)) if gusts else "-",
            gust_name=_word(beaufort(max(gusts) * to_kmh), language) if gusts else "-"), language))
    return lines


__all__ = ["BEAUFORT", "beaufort", "summary"]
