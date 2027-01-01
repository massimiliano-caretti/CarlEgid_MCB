"""
Thermal time and climate indices of agriculture, computed from daily (or hourly) temperatures.

  growing degree days   three methods: "average" (max(0, Tmean - Tbase), McMaster & Wilhelm 1997 method 1),
                        "modified" (Tmax / Tmin clipped to [Tbase, Tupper] before averaging, method 2, the
                        86/50 °F maize convention), "sine" (single sine with horizontal cutoffs, Baskerville &
                        Emin 1969, the UC IPM formulas)
  Winkler index         degree days base 10 °C, 1 April - 31 October (1 October - 30 April south), regions I-V
                        (Amerine & Winkler 1944; limits 2500 / 3000 / 3500 / 4000 °F-days = 1389 / 1667 / 1944 /
                        2222 °C-days)
  Huglin index          sum over 1 April - 30 September of ((Tmean - 10) + (Tmax - 10)) / 2 x day-length
                        coefficient k (1.02 at 40-42° ... 1.06 at 48-50°), classes of Tonietto & Carbonneau (2004)
  chilling              Weinberger hours (hours <= 7.2 °C) and the Utah chill units (Richardson et al. 1974) from
                        hourly temperatures
  frost statistics      per year the last spring and first autumn frost (Tmin <= threshold), their median and
                        the 10 % / 90 % dates, the frost-free season
"""

from __future__ import annotations

import math
import statistics
from datetime import date

from engine.domains.everyday.agriculture import AgricultureError

# Base / upper temperatures with their sources (°C); anything else comes from the user
BASES: dict[str, tuple[float, float | None, str]] = {
    "grapevine": (10.0, None, "Winkler / Amerine & Winkler 1944"),
    "maize": (10.0, 30.0, "86/50 °F method (modified, McMaster & Wilhelm 1997)"),
    "wheat": (0.0, None, "McMaster & Wilhelm 1997 (wheat, base 0 °C)"),
    "codling_moth": (10.0, 31.1, "UC IPM degree-day model (50 / 88 °F, horizontal cutoff)"),
    "olive_fly": (9.0, 30.0, "Bactrocera oleae: lower threshold ~9 °C (8.99 °C, IOBC-WPRS Liguria study), 30 °C "
                             "upper convention of trapping models"),
}
WINKLER = ((1389, "I"), (1667, "II"), (1944, "III"), (2222, "IV"), (float("inf"), "V"))
HUGLIN = ((1500, "HI-3 very cool"), (1800, "HI-2 cool"), (2100, "HI-1 temperate"), (2400, "HI+1 warm temperate"),
          (3000, "HI+2 warm"), (float("inf"), "HI+3 very warm"))


def degree_day(tmax: float, tmin: float, base: float, upper: float | None = None, method: str = "average") -> float:
    """Degree days of one day."""
    if tmax < tmin:
        tmax, tmin = tmin, tmax
    if method == "average":
        if upper is not None:
            tmax, tmin = min(tmax, upper), min(tmin, upper)
        return max((tmax + tmin) / 2 - base, 0.0)
    if method == "modified":
        top = upper if upper is not None else float("inf")
        tmax_c = min(max(tmax, base), top)
        tmin_c = min(max(tmin, base), top)
        return max((tmax_c + tmin_c) / 2 - base, 0.0)
    if method == "sine":
        return _single_sine(tmax, tmin, base, upper)
    raise AgricultureError("method: average, modified or sine")


def _single_sine(tmax: float, tmin: float, base: float, upper: float | None) -> float:
    """Single sine, horizontal cutoffs (Baskerville & Emin 1969; UC IPM)."""
    top = upper if upper is not None else float("inf")
    if tmax <= base:
        return 0.0
    if tmin >= top:
        return top - base
    mean, amp = (tmax + tmin) / 2, (tmax - tmin) / 2
    if amp == 0:
        return max(min(mean, top) - base, 0.0)
    if tmin >= base and tmax <= top:
        return mean - base
    if tmin < base and tmax <= top:
        t1 = math.asin(max(-1.0, min(1.0, (base - mean) / amp)))
        return ((mean - base) * (math.pi / 2 - t1) + amp * math.cos(t1)) / math.pi
    t2 = math.asin(max(-1.0, min(1.0, (top - mean) / amp)))
    if tmin >= base:
        return ((mean - base) * (t2 + math.pi / 2) + (top - base) * (math.pi / 2 - t2) - amp * math.cos(t2)) / math.pi
    t1 = math.asin(max(-1.0, min(1.0, (base - mean) / amp)))
    return ((mean - base) * (t2 - t1) + amp * (math.cos(t1) - math.cos(t2)) + (top - base) * (math.pi / 2 - t2)) \
        / math.pi


def gdd_series(rows: list[dict], base: float, upper: float | None = None, method: str = "average",
               start: str | None = None, end: str | None = None, target: float | None = None) -> dict:
    """Accumulated degree days over the rows {date, tmax, tmin}; the date the target is reached when it is."""
    total, out, reached, skipped = 0.0, [], None, 0
    for row in rows:
        when = str(row.get("date"))[:10]
        if (start and when < start) or (end and when > end):
            continue
        if row.get("tmax") is None or row.get("tmin") is None:
            skipped += 1
            continue
        value = degree_day(float(row["tmax"]), float(row["tmin"]), base, upper, method)
        total += value
        out.append({"date": when, "gdd": round(value, 2), "cumulative": round(total, 1)})
        if target is not None and reached is None and total >= target:
            reached = when
    result = {"total_gdd": round(total, 1), "days": len(out), "base_c": base, "upper_c": upper, "method": method,
              "daily": out}
    if target is not None:
        result["target"] = target
        result["target_reached_on"] = reached
    if skipped:
        result["days_without_temperatures"] = skipped
    return result


def _season(year: int, latitude: float, north: tuple[str, str], south: tuple[str, str]) -> tuple[str, str]:
    if latitude >= 0:
        return f"{year}-{north[0]}", f"{year}-{north[1]}"
    return f"{year - 1}-{south[0]}", f"{year}-{south[1]}"


def winkler(rows: list[dict], latitude: float, year: int) -> dict:
    start, end = _season(year, latitude, ("04-01", "10-31"), ("10-01", "04-30"))
    result = gdd_series(rows, 10.0, None, "average", start, end)
    region = next(name for limit, name in WINKLER if result["total_gdd"] <= limit)
    return {"winkler_index": result["total_gdd"], "region": region, "period": [start, end], "days": result["days"],
            "complete": result["days"] >= (date.fromisoformat(end) - date.fromisoformat(start)).days + 1,
            "method": "Winkler index: degree days base 10 °C (daily mean), regions of Amerine & Winkler (1944)"}


def huglin_k(latitude: float) -> float:
    lat = abs(latitude)
    if lat < 40:
        return 1.0
    return min(1.02 + 0.01 * int((lat - 40) // 2), 1.06)


def huglin(rows: list[dict], latitude: float, year: int) -> dict:
    start, end = _season(year, latitude, ("04-01", "09-30"), ("10-01", "03-31"))
    k = huglin_k(latitude)
    total, days = 0.0, 0
    for row in rows:
        when = str(row.get("date"))[:10]
        if not start <= when <= end or row.get("tmax") is None or row.get("tmin") is None:
            continue
        tmax, tmin = float(row["tmax"]), float(row["tmin"])
        tmean = float(row["tmean"]) if row.get("tmean") is not None else (tmax + tmin) / 2
        total += max(((tmean - 10) + (tmax - 10)) / 2, 0.0) * k
        days += 1
    value = round(total, 1)
    return {"huglin_index": value, "class": next(name for limit, name in HUGLIN if value <= limit), "k": k,
            "period": [start, end], "days": days,
            "method": "Huglin (1978) heliothermal index; classes of Tonietto & Carbonneau (2004)"}


def chilling(hours: list[dict]) -> dict:
    """Weinberger hours (<= 7.2 °C) and Utah chill units from hourly rows {time, temperature}."""
    weinberger, utah, counted = 0, 0.0, 0
    for row in hours:
        t = row.get("temperature")
        if t is None:
            continue
        t = float(t)
        counted += 1
        if t <= 7.2:
            weinberger += 1
        if t < 1.5:
            units = 0.0
        elif t < 2.5:
            units = 0.5
        elif t < 9.2:
            units = 1.0
        elif t < 12.5:
            units = 0.5
        elif t < 16.0:
            units = 0.0
        elif t < 18.1:
            units = -0.5
        else:
            units = -1.0
        utah += units
    return {"weinberger_hours": weinberger, "utah_chill_units": round(utah, 1), "hours": counted,
            "method": "Weinberger (1950) hours <= 7.2 °C; Utah model (Richardson, Seeley & Walker 1974)"}


def _quantile_date(days: list[tuple[int, int]], fraction: float) -> str:
    """The calendar date (MM-DD) at a quantile of (month, day) pairs (leap years do not shift the dates)."""
    ordered = sorted(days)
    index = min(max(int(round(fraction * (len(ordered) - 1))), 0), len(ordered) - 1)
    return f"{ordered[index][0]:02d}-{ordered[index][1]:02d}"


def frost_statistics(rows: list[dict], threshold: float = 0.0, latitude: float = 45.0) -> dict:
    """Last spring and first autumn frost of every complete year in the rows {date, tmin}."""
    by_year: dict[int, list[tuple[date, float]]] = {}
    for row in rows:
        if row.get("tmin") is None:
            continue
        day = date.fromisoformat(str(row["date"])[:10])
        by_year.setdefault(day.year, []).append((day, float(row["tmin"])))
    last_spring, first_autumn, seasons, years = [], [], [], []
    for year, values in sorted(by_year.items()):
        if len(values) < 300:
            continue                                            # incomplete year
        years.append(year)
        if latitude >= 0:
            spring = [d for d, t in values if d.month <= 7 and t <= threshold]
            autumn = [d for d, t in values if d.month >= 8 and t <= threshold]
        else:
            spring = [d for d, t in values if 7 <= d.month and t <= threshold]
            autumn = [d for d, t in values if d.month <= 6 and t <= threshold]
        last = max(spring) if spring else None
        first = min(autumn) if autumn else None
        if last:
            last_spring.append((last.month, last.day))
        if first:
            first_autumn.append((first.month, first.day))
        if last and first and latitude >= 0:
            seasons.append((first - last).days - 1)
    if not years:
        raise AgricultureError("frost statistics need at least one complete year of daily minimum temperatures")
    result = {"years": years, "threshold_c": threshold,
              "years_with_spring_frost": len(last_spring), "years_with_autumn_frost": len(first_autumn)}
    if last_spring:
        result["last_spring_frost"] = {"median": _quantile_date(last_spring, 0.5),
                                       "earliest": _quantile_date(last_spring, 0.0),
                                       "latest": _quantile_date(last_spring, 1.0),
                                       "one_year_in_ten_later_than": _quantile_date(last_spring, 0.9)}
    if first_autumn:
        result["first_autumn_frost"] = {"median": _quantile_date(first_autumn, 0.5),
                                        "earliest": _quantile_date(first_autumn, 0.0),
                                        "one_year_in_ten_earlier_than": _quantile_date(first_autumn, 0.1)}
    if seasons:
        result["frost_free_days_median"] = int(statistics.median(seasons))
    result["method"] = ("empirical dates from the daily minimum temperature (2 m air; ground frost can occur at "
                        "higher air temperatures); quantiles over the years given")
    return result
