"""
Home energy: photovoltaics (yield from the plane-of-array irradiation, or an hourly simulation from a weather file:
solar position, isotropic-sky transposition, cell temperature, inverter clipping), self-consumption with a home
battery hour by hour, payback of an investment (cash flows, NPV, IRR, discounted payback), EV charging (power
available at the meter, time, cost), heat pump vs gas boiler, solar thermal collectors (EN ISO 9806 efficiency
curve), the Italian time-of-use bands F1 / F2 / F3 (ARERA, national holidays included), analysis of a meter load
curve and comparison of supply offers, CO2 of a consumption.

Every value comes from the inputs and from stated assumptions (each default is listed in the result's notes); the
online PVGIS data (pvgis.py) and pvlib (run_python) are the references for PV when available. Checks: the weather
file's GHI vs DNI·cos z + DHI with the computed sun position (it validates both); the battery energy balance; the
NPV at the IRR; the band totals adding up to the total.
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from typing import Any, Sequence

import numpy as np

from engine.domains.engineering.electrical import ElectricalError
from engine.domains.engineering.electrical.units import q

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _agree(a: float, b: float, rel: float = 1e-6, absolute: float = 1e-9) -> bool:
    return abs(a - b) <= max(absolute, rel * max(abs(a), abs(b)))


def _fraction(value: Any, name: str) -> float:
    number = q(value, "dimensionless", name)
    if number > 1.5 and not isinstance(value, str):
        raise ElectricalError(f"{name}: a fraction (0.2) or a percentage written '20 %'")
    return number


def _kwh(value: Any, name: str) -> float:
    """kWh: a bare number is read in kWh here (the unit of bills and meters)."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return q(value, "energy", name) / 3.6e6


def _kw(value: Any, name: str) -> float:
    """kW: a bare number is read in kW here."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return q(value, "power", name) / 1e3


# --------------------------------------------------------------------------- #
# Italian time-of-use bands (ARERA delibera 181/06)
# --------------------------------------------------------------------------- #

def easter(year: int) -> date:
    """Gregorian Easter Sunday (anonymous Gregorian algorithm)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l_ = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_) // 451
    month = (h + l_ - 7 * m + 114) // 31
    day = (h + l_ - 7 * m + 114) % 31 + 1
    return date(year, month, day)


def italian_holidays(year: int) -> dict[date, str]:
    fixed = {(1, 1): "New Year's Day", (1, 6): "Epiphany", (4, 25): "Liberation Day", (5, 1): "Labour Day",
             (6, 2): "Republic Day", (8, 15): "Assumption", (11, 1): "All Saints' Day",
             (12, 8): "Immaculate Conception", (12, 25): "Christmas", (12, 26): "St Stephen's Day"}
    days = {date(year, m, d): name for (m, d), name in fixed.items()}
    days[easter(year) + timedelta(days=1)] = "Easter Monday"
    return days


def band_of(moment: datetime) -> str:
    """F1 / F2 / F3 of a local time (the start of an interval)."""
    day = moment.date()
    hour = moment.hour
    if day.weekday() == 6 or day in italian_holidays(day.year):
        return "F3"
    if hour < 7 or hour >= 23:
        return "F3"
    if day.weekday() == 5:
        return "F2"
    return "F1" if 8 <= hour < 19 else "F2"


def tariff_band(when: Any = None) -> dict:
    """The band of a date-time (ISO text, local time; default now) and the rule."""
    if when in (None, "", "now"):
        moment = datetime.now()
    else:
        try:
            moment = datetime.fromisoformat(str(when).strip().replace("Z", "+00:00"))
        except ValueError:
            raise ElectricalError("when: an ISO date-time such as 2026-10-10T18:30 (local time)") from None
        if moment.tzinfo is not None:
            moment = moment.astimezone().replace(tzinfo=None)
    holiday = italian_holidays(moment.year).get(moment.date())
    return {"when": moment.isoformat(timespec="minutes"), "weekday": moment.strftime("%A"), "holiday": holiday,
            "band": band_of(moment),
            "rule": "F1 Mon-Fri 8-19; F2 Mon-Fri 7-8 and 19-23, Sat 7-23; F3 Mon-Sat 23-7, Sundays and national "
                    "holidays all day (ARERA, Italy)"}


# --------------------------------------------------------------------------- #
# Consumption analysis, offers
# --------------------------------------------------------------------------- #

def consumption(series: Sequence[tuple[datetime, float]], interval_minutes: float | None = None) -> dict:
    """
    Load curve analysis of (local start time, kWh in the interval) rows: totals by month and by band, average daily
    profile (kW per hour of the day), base load (10th percentile of the hourly power), peak, F1 share.
    """
    if not series:
        raise ElectricalError("no data")
    rows = sorted(series, key=lambda r: r[0])
    if interval_minutes is None:
        steps = [(b[0] - a[0]).total_seconds() / 60 for a, b in zip(rows, rows[1:]) if b[0] > a[0]]
        interval_minutes = float(np.median(steps)) if steps else 60.0
    total = sum(r[1] for r in rows)
    bands = {"F1": 0.0, "F2": 0.0, "F3": 0.0}
    months: dict[str, float] = {}
    hourly: dict[datetime, float] = {}
    for moment, value in rows:
        bands[band_of(moment)] += value
        key = f"{moment.year}-{moment.month:02d}"
        months[key] = months.get(key, 0.0) + value
        hour = moment.replace(minute=0, second=0, microsecond=0)
        hourly[hour] = hourly.get(hour, 0.0) + value
    hours = np.array(list(hourly.values()))
    profile = np.zeros(24)
    counts = np.zeros(24)
    for moment, value in hourly.items():
        profile[moment.hour] += value
        counts[moment.hour] += 1
    profile = np.divide(profile, counts, out=np.zeros(24), where=counts > 0)
    span_days = (rows[-1][0] - rows[0][0]).total_seconds() / 86400 + interval_minutes / 1440
    peak_moment = max(hourly, key=hourly.get)
    out = {"first": rows[0][0].isoformat(timespec="minutes"), "last": rows[-1][0].isoformat(timespec="minutes"),
           "interval_minutes": interval_minutes, "days": span_days, "total_kWh": total,
           "average_kWh_per_day": total / span_days if span_days > 0 else None,
           "by_band_kWh": bands, "by_band_pct": {k: v / total * 100 if total else 0.0 for k, v in bands.items()},
           "by_month_kWh": months, "base_load_kW": float(np.percentile(hours, 10)),
           "peak_hour": {"start": peak_moment.isoformat(timespec="minutes"), "kWh": hourly[peak_moment]},
           "average_profile_kW": {f"{h:02d}": float(profile[h]) for h in range(24)},
           "check": {"method": "F1 + F2 + F3 = total", "agrees": _agree(sum(bands.values()), total)}}
    if interval_minutes > 60:
        out["notes"] = ["intervals longer than one hour: bands assigned by the interval's start time only"]
    return out


def compare_offers(offers: Sequence[dict], kwh: Any = None, F1: Any = None, F2: Any = None, F3: Any = None,
                   months: int = 12, contract_kW: float | None = None) -> dict:
    """
    Energy cost of supply offers for the same consumption: offers [{name, price (per kWh, single rate) | F1 / F2 /
    F3 (or F23) prices, fixed_per_month, per_kW_month}]; consumption total kWh or by band.
    """
    if not offers:
        raise ElectricalError("give the offers")
    by_band = {k: _kwh(v, k) for k, v in (("F1", F1), ("F2", F2), ("F3", F3)) if v is not None}
    total = _kwh(kwh, "kwh") if kwh is not None else sum(by_band.values())
    if total <= 0:
        raise ElectricalError("give the consumption (kwh or F1 / F2 / F3)")
    rows = []
    for i, offer in enumerate(offers):
        name = str(offer.get("name") or f"offer {i + 1}")
        if "price" in offer:
            energy = total * float(offer["price"])
            kind = "single rate"
        elif by_band and ("F1" in offer or "F23" in offer):
            f23 = offer.get("F23")
            prices = {"F1": float(offer.get("F1", 0)), "F2": float(offer.get("F2", f23 or 0)),
                      "F3": float(offer.get("F3", f23 or 0))}
            energy = sum(by_band.get(k, 0.0) * prices[k] for k in prices)
            kind = "time-of-use"
        else:
            raise ElectricalError(f"{name}: give price, or F1 / F2 / F3 prices with the consumption by band")
        fixed = float(offer.get("fixed_per_month", 0)) * int(months)
        power = float(offer.get("per_kW_month", 0)) * float(contract_kW or 0) * int(months)
        rows.append({"name": name, "kind": kind, "energy_cost": energy, "fixed_cost": fixed, "power_cost": power,
                     "total": energy + fixed + power, "average_per_kWh": (energy + fixed + power) / total})
    rows.sort(key=lambda r: r["total"])
    return {"consumption_kWh": total, "by_band_kWh": by_band or None, "months": int(months), "ranking": rows,
            "difference_best_worst": rows[-1]["total"] - rows[0]["total"],
            "notes": ["supplier components only, in the currency of the prices: network, system charges and taxes "
                      "are the same for every supplier of the same meter unless an offer includes them"]}


# --------------------------------------------------------------------------- #
# Photovoltaics
# --------------------------------------------------------------------------- #

def pv_estimate(peak_power: Any, specific_yield: float | None = None, monthly_irradiation: Sequence[float] | None = None,
                performance_ratio: Any = 0.8) -> dict:
    """
    PV energy from the plane-of-array irradiation (12 monthly kWh/m²) × kWp × PR, or from a specific yield
    (kWh/kWp per year). PR 0.8 is an assumption (say it); PVGIS or a weather-file simulation are better.
    """
    kwp = _kw(peak_power, "peak_power")
    pr = _fraction(performance_ratio, "performance_ratio")
    out: dict[str, Any] = {"peak_power_kWp": kwp, "performance_ratio": pr}
    if monthly_irradiation is not None:
        if len(monthly_irradiation) != 12:
            raise ElectricalError("monthly_irradiation: 12 values in kWh/m² on the panels' plane")
        monthly = [float(h) * kwp * pr for h in monthly_irradiation]
        out["monthly_kWh"] = dict(zip(MONTHS, monthly))
        out["annual_kWh"] = sum(monthly)
        out["specific_yield_kWh_per_kWp"] = sum(monthly) / kwp
    elif specific_yield is not None:
        out["annual_kWh"] = float(specific_yield) * kwp
    else:
        raise ElectricalError("give monthly_irradiation (12 values) or specific_yield")
    out["notes"] = [f"performance ratio {pr:g} (losses of temperature, inverter, cables, soiling) — an assumption "
                    "unless measured"]
    return out


def solar_position(times_utc: np.ndarray, latitude: float, longitude: float) -> tuple[np.ndarray, np.ndarray]:
    """
    Zenith and azimuth (degrees, azimuth from north clockwise, no refraction) by the Astronomical Almanac's
    low-precision solar coordinates (Michalsky 1988, about 0.01° from 1950 to 2050).
    """
    seconds = times_utc.astype("datetime64[s]").astype(np.int64)
    n = seconds / 86400.0 + 2440587.5 - 2451545.0                 # days from J2000.0
    mean_longitude = np.radians((280.460 + 0.9856474 * n) % 360)
    anomaly = np.radians((357.528 + 0.9856003 * n) % 360)
    ecliptic = mean_longitude + np.radians(1.915 * np.sin(anomaly) + 0.020 * np.sin(2 * anomaly))
    obliquity = np.radians(23.439 - 0.0000004 * n)
    right_ascension = np.arctan2(np.cos(obliquity) * np.sin(ecliptic), np.cos(ecliptic))
    decl = np.arcsin(np.sin(obliquity) * np.sin(ecliptic))
    hour = (seconds % 86400) / 3600.0
    gmst = (6.697375 + 0.0657098242 * n + hour) % 24              # Greenwich mean sidereal time, hours
    ha = np.radians((gmst * 15 + longitude) % 360) - right_ascension
    lat = math.radians(latitude)
    cos_zen = np.clip(np.sin(lat) * np.sin(decl) + np.cos(lat) * np.cos(decl) * np.cos(ha), -1, 1)
    zenith = np.arccos(cos_zen)
    azimuth = np.degrees(np.arctan2(np.sin(ha), np.cos(ha) * np.sin(lat) - np.tan(decl) * np.cos(lat))) + 180
    return np.degrees(zenith), azimuth % 360


def pv_simulation(weather: dict, peak_power: Any, tilt: float = 30.0, azimuth: float = 0.0, losses: Any = 0.14,
                  albedo: float = 0.2, temperature_coefficient: float = -0.004, noct: float = 45.0,
                  inverter_power: Any = None, keep_hourly: bool = False) -> dict:
    """
    Hour-by-hour PV production from a weather file (files.read_weather: GHI / DNI / DHI / air temperature, UTC
    times, site). azimuth in the PVGIS convention: 0 = south, -90 = east, +90 = west. Isotropic sky (Liu-Jordan),
    cell temperature by NOCT, power ∝ irradiance × (1 + γ·(Tc - 25 °C)), system losses, inverter clipping.
    """
    kwp = _kw(peak_power, "peak_power")
    loss = _fraction(losses, "losses")
    times = np.asarray(weather["times_utc"], dtype="datetime64[s]")
    ghi, dni, dhi = (np.asarray(weather[k], dtype=float) for k in ("ghi", "dni", "dhi"))
    t_air = np.asarray(weather.get("temperature") if weather.get("temperature") is not None else
                       np.full(times.size, 20.0), dtype=float)
    zenith, sun_az = solar_position(times, float(weather["latitude"]), float(weather["longitude"]))
    beta = math.radians(float(tilt))
    panel_az = math.radians((180 + float(azimuth)) % 360)
    z = np.radians(zenith)
    up = zenith < 90
    cos_inc = np.cos(z) * math.cos(beta) + np.sin(z) * math.sin(beta) * np.cos(np.radians(sun_az) - panel_az)
    beam = np.where(up, dni * np.clip(cos_inc, 0, None), 0.0)
    poa = beam + dhi * (1 + math.cos(beta)) / 2 + ghi * float(albedo) * (1 - math.cos(beta)) / 2
    t_cell = t_air + poa * (float(noct) - 20) / 800
    dc = kwp * poa / 1000 * (1 + float(temperature_coefficient) * (t_cell - 25)) * (1 - loss)
    dc = np.clip(dc, 0, None)
    clipped = 0.0
    if inverter_power is not None:
        limit = _kw(inverter_power, "inverter_power")
        clipped = float(np.clip(dc - limit, 0, None).sum())
        dc = np.minimum(dc, limit)
    months = times.astype("datetime64[M]").astype(int) % 12
    monthly = {MONTHS[m]: float(dc[months == m].sum()) for m in range(12)}
    poa_monthly = {MONTHS[m]: float(poa[months == m].sum() / 1000) for m in range(12)}
    annual = float(dc.sum())
    closure_model = np.where(up, dni * np.cos(z), 0.0) + dhi
    daylight = ghi > 50
    ratio = float(closure_model[daylight].sum() / ghi[daylight].sum()) if daylight.any() else float("nan")
    out = {"site": {"latitude": weather["latitude"], "longitude": weather["longitude"],
                    "source": weather.get("source", "")},
           "hours": int(times.size), "peak_power_kWp": kwp, "tilt_deg": float(tilt), "azimuth_deg_pvgis": float(azimuth),
           "monthly_kWh": monthly, "annual_kWh": annual, "specific_yield_kWh_per_kWp": annual / kwp,
           "poa_irradiation_kWh_m2": float(poa.sum() / 1000), "poa_monthly_kWh_m2": poa_monthly,
           "horizontal_irradiation_kWh_m2": float(ghi.sum() / 1000),
           "performance_ratio": annual / (kwp * float(poa.sum() / 1000)) if poa.sum() else None,
           "clipped_kWh": clipped,
           "check": {"method": "weather data closure: DNI·cos z + DHI with the computed sun position vs GHI "
                               "(validates the timestamps and the solar geometry)",
                     "ratio": ratio, "agrees": bool(0.93 <= ratio <= 1.07)},
           "notes": [f"system losses {loss * 100:g} %, γ {temperature_coefficient * 100:g} %/K, NOCT {noct:g} °C, "
                     f"albedo {albedo:g}, isotropic sky (conservative on tilted planes); no shading"]}
    if keep_hourly:                     # internal keys (dropped from the tool's answer)
        out["_hourly_kWh"] = dc
        out["_times"] = times
    return out


# --------------------------------------------------------------------------- #
# Battery, payback
# --------------------------------------------------------------------------- #

def self_consumption(production: Sequence[float], consumption: Sequence[float], battery_kWh: Any = 0,
                     battery_kW: Any = None, round_trip_efficiency: Any = 0.9, min_soc: Any = 0.1,
                     interval_hours: float = 1.0) -> dict:
    """
    Hour-by-hour self-consumption with an optional battery (charged only from PV surplus, discharged to the home):
    production and consumption in kWh per interval, aligned. Self-consumption = share of PV used at home;
    self-sufficiency = share of the consumption covered by PV.
    """
    pv = np.asarray(production, dtype=float)
    load = np.asarray(consumption, dtype=float)
    if pv.size != load.size or pv.size == 0:
        raise ElectricalError("production and consumption must have the same, non-zero length")
    capacity = _kwh(battery_kWh, "battery_kWh")
    power = (_kw(battery_kW, "battery_kW") if battery_kW is not None else capacity / 2) * float(interval_hours)
    eff = math.sqrt(_fraction(round_trip_efficiency, "round_trip_efficiency"))
    floor = capacity * _fraction(min_soc, "min_soc")
    soc = floor
    direct = np.minimum(pv, load)
    charged = discharged = exported = imported = 0.0
    for surplus, deficit in zip(pv - direct, load - direct):
        if surplus > 0 and capacity > 0:
            into = min(surplus, power, (capacity - soc) / eff)
            soc += into * eff
            charged += into
            surplus -= into
        if deficit > 0 and capacity > 0:
            out_ = min(deficit, power, (soc - floor) * eff)
            soc -= out_ / eff
            discharged += out_
            deficit -= out_
        exported += max(surplus, 0.0)
        imported += max(deficit, 0.0)
    total_pv, total_load = float(pv.sum()), float(load.sum())
    used = float(direct.sum()) + discharged
    balance_pv = float(direct.sum()) + charged + exported
    out = {"production_kWh": total_pv, "consumption_kWh": total_load, "direct_self_consumption_kWh":
           float(direct.sum()), "from_battery_kWh": discharged, "to_battery_kWh": charged, "exported_kWh": exported,
           "imported_kWh": imported,
           "self_consumption_pct": (float(direct.sum()) + charged) / total_pv * 100 if total_pv else 0.0,
           "self_sufficiency_pct": used / total_load * 100 if total_load else 0.0,
           "battery_equivalent_cycles": discharged / (capacity - floor) if capacity > floor else 0.0,
           "battery_losses_kWh": charged - discharged - (soc - floor),
           "check": {"method": "energy balance: PV = direct + to battery + exported, load = direct + from battery "
                               "+ imported", "agrees": _agree(balance_pv, total_pv, absolute=1e-6) and
                     _agree(float(direct.sum()) + discharged + imported, total_load, absolute=1e-6)}}
    if capacity > 0:
        out["notes"] = [f"battery {capacity:g} kWh, {power / float(interval_hours):g} kW, round trip "
                        f"{eff ** 2 * 100:g} %, minimum charge {floor:g} kWh, starts empty"]
    return out


def payback(investment: float, years: int = 20, annual_savings: float | None = None,
            self_consumed_kWh: float | None = None, energy_price: float | None = None, exported_kWh: float = 0.0,
            export_price: float = 0.0, annual_costs: float = 0.0, degradation: Any = 0.005,
            price_escalation: Any = 0.0, discount_rate: Any = 0.03, incentive_pct: Any = 0.0,
            incentive_years: int = 10) -> dict:
    """
    Cash flows of an energy investment (PV, battery, heat pump...): yearly savings (or self-consumed kWh × price +
    exported kWh × export price) with degradation and price escalation, yearly costs, an incentive paid as a share of
    the investment over some years (e.g. a 50 % tax deduction over 10 years). NPV, IRR, simple and discounted payback.
    """
    n = int(years)
    if n < 1 or float(investment) <= 0:
        raise ElectricalError("positive investment and years ≥ 1")
    if annual_savings is None:
        if self_consumed_kWh is None or energy_price is None:
            raise ElectricalError("give annual_savings, or self_consumed_kWh with energy_price")
        annual_savings = float(self_consumed_kWh) * float(energy_price) + float(exported_kWh) * float(export_price)
    d, g, r = _fraction(degradation, "degradation"), _fraction(price_escalation, "price_escalation"), \
        _fraction(discount_rate, "discount_rate")
    incentive = float(investment) * _fraction(incentive_pct, "incentive_pct")
    flows = [-float(investment)]
    for year in range(1, n + 1):
        saving = float(annual_savings) * (1 - d) ** (year - 1) * (1 + g) ** (year - 1)
        bonus = incentive / int(incentive_years) if incentive and year <= int(incentive_years) else 0.0
        flows.append(saving + bonus - float(annual_costs))

    def npv(rate: float) -> float:
        return sum(f / (1 + rate) ** t for t, f in enumerate(flows))

    def payback_year(discounted: bool) -> float | None:
        cumulative = flows[0]
        for t in range(1, len(flows)):
            value = flows[t] / ((1 + r) ** t if discounted else 1)
            if cumulative + value >= 0:
                return t - 1 + (-cumulative / value if value else 0)
            cumulative += value
        return None

    irr = None
    if npv(-0.99) > 0 > npv(10.0):
        low, high = -0.99, 10.0
        for _ in range(200):
            mid = (low + high) / 2
            if npv(mid) > 0:
                low = mid
            else:
                high = mid
        irr = (low + high) / 2
    out: dict[str, Any] = {"cash_flows": flows, "NPV": npv(r), "IRR": irr, "simple_payback_years": payback_year(False),
                           "discounted_payback_years": payback_year(True), "total_net_gain": sum(flows),
                           "first_year_savings": float(annual_savings)}
    if irr is not None:
        out["check"] = {"method": "NPV at the IRR ≈ 0", "agrees": abs(npv(irr)) <= 1e-6 * float(investment)}
    out["notes"] = [f"degradation {d * 100:g} %/yr, price escalation {g * 100:g} %/yr, discount rate {r * 100:g} %: "
                    "assumptions to state; money in the currency of the inputs"]
    return out


# --------------------------------------------------------------------------- #
# EV, heat pump, solar thermal, CO2
# --------------------------------------------------------------------------- #

def ev_charging(battery_kWh: Any, soc_from: Any, soc_to: Any, charger_kW: Any, meter_kW: Any = None,
                other_load_kW: Any = 0, meter_tolerance: Any = 0.10, efficiency: Any = 0.9,
                energy_price: float | None = None, consumption_kWh_per_100km: float | None = None) -> dict:
    """
    Home EV charging: energy into the battery and from the grid, the power really available (the charger, or what
    the meter leaves free: contract power + tolerance - other loads; Italian meters allow +10 % indefinitely), time,
    cost, range added.
    """
    capacity = _kwh(battery_kWh, "battery_kWh")
    start, end = _fraction(soc_from, "soc_from"), _fraction(soc_to, "soc_to")
    if not 0 <= start < end <= 1:
        raise ElectricalError("0 ≤ soc_from < soc_to ≤ 100 %")
    eff = _fraction(efficiency, "efficiency")
    into = capacity * (end - start)
    grid = into / eff
    power = _kw(charger_kW, "charger_kW")
    limited_by = "charger"
    if meter_kW is not None:
        free = _kw(meter_kW, "meter_kW") * (1 + _fraction(meter_tolerance, "meter_tolerance")) - \
            _kw(other_load_kW, "other_load_kW")
        if free <= 0:
            raise ElectricalError("the other loads already use all the meter's power")
        if free < power:
            power, limited_by = free, "meter"
    out: dict[str, Any] = {"energy_to_battery_kWh": into, "energy_from_grid_kWh": grid, "charging_power_kW": power,
                           "limited_by": limited_by, "time_h": grid / power}
    if energy_price is not None:
        out["cost"] = grid * float(energy_price)
    if consumption_kWh_per_100km:
        out["range_added_km"] = into / float(consumption_kWh_per_100km) * 100
    out["notes"] = ["constant power assumed: above ~80 % the car tapers the charge, so the last part takes longer"]
    return out


def heat_pump(heat_demand: Any, scop: float, electricity_price: float, gas_price_per_m3: float | None = None,
              boiler_efficiency: Any = 0.9, gas_kWh_per_m3: float = 9.59, electricity_CO2_kg_per_kWh: float | None = None,
              flow_temperature: Any = None, outdoor_temperature: Any = None) -> dict:
    """
    Seasonal comparison for the same useful heat: heat pump (electricity = heat / SCOP) vs gas boiler (gas = heat /
    efficiency / calorific value; 9.59 kWh/Sm³ = methane lower heating value, an assumption). CO2: gas with the
    IPCC factor 56.1 kg/GJ, electricity only with the user's grid factor. With flow and outdoor temperatures, the
    Carnot COP bounds the SCOP.
    """
    heat = _kwh(heat_demand, "heat_demand")
    cop = float(scop)
    if cop <= 1:
        raise ElectricalError("SCOP above 1")
    electricity = heat / cop
    out: dict[str, Any] = {"heat_kWh": heat, "heat_pump": {"electricity_kWh": electricity,
                                                         "cost": electricity * float(electricity_price)}}
    eta = _fraction(boiler_efficiency, "boiler_efficiency")
    gas_kwh = heat / eta
    if gas_price_per_m3 is not None:
        m3 = gas_kwh / float(gas_kWh_per_m3)
        out["boiler"] = {"gas_kWh": gas_kwh, "gas_Sm3": m3, "cost": m3 * float(gas_price_per_m3)}
        out["yearly_saving_heat_pump"] = out["boiler"]["cost"] - out["heat_pump"]["cost"]
        out["break_even_electricity_price"] = out["boiler"]["cost"] / electricity
    gas_co2 = gas_kwh * 0.0036 * 56.1
    out.setdefault("boiler", {"gas_kWh": gas_kwh})["CO2_kg"] = gas_co2
    if electricity_CO2_kg_per_kWh is not None:
        out["heat_pump"]["CO2_kg"] = electricity * float(electricity_CO2_kg_per_kWh)
    if flow_temperature is not None and outdoor_temperature is not None:
        hot = q(flow_temperature, "temperature", "flow_temperature")
        cold = q(outdoor_temperature, "temperature", "outdoor_temperature")
        if hot <= cold:
            raise ElectricalError("the flow temperature must be above the outdoor one")
        carnot = hot / (hot - cold)
        out["carnot_COP"] = carnot
        out["check"] = {"method": "SCOP below the Carnot COP of the temperatures", "agrees": cop < carnot}
        if cop >= carnot:
            out["warnings"] = ["the SCOP exceeds the Carnot limit for these temperatures: check the data"]
    out["notes"] = [f"boiler efficiency {eta:g} on the lower heating value, {gas_kWh_per_m3:g} kWh/Sm³; prices in "
                    "the currency of the inputs; fixed charges and maintenance excluded"]
    return out


def solar_thermal(area: Any, irradiance: Any, eta0: float, a1: float, a2: float, mean_temperature: Any,
                  ambient_temperature: Any, irradiation: Any = None) -> dict:
    """
    Collector efficiency (EN ISO 9806): η = η0 - a1·ΔT/G - a2·ΔT²/G with ΔT = Tm - Ta; useful power, and the energy of
    a period from its irradiation on the collector plane (constant-efficiency estimate).
    """
    a = q(area, "area", "area")
    g = q(irradiance, "irradiance", "irradiance")
    if g <= 0:
        raise ElectricalError("irradiance must be positive")
    dt = q(mean_temperature, "temperature", "mean_temperature") - q(ambient_temperature, "temperature",
                                                                      "ambient_temperature")
    eta = float(eta0) - float(a1) * dt / g - float(a2) * dt ** 2 / g
    out: dict[str, Any] = {"efficiency": max(eta, 0.0), "useful_power_W": max(eta, 0.0) * g * a, "delta_T_K": dt}
    if eta <= 0:
        out["warnings"] = ["no useful heat: the losses exceed the absorbed irradiance (stagnation)"]
    if irradiation is not None:
        h = q(irradiation, "irradiation", "irradiation") / 3.6e6
        out["period_energy_kWh"] = max(eta, 0.0) * h * a
    return out


def co2(energy: Any, factor_kg_per_kWh: float) -> dict:
    """CO2 of an energy use with the given emission factor (cite its source: grid mix, year, country)."""
    kwh = _kwh(energy, "energy")
    return {"energy_kWh": kwh, "factor_kg_per_kWh": float(factor_kg_per_kWh), "CO2_kg": kwh * float(factor_kg_per_kWh)}

