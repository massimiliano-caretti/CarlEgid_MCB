"""
PVGIS (Photovoltaic Geographical Information System, EU Joint Research Centre): free, public, no account. Two calls:

  PVcalc   monthly and yearly production of a grid-connected PV system (kWp, losses, tilt, azimuth or the optimal
           angles) from the satellite radiation database of the place
  tmy      a typical meteorological year (hourly irradiance and temperature) as CSV, read by files.read_weather

This module only builds the URLs and reads the answers; the tool declares every use (online.ensure_online) and
fetches with bounded size and time. Azimuth ("aspect") in the PVGIS convention: 0 = south, -90 = east, 90 = west.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

from engine.domains.engineering.electrical import ElectricalError

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _place(latitude: float, longitude: float) -> None:
    if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
        raise ElectricalError("latitude / longitude out of range")


def pvcalc_url(base: str, latitude: float, longitude: float, peak_power_kw: float, loss_pct: float = 14.0,
               tilt: float | None = None, azimuth: float | None = None, optimal: bool = False,
               mounting: str = "free") -> str:
    _place(latitude, longitude)
    if peak_power_kw <= 0:
        raise ElectricalError("peak power must be positive (kWp)")
    if mounting not in ("free", "building"):
        raise ElectricalError("mounting: free (open rack) or building (integrated)")
    params: dict[str, Any] = {"lat": f"{latitude:.5f}", "lon": f"{longitude:.5f}", "peakpower": f"{peak_power_kw:g}",
                              "loss": f"{loss_pct:g}", "mountingplace": mounting, "outputformat": "json"}
    if optimal:
        params["optimalangles"] = 1
    else:
        params["angle"] = f"{30.0 if tilt is None else tilt:g}"
        params["aspect"] = f"{0.0 if azimuth is None else azimuth:g}"
    return f"{base.rstrip('/')}/PVcalc?{urlencode(params)}"


def tmy_url(base: str, latitude: float, longitude: float) -> str:
    _place(latitude, longitude)
    params = {"lat": f"{latitude:.5f}", "lon": f"{longitude:.5f}", "outputformat": "csv"}
    return f"{base.rstrip('/')}/tmy?{urlencode(params)}"


def parse_pvcalc(data: Any) -> dict:
    """Monthly / yearly energy and irradiation from a PVcalc JSON answer."""
    try:
        outputs = data["outputs"]
        monthly = outputs["monthly"]["fixed"]
        totals = outputs["totals"]["fixed"]
        inputs = data.get("inputs", {})
    except (KeyError, TypeError, AttributeError):
        message = data.get("message") if isinstance(data, dict) else None
        raise ElectricalError(f"unexpected PVGIS answer{': ' + str(message) if message else ''}") from None
    by_month = {MONTHS[int(m["month"]) - 1]: float(m["E_m"]) for m in monthly}
    irradiation = {MONTHS[int(m["month"]) - 1]: float(m.get("H(i)_m", 0.0)) for m in monthly}
    mounting = inputs.get("mounting_system", {}).get("fixed", {})
    meteo = inputs.get("meteo_data", {})
    out = {"monthly_kWh": by_month, "monthly_irradiation_kWh_m2": irradiation, "annual_kWh": float(totals["E_y"]),
           "annual_irradiation_kWh_m2": float(totals.get("H(i)_y", 0.0)),
           "year_to_year_sd_kWh": float(totals.get("SD_y", 0.0)), "total_loss_pct": float(totals.get("l_total", 0.0)),
           "tilt_deg": mounting.get("slope", {}).get("value"), "azimuth_deg": mounting.get("azimuth", {}).get("value"),
           "radiation_database": meteo.get("radiation_db"), "years": [meteo.get("year_min"), meteo.get("year_max")]}
    total = sum(by_month.values())
    out["check"] = {"method": "sum of the monthly values vs PVGIS's yearly total", "sum_kWh": total,
                    "agrees": abs(total - out["annual_kWh"]) <= max(1.0, 0.01 * out["annual_kWh"])}
    return out
