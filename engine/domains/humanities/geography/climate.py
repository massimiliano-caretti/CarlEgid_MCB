"""
Climate: the Köppen-Geiger classification of a place from its monthly normals, and monthly normals from daily
series (what Open-Meteo's archive returns).

The classification follows Peel, Finlayson & McMahon (2007, Hydrol. Earth Syst. Sci. 11, 1633-1644), the criteria
also used by Beck et al. (2018) maps: temperate / continental boundary at 0 °C (Köppen's original -3 °C on request),
summer = April-September in the northern hemisphere and October-March in the southern one. When both the "s" and the
"w" criteria hold, "s" is chosen when summer is drier than winter in total and "w" otherwise (Peel's note).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from engine.domains.humanities.geography import GeographyError

NAMES = {
    "Af": "tropical rainforest", "Am": "tropical monsoon", "Aw": "tropical savanna",
    "BWh": "hot desert", "BWk": "cold desert", "BSh": "hot semi-arid (steppe)", "BSk": "cold semi-arid (steppe)",
    "Csa": "Mediterranean, hot summer", "Csb": "Mediterranean, warm summer", "Csc": "Mediterranean, cold summer",
    "Cwa": "humid subtropical, dry winter", "Cwb": "subtropical highland, dry winter",
    "Cwc": "subpolar oceanic, dry winter", "Cfa": "humid subtropical", "Cfb": "oceanic", "Cfc": "subpolar oceanic",
    "Dsa": "continental, dry hot summer", "Dsb": "continental, dry warm summer", "Dsc": "subarctic, dry summer",
    "Dsd": "subarctic, dry summer, very cold winter", "Dwa": "continental, dry winter, hot summer",
    "Dwb": "continental, dry winter, warm summer", "Dwc": "subarctic, dry winter",
    "Dwd": "subarctic, dry winter, very cold winter", "Dfa": "humid continental, hot summer",
    "Dfb": "humid continental, warm summer", "Dfc": "subarctic", "Dfd": "subarctic, very cold winter",
    "ET": "tundra", "EF": "ice cap",
}


def _twelve(values, label: str) -> list[float]:
    try:
        numbers = [float(v) for v in values]
    except (TypeError, ValueError) as exc:
        raise GeographyError(f"{label}: twelve numbers, January to December") from exc
    if len(numbers) != 12:
        raise GeographyError(f"{label}: twelve monthly values are needed, got {len(numbers)}")
    return numbers


def koppen(temperature_c, precipitation_mm, latitude: float | None = None, cold_threshold_c: float = 0.0) -> dict:
    """
    The Köppen-Geiger class of 12 monthly mean temperatures (°C) and 12 monthly precipitation totals (mm), with the
    quantities the criteria used (so the user can check them). The summer half-year is April-September north of the
    equator, October-March south of it; without a latitude it is the warmer half-year of the temperatures themselves
    (Peel et al.), so a southern station (Perth) is never read with northern seasons.
    """
    t = _twelve(temperature_c, "temperature")
    p = _twelve(precipitation_mm, "precipitation")
    if any(v < 0 for v in p):
        raise GeographyError("precipitation cannot be negative")
    if latitude is None:
        north = sum(t[3:9]) >= sum(t[:3] + t[9:])
        hemisphere = ("northern" if north else "southern") + " (from the warmer half-year: no latitude given)"
    else:
        north = latitude >= 0
        hemisphere = "northern" if north else "southern"
    summer_months = range(3, 9) if north else (9, 10, 11, 0, 1, 2)
    winter_months = [m for m in range(12) if m not in summer_months]
    summer = [p[m] for m in summer_months]
    winter = [p[m] for m in winter_months]
    mat, map_, t_hot, t_cold = sum(t) / 12, sum(p), max(t), min(t)
    p_dry = min(p)
    p_sdry, p_swet, p_wdry, p_wwet = min(summer), max(summer), min(winter), max(winter)
    months_over_10 = sum(1 for v in t if v > 10)
    if map_ and sum(winter) >= 0.7 * map_:
        p_threshold = 2 * mat
    elif map_ and sum(summer) >= 0.7 * map_:
        p_threshold = 2 * mat + 28
    else:
        p_threshold = 2 * mat + 14
    if t_hot <= 10:
        code = "ET" if t_hot > 0 else "EF"
    elif map_ < 10 * p_threshold:
        code = ("BW" if map_ < 5 * p_threshold else "BS") + ("h" if mat >= 18 else "k")
    elif t_cold >= 18:
        code = "Af" if p_dry >= 60 else ("Am" if p_dry >= 100 - map_ / 25 else "Aw")
    else:
        group = "C" if t_cold > cold_threshold_c else "D"
        dry_summer = p_sdry < 40 and p_sdry < p_wwet / 3
        dry_winter = p_wdry < p_swet / 10
        if dry_summer and dry_winter:
            second = "s" if sum(summer) < sum(winter) else "w"
        else:
            second = "s" if dry_summer else ("w" if dry_winter else "f")
        if t_hot >= 22:
            third = "a"
        elif months_over_10 >= 4:
            third = "b"
        elif group == "D" and t_cold < -38:
            third = "d"
        else:
            third = "c"
        code = group + second + third
    return {"class": code, "name": NAMES.get(code, ""),
            "criteria": {"mean_annual_temperature_c": round(mat, 2), "annual_precipitation_mm": round(map_, 1),
                         "warmest_month_c": t_hot, "coldest_month_c": t_cold, "driest_month_mm": p_dry,
                         "summer_precipitation_mm": round(sum(summer), 1),
                         "winter_precipitation_mm": round(sum(winter), 1),
                         "aridity_threshold_mm": round(10 * p_threshold, 1), "months_above_10c": months_over_10,
                         "temperate_continental_boundary_c": cold_threshold_c,
                         "summer": "April-September" if north else "October-March", "hemisphere": hemisphere},
            "method": "Köppen-Geiger after Peel, Finlayson & McMahon (2007)"}


def monthly_normals(days: list[str], temperature_c: list, precipitation_mm: list) -> dict:
    """
    Monthly normals from daily series: mean temperature of each calendar month over all years, and the mean of each
    year's monthly precipitation TOTAL (months with missing days are skipped and counted).
    """
    if not (len(days) == len(temperature_c) == len(precipitation_mm)):
        raise GeographyError("the daily series have different lengths")
    temps: dict[int, list[float]] = defaultdict(list)
    totals: dict[tuple[int, int], float] = defaultdict(float)
    complete: dict[tuple[int, int], int] = defaultdict(int)
    for day, temp, rain in zip(days, temperature_c, precipitation_mm):
        when = date.fromisoformat(str(day)[:10])
        if temp is not None:
            temps[when.month].append(float(temp))
        if rain is not None:
            totals[(when.year, when.month)] += float(rain)
            complete[(when.year, when.month)] += 1
    rain_by_month: dict[int, list[float]] = defaultdict(list)
    skipped = 0
    for (year, month), total in totals.items():
        length = (date(year + month // 12, month % 12 + 1, 1) - date(year, month, 1)).days
        if complete[(year, month)] < length:
            skipped += 1
            continue
        rain_by_month[month].append(total)
    if any(not temps[m] or not rain_by_month[m] for m in range(1, 13)):
        raise GeographyError("the series does not cover every calendar month with complete data")
    years = sorted({int(str(d)[:4]) for d in days})
    return {"temperature_c": [round(sum(temps[m]) / len(temps[m]), 2) for m in range(1, 13)],
            "precipitation_mm": [round(sum(rain_by_month[m]) / len(rain_by_month[m]), 1) for m in range(1, 13)],
            "years": f"{years[0]}-{years[-1]}", "incomplete_months_skipped": skipped}
