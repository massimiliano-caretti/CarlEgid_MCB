"""
FAO-56 reference evapotranspiration (Allen, Pereira, Raes & Smith 1998, FAO Irrigation and Drainage Paper 56,
"Crop evapotranspiration", chapters 3 and 4). Every function names its equation; the tests reproduce the worked
examples of the paper (examples 2-20: Bangkok monthly, Uccle daily, N'Diaye hourly, Lyon with missing data).

Units as in FAO-56: temperatures °C, vapour pressures kPa, radiation MJ m-2 day-1 (hourly: MJ m-2 h-1), wind m/s at
2 m, altitude m, latitude decimal degrees (north +), ET0 mm/day (hourly: mm/h).

Missing data (FAO-56 ch. 3, "Missing data"): actual vapour pressure from Tdew, else RHmax / RHmin, else RHmax, else
RHmean, else Tdew ~ Tmin (eq. 48 note); solar radiation from measured Rs, else sunshine hours (Angstrom, eq. 35),
else the Hargreaves radiation formula (eq. 50, kRs 0.16 interior / 0.19 coastal); wind 2 m/s when unknown. Every
assumption is returned in "assumptions" so the answer can say it.
"""

from __future__ import annotations

import math
from datetime import date

from engine.domains.everyday.agriculture import AgricultureError

GSC = 0.0820                    # solar constant, MJ m-2 min-1
SIGMA_DAY = 4.903e-9            # Stefan-Boltzmann, MJ K-4 m-2 day-1
SIGMA_HOUR = 2.043e-10          # MJ K-4 m-2 h-1
ALBEDO = 0.23                   # hypothetical grass reference crop
AS, BS = 0.25, 0.50             # Angstrom values when no calibration exists (eq. 35)
SOURCE = "FAO-56 (Allen et al. 1998), Penman-Monteith eq. 6"


# --------------------------------------------------------------------------- #
# Auxiliary equations (FAO-56 chapter 3)
# --------------------------------------------------------------------------- #

def pressure(altitude_m: float) -> float:
    """Atmospheric pressure, kPa (eq. 7)."""
    return 101.3 * ((293 - 0.0065 * altitude_m) / 293) ** 5.26


def psychrometric_constant(pressure_kpa: float) -> float:
    """gamma, kPa/°C (eq. 8)."""
    return 0.665e-3 * pressure_kpa


def svp(temperature_c: float) -> float:
    """Saturation vapour pressure e°(T), kPa (eq. 11)."""
    return 0.6108 * math.exp(17.27 * temperature_c / (temperature_c + 237.3))


def svp_slope(temperature_c: float) -> float:
    """Slope of the saturation vapour pressure curve Delta, kPa/°C (eq. 13)."""
    return 4098 * svp(temperature_c) / (temperature_c + 237.3) ** 2


def actual_vapour_pressure(tmin: float, tmax: float, tdew: float | None = None, rh_max: float | None = None,
                           rh_min: float | None = None, rh_mean: float | None = None) -> tuple[float, str]:
    """ea, kPa, from the best data available (eq. 14, 17, 18, 19; Tdew ~ Tmin as the last resort)."""
    if tdew is not None:
        return svp(tdew), "ea from the dew point (eq. 14)"
    if rh_max is not None and rh_min is not None:
        return (svp(tmin) * rh_max / 100 + svp(tmax) * rh_min / 100) / 2, "ea from RHmax and RHmin (eq. 17)"
    if rh_max is not None:
        return svp(tmin) * rh_max / 100, "ea from RHmax only (eq. 18)"
    if rh_mean is not None:
        return rh_mean / 100 * (svp(tmax) + svp(tmin)) / 2, "ea from RHmean (eq. 19, less reliable)"
    return svp(tmin), "no humidity data: dew point assumed equal to Tmin (FAO-56 missing-data rule)"


def day_of_year(day: date | str | int) -> int:
    if isinstance(day, int):
        if not 1 <= day <= 366:
            raise AgricultureError("day of the year: 1-366")
        return day
    if isinstance(day, str):
        day = date.fromisoformat(day[:10])
    return day.timetuple().tm_yday


def _solar_geometry(latitude_deg: float, doy: int) -> tuple[float, float, float, float]:
    """phi (rad), inverse relative distance dr (eq. 23), declination delta (eq. 24), sunset hour angle ws (eq. 25)."""
    if not -90 < latitude_deg < 90:
        raise AgricultureError("latitude must be between -90 and 90 degrees")
    phi = math.radians(latitude_deg)
    dr = 1 + 0.033 * math.cos(2 * math.pi * doy / 365)
    delta = 0.409 * math.sin(2 * math.pi * doy / 365 - 1.39)
    x = max(-1.0, min(1.0, -math.tan(phi) * math.tan(delta)))
    return phi, dr, delta, math.acos(x)


def extraterrestrial_radiation(latitude_deg: float, doy: int) -> float:
    """Ra, MJ m-2 day-1 (eq. 21)."""
    phi, dr, delta, ws = _solar_geometry(latitude_deg, doy)
    return 24 * 60 / math.pi * GSC * dr * (ws * math.sin(phi) * math.sin(delta)
                                           + math.cos(phi) * math.cos(delta) * math.sin(ws))


def daylight_hours(latitude_deg: float, doy: int) -> float:
    """N, hours (eq. 34)."""
    return 24 / math.pi * _solar_geometry(latitude_deg, doy)[3]


def clear_sky_radiation(ra: float, altitude_m: float) -> float:
    """Rso (eq. 37)."""
    return (0.75 + 2e-5 * altitude_m) * ra


def net_longwave(tmax: float, tmin: float, ea: float, rs: float, rso: float) -> float:
    """Rnl, MJ m-2 day-1 (eq. 39); Rs/Rso limited to 1.0."""
    ratio = min(rs / rso, 1.0) if rso > 0 else 0.8
    return (SIGMA_DAY * ((tmax + 273.16) ** 4 + (tmin + 273.16) ** 4) / 2 * (0.34 - 0.14 * math.sqrt(ea))
            * (1.35 * ratio - 0.35))


def wind_at_2m(speed_ms: float, height_m: float) -> float:
    """u2 from the wind measured at height z (eq. 47)."""
    if height_m <= 0.1:
        raise AgricultureError("wind height must be above 0.1 m")
    return speed_ms * 4.87 / math.log(67.8 * height_m - 5.42)


def solar_radiation(ra: float, n_hours: float | None = None, daylength: float | None = None,
                    tmax: float | None = None, tmin: float | None = None, krs: float = 0.16) -> tuple[float, str]:
    """Rs from sunshine hours (Angstrom, eq. 35) or from the temperature range (Hargreaves radiation, eq. 50)."""
    if n_hours is not None and daylength:
        return (AS + BS * n_hours / daylength) * ra, "Rs from sunshine hours (Angstrom, eq. 35, as 0.25 bs 0.50)"
    if tmax is not None and tmin is not None:
        return (krs * math.sqrt(max(tmax - tmin, 0.0)) * ra,
                f"Rs from the temperature range (Hargreaves radiation, eq. 50, kRs {krs})")
    raise AgricultureError("solar radiation: give rs, sunshine hours or Tmax / Tmin")


def penman_monteith(delta: float, rn_minus_g: float, gamma: float, t_mean: float, u2: float, vpd: float,
                    numerator_wind: float = 900, cd: float = 0.34) -> dict:
    """ET0 (eq. 6, or eq. 53 hourly with numerator 37) and its two terms."""
    denominator = delta + gamma * (1 + cd * u2)
    radiation = 0.408 * delta * rn_minus_g / denominator
    aero = gamma * numerator_wind / (t_mean + 273) * u2 * vpd / denominator
    return {"et0": radiation + aero, "radiation_term": radiation, "aerodynamic_term": aero}


# --------------------------------------------------------------------------- #
# ET0 for one day / one month / one hour
# --------------------------------------------------------------------------- #

def et0_daily(tmax: float, tmin: float, latitude: float, altitude: float, day: date | str | int,
              rs: float | None = None, sunshine_hours: float | None = None, tdew: float | None = None,
              rh_max: float | None = None, rh_min: float | None = None, rh_mean: float | None = None,
              wind: float | None = None, wind_height: float = 2.0, g: float = 0.0, coastal: bool = False,
              tmean: float | None = None, ea: float | None = None) -> dict:
    """
    Daily (or, with g from eq. 43 and the monthly means, monthly) FAO-56 Penman-Monteith ET0 with every intermediate
    value. tmean defaults to (Tmax + Tmin) / 2 (eq. 9), as FAO-56 prescribes for the daily equation.
    """
    if tmax < tmin:
        raise AgricultureError(f"Tmax ({tmax}) is below Tmin ({tmin})")
    assumptions: list[str] = []
    doy = day_of_year(day)
    t_mean = (tmax + tmin) / 2 if tmean is None else tmean
    p = pressure(altitude)
    gamma = psychrometric_constant(p)
    delta = svp_slope(t_mean)
    es = (svp(tmax) + svp(tmin)) / 2
    if ea is not None:
        ea_note = "ea given (measured, or the mean of the hourly values)"
    else:
        ea, ea_note = actual_vapour_pressure(tmin, tmax, tdew, rh_max, rh_min, rh_mean)
    assumptions.append(ea_note)
    ra = extraterrestrial_radiation(latitude, doy)
    daylength = daylight_hours(latitude, doy)
    if rs is None:
        rs, rs_note = solar_radiation(ra, sunshine_hours, daylength, tmax, tmin, 0.19 if coastal else 0.16)
        assumptions.append(rs_note)
    else:
        assumptions.append("Rs measured")
    rso = clear_sky_radiation(ra, altitude)
    rns = (1 - ALBEDO) * rs
    rnl = net_longwave(tmax, tmin, ea, rs, rso)
    rn = rns - rnl
    if wind is None:
        u2 = 2.0
        assumptions.append("no wind data: u2 = 2 m/s (FAO-56 global average)")
    else:
        u2 = wind_at_2m(wind, wind_height) if abs(wind_height - 2.0) > 1e-9 else float(wind)
        if abs(wind_height - 2.0) > 1e-9:
            assumptions.append(f"wind converted from {wind_height:g} m to 2 m (eq. 47)")
    terms = penman_monteith(delta, rn - g, gamma, t_mean, u2, es - ea)
    return {"et0_mm_day": round(max(terms["et0"], 0.0), 3),
            "radiation_term": round(terms["radiation_term"], 3), "aerodynamic_term": round(terms["aerodynamic_term"], 3),
            "intermediate": {"day_of_year": doy, "t_mean_c": round(t_mean, 3), "pressure_kpa": round(p, 3),
                             "gamma_kpa_c": round(gamma, 5), "delta_kpa_c": round(delta, 5), "es_kpa": round(es, 4),
                             "ea_kpa": round(ea, 4), "vpd_kpa": round(es - ea, 4), "ra_mj": round(ra, 3),
                             "daylight_hours": round(daylength, 3), "rs_mj": round(rs, 3), "rso_mj": round(rso, 3),
                             "rns_mj": round(rns, 3), "rnl_mj": round(rnl, 3), "rn_mj": round(rn, 3),
                             "g_mj": round(g, 3), "u2_ms": round(u2, 3)},
            "assumptions": assumptions, "method": SOURCE}


def soil_heat_flux_monthly(t_month: float, t_previous: float | None = None, t_next: float | None = None) -> float:
    """G for a month, MJ m-2 day-1: eq. 43 (previous month only) or eq. 42 (previous and next)."""
    if t_previous is None:
        raise AgricultureError("monthly G needs the mean temperature of the previous month")
    if t_next is not None:
        return 0.07 * (t_next - t_previous)
    return 0.14 * (t_month - t_previous)


def et0_hourly(temperature: float, rh: float, wind: float, latitude: float, longitude_west: float,
               tz_center_west: float, altitude: float, day: date | str | int, hour_mid: float,
               rs: float | None = None, rs_rso_night: float = 0.8, wind_height: float = 2.0) -> dict:
    """
    Hourly ET0 (eq. 53) for the hour centred on hour_mid (local standard clock time, e.g. 14.5 = 14:00-15:00).
    longitude_west / tz_center_west are in degrees WEST of Greenwich (FAO-56 convention: Lz, Lm). At night (Ra = 0)
    Rs/Rso takes rs_rso_night (FAO-56 suggests the value of 2-3 hours before sunset, about 0.3-0.8).
    """
    doy = day_of_year(day)
    phi, dr, decl, ws = _solar_geometry(latitude, doy)
    b = 2 * math.pi * (doy - 81) / 364                                       # eq. 33
    sc = 0.1645 * math.sin(2 * b) - 0.1255 * math.cos(b) - 0.025 * math.sin(b)  # eq. 32
    omega = math.pi / 12 * ((hour_mid + 0.06667 * (tz_center_west - longitude_west) + sc) - 12)   # eq. 31
    w1, w2 = omega - math.pi / 24, omega + math.pi / 24                      # eq. 29, 30 (t1 = 1 h)
    w1, w2 = max(w1, -ws), min(w2, ws)
    if w1 > w2:
        w1 = w2
    ra = max(12 * 60 / math.pi * GSC * dr * ((w2 - w1) * math.sin(phi) * math.sin(decl)
                                              + math.cos(phi) * math.cos(decl) * (math.sin(w2) - math.sin(w1))), 0.0)
    p = pressure(altitude)
    gamma = psychrometric_constant(p)
    delta = svp_slope(temperature)
    e0 = svp(temperature)
    ea = e0 * rh / 100
    rso = clear_sky_radiation(ra, altitude)
    daytime = ra > 0
    rs_value = float(rs or 0.0) if daytime else 0.0
    ratio = min(rs_value / rso, 1.0) if daytime and rso > 0 else rs_rso_night
    rns = (1 - ALBEDO) * rs_value
    rnl = SIGMA_HOUR * (temperature + 273.16) ** 4 * (0.34 - 0.14 * math.sqrt(ea)) * (1.35 * ratio - 0.35)
    rn = rns - rnl
    g = 0.1 * rn if daytime else 0.5 * rn                                     # eq. 45, 46
    u2 = wind_at_2m(wind, wind_height) if abs(wind_height - 2.0) > 1e-9 else float(wind)
    terms = penman_monteith(delta, rn - g, gamma, temperature, u2, e0 - ea, numerator_wind=37)
    return {"et0_mm_hour": round(max(terms["et0"], 0.0), 4),
            "intermediate": {"omega_rad": round(omega, 4), "sc_h": round(sc, 4), "ra_mj": round(ra, 4),
                             "rso_mj": round(rso, 4), "rn_mj": round(rn, 4), "g_mj": round(g, 4),
                             "delta_kpa_c": round(delta, 4), "es_kpa": round(e0, 4), "ea_kpa": round(ea, 4)},
            "method": "FAO-56 hourly Penman-Monteith (eq. 53), G = 0.1 Rn by day, 0.5 Rn by night (eq. 45-46)"}


def hargreaves(tmax: float, tmin: float, latitude: float, day: date | str | int, tmean: float | None = None) -> dict:
    """ET0 from temperatures only (Hargreaves & Samani 1985, FAO-56 eq. 52): a fallback, less accurate."""
    ra = extraterrestrial_radiation(latitude, day_of_year(day))
    t_mean = (tmax + tmin) / 2 if tmean is None else tmean
    value = 0.0023 * (t_mean + 17.8) * math.sqrt(max(tmax - tmin, 0.0)) * 0.408 * ra
    return {"et0_mm_day": round(max(value, 0.0), 3), "ra_mj": round(ra, 3),
            "method": "Hargreaves (FAO-56 eq. 52): temperature only; prefer Penman-Monteith whenever humidity, "
                      "wind and radiation exist"}


def et0_series(rows: list[dict], latitude: float, altitude: float, wind_height: float = 2.0) -> list[dict]:
    """
    ET0 for a list of daily rows {date, tmax, tmin, [rs, sunshine_hours, tdew, rh_max, rh_min, rh_mean, wind]}:
    each row gets et0_mm_day and its assumptions (rows without temperatures are skipped and said so).
    """
    out = []
    for row in rows:
        if row.get("tmax") is None or row.get("tmin") is None:
            out.append({"date": row.get("date"), "et0_mm_day": None, "note": "no temperatures"})
            continue
        result = et0_daily(float(row["tmax"]), float(row["tmin"]), latitude, altitude, row["date"],
                           rs=row.get("rs"), sunshine_hours=row.get("sunshine_hours"), tdew=row.get("tdew"),
                           rh_max=row.get("rh_max"), rh_min=row.get("rh_min"), rh_mean=row.get("rh_mean"),
                           wind=row.get("wind"), wind_height=wind_height, ea=row.get("ea"))
        out.append({"date": row.get("date"), "et0_mm_day": result["et0_mm_day"],
                    "assumptions": result["assumptions"]})
    return out
