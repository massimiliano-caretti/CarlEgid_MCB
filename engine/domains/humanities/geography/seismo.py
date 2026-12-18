"""
Seismology: magnitudes, seismic moment and radiated energy, and the USGS earthquake catalogue (FDSN event web
service, GeoJSON; public and anonymous: declared by the tool before the contact).

  energy      log10 E[J] = 1.5 M + 4.8 (Gutenberg & Richter 1956; Kanamori 1977), with the TNT equivalent
              (1 t TNT = 4.184e9 J)
  moment      Mw = 2/3 (log10 M0[N·m] - 9.1) (IASPEI 2013 standard; Hanks & Kanamori 1979)
  comparison  ground-motion amplitude ratio 10^ΔM, energy ratio 10^(1.5 ΔM)
Waveforms (miniSEED) and QuakeML are read by ObsPy in run_python scripts when installed.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from engine.domains.humanities.geography import GeographyError

USGS_URL = "https://earthquake.usgs.gov/fdsnws/event/1/query"
TNT_TONNE_J = 4.184e9


def energy_j(magnitude: float) -> float:
    return 10 ** (1.5 * float(magnitude) + 4.8)


def moment_from_mw(mw: float) -> float:
    return 10 ** (1.5 * float(mw) + 9.1)


def mw_from_moment(moment_nm: float) -> float:
    if moment_nm <= 0:
        raise GeographyError("the seismic moment must be positive (N·m)")
    return 2 / 3 * (math.log10(moment_nm) - 9.1)


def magnitude_facts(args: dict) -> dict:
    """The 'seismic' operation: energy / moment of a magnitude, Mw of a moment, or the comparison of two."""
    try:
        if "moment_nm" in args:
            mw = mw_from_moment(float(args["moment_nm"]))
            return {"mw": round(mw, 2), "formula": "Mw = 2/3 (log10 M0 - 9.1), IASPEI"}
        magnitude = float(args["magnitude"])
    except (KeyError, TypeError, ValueError) as exc:
        raise GeographyError("seismic needs magnitude (and optionally compare_to) or moment_nm") from exc
    energy = energy_j(magnitude)
    result = {"magnitude": magnitude, "energy_j": float(f"{energy:.4g}"),
              "tnt_equivalent_t": float(f"{energy / TNT_TONNE_J:.4g}"),
              "seismic_moment_nm_if_mw": float(f"{moment_from_mw(magnitude):.4g}"),
              "formula": "log10 E = 1.5 M + 4.8 (Gutenberg-Richter / Kanamori); M0 from Mw (IASPEI)"}
    if args.get("compare_to") is not None:
        other = float(args["compare_to"])
        delta = magnitude - other
        result["comparison"] = {"to": other, "amplitude_ratio": float(f"{10 ** delta:.4g}"),
                                "energy_ratio": float(f"{10 ** (1.5 * delta):.4g}")}
    return result


def limit_of(args: dict) -> int:
    """How many events one query asks for (limit, 1..500, default 100)."""
    return max(1, min(500, int(args.get("limit") or 100)))


def count_summary(events: list[dict], limit: int, order: str = "time") -> dict:
    """{"count", "limit", "complete"(, "note")}: a list as long as the limit may be cut, so its length is not the
    number of earthquakes of the area and period."""
    summary: dict = {"count": len(events), "limit": limit, "complete": len(events) < limit}
    if not summary["complete"]:
        first = {"time": "most recent", "time-asc": "oldest", "magnitude": "largest",
                 "magnitude-asc": "smallest"}.get(order, "first")
        summary["note"] = (f"the list stops at the limit of {limit}: these are the {limit} {first} events, the "
                           "catalogue may hold more for this area and period (a larger limit up to 500, a shorter "
                           "period or a higher minimum magnitude gives the full list)")
    return summary


def query_url(args: dict, base: str = USGS_URL) -> str:
    """The FDSN query of the USGS catalogue (GeoJSON) for a place / box, a period and a magnitude range."""
    query: dict = {"format": "geojson", "orderby": str(args.get("order") or "time"), "limit": limit_of(args)}
    for key in ("starttime", "endtime"):
        if args.get(key):
            query[key] = str(args[key])
    if not args.get("starttime"):
        days = max(1, min(36_500, int(args.get("days") or 30)))
        query["starttime"] = (datetime.now(timezone.utc) - timedelta(days=days)).date().isoformat()
    if args.get("min_magnitude") is not None:
        query["minmagnitude"] = float(args["min_magnitude"])
    if args.get("max_magnitude") is not None:
        query["maxmagnitude"] = float(args["max_magnitude"])
    if args.get("latitude") is not None and args.get("longitude") is not None:
        query.update(latitude=float(args["latitude"]), longitude=float(args["longitude"]),
                     maxradiuskm=min(20_001.6, float(args.get("radius_km") or 300)))
    elif args.get("bbox"):
        try:
            west, south, east, north = (float(v) for v in args["bbox"])
        except (TypeError, ValueError) as exc:
            raise GeographyError("bbox: [west, south, east, north] in degrees") from exc
        query.update(minlongitude=west, minlatitude=south, maxlongitude=east, maxlatitude=north)
    if query["orderby"] not in ("time", "time-asc", "magnitude", "magnitude-asc"):
        raise GeographyError("order: time, time-asc, magnitude or magnitude-asc")
    return f"{base}?{urlencode(query)}"


def parse_events(data: dict) -> list[dict]:
    """The events of a USGS GeoJSON answer as compact rows (UTC times, depth in km)."""
    rows = []
    for feature in data.get("features") or []:
        props = feature.get("properties") or {}
        coords = (feature.get("geometry") or {}).get("coordinates") or [None, None, None]
        when = props.get("time")
        rows.append({
            "time_utc": datetime.fromtimestamp(when / 1000, timezone.utc).isoformat(timespec="seconds")
            if isinstance(when, (int, float)) else None,
            "magnitude": props.get("mag"), "magnitude_type": props.get("magType"), "place": props.get("place"),
            "latitude": coords[1], "longitude": coords[0], "depth_km": coords[2] if len(coords) > 2 else None,
            "felt_reports": props.get("felt"), "pager_alert": props.get("alert"), "tsunami_flag": props.get("tsunami"),
            "id": feature.get("id"), "url": props.get("url")})
    return rows
