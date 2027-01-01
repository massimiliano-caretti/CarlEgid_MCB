"""Flight planning calculations: wind triangle, crosswind, route legs on the ellipsoid, top of descent."""

from __future__ import annotations

import math
import re
from typing import Any, Sequence

from engine.domains.engineering.aeronautics import AeroError, check
from engine.domains.engineering.mechanics.units import q, q_opt


KT = 1852 / 3600
FT = 0.3048
NM = 1852.0


def _angle(value: Any, name: str) -> float:
    try:
        return float(value) % 360
    except (TypeError, ValueError):
        raise AeroError(f"{name}: degrees (0-360)") from None


def wind_triangle(true_course: float, tas: Any, wind_direction: float, wind_speed: Any) -> dict:
    """Wind direction = where the wind blows FROM (true)."""
    tc = math.radians(_angle(true_course, "true_course"))
    v = q(tas, "velocity", "tas")
    wd = math.radians(_angle(wind_direction, "wind_direction"))
    ws = q(wind_speed, "velocity", "wind_speed")
    cross = ws * math.sin(wd - tc)
    if abs(cross) >= v:
        raise AeroError("the crosswind is stronger than the airspeed: the course cannot be held")
    wca = math.asin(cross / v)
    gs = v * math.cos(wca) - ws * math.cos(wd - tc)
    heading = (math.degrees(tc + wca)) % 360
    # check: air vector + wind vector = ground vector along the course
    hx, hy = v * math.sin(tc + wca), v * math.cos(tc + wca)
    wx, wy = -ws * math.sin(wd), -ws * math.cos(wd)
    gx, gy = hx + wx, hy + wy
    return {"true_heading_deg": heading, "wind_correction_angle_deg": math.degrees(wca), "ground_speed_m_s": gs,
            "ground_speed_kt": gs / KT, "headwind_component_kt": ws * math.cos(wd - tc) / KT,
            "crosswind_component_kt": cross / KT,
            "check": check("vector sum air + wind = ground speed", gs, math.hypot(gx, gy), rel_tol=1e-9),
            "note": "true directions; apply the magnetic variation for magnetic headings"}


def crosswind(runway_heading: float, wind_direction: float, wind_speed: Any, gust: Any = None) -> dict:
    rwy = math.radians(_angle(runway_heading, "runway_heading"))
    wd = math.radians(_angle(wind_direction, "wind_direction"))
    ws = q(wind_speed, "velocity", "wind_speed")
    out = {"headwind_kt": ws * math.cos(wd - rwy) / KT, "crosswind_kt": abs(ws * math.sin(wd - rwy)) / KT,
           "crosswind_from": "right" if math.sin(wd - rwy) > 0 else "left"}
    if gust is not None:
        g = q(gust, "velocity", "gust")
        out["gust_crosswind_kt"] = abs(g * math.sin(wd - rwy)) / KT
    if out["headwind_kt"] < 0:
        out["note"] = "tailwind component: check the aircraft's tailwind limit or use the other runway end"
    out["reminder"] = "compare with the aircraft's maximum demonstrated crosswind (flight manual)"
    return out


def route(waypoints: Sequence[Any], ground_speed: Any = None, fuel_flow: Any = None) -> dict:
    """waypoints [[lat, lon] | {name, lat, lon}]; fuel_flow as mass or volume per hour ('30 l/h', '25 kg/h')."""
    from engine.domains.humanities.geography.coords import inverse

    points = []
    for i, wp in enumerate(waypoints):
        if isinstance(wp, dict):
            points.append((str(wp.get("name") or f"WP{i + 1}"), float(wp["lat"]), float(wp["lon"])))
        else:
            points.append((f"WP{i + 1}", float(wp[0]), float(wp[1])))
    if len(points) < 2:
        raise AeroError("at least two waypoints")
    gs = q_opt(ground_speed, "velocity", "ground_speed")
    legs, total = [], 0.0
    for (n1, la1, lo1), (n2, la2, lo2) in zip(points, points[1:]):
        geo = inverse(la1, lo1, la2, lo2)
        distance = geo["distance_m"]
        total += distance
        leg = {"from": n1, "to": n2, "distance_NM": distance / NM, "distance_km": distance / 1e3,
               "initial_true_course_deg": geo["azimuth1_deg"]}
        if gs:
            leg["time_min"] = distance / gs / 60
        legs.append(leg)
    out: dict[str, Any] = {"legs": legs, "total_NM": total / NM, "total_km": total / 1e3,
                           "method": "geodesics on the WGS84 ellipsoid (Vincenty, Geography agent)"}
    if gs:
        out["total_time_min"] = total / gs / 60
        if fuel_flow is not None:
            match = re.fullmatch(r"\s*(\d+(?:[.,]\d+)?)\s*([^/\s]*)\s*(?:/\s*(h|hr|hour|min))?\s*", str(fuel_flow),
                                 re.I)
            if not match:
                raise AeroError("fuel_flow: an amount per hour ('30 l/h', '25 kg/h') or per minute ('0.5 kg/min')")
            rate = float(match.group(1).replace(",", "."))
            per_second = rate / (60 if (match.group(3) or "h").lower() == "min" else 3600)
            out["fuel"] = f"{per_second * total / gs:.3g} {match.group(2)}".strip()
            out["fuel_note"] = "trip fuel only: add taxi, climb extra, alternate and the legal final reserve"
    return out


def descent(altitude_to_lose: Any, ground_speed: Any, angle_deg: float | None = 3.0, rate: Any = None) -> dict:
    h = q(altitude_to_lose, "length", "altitude_to_lose")
    gs = q(ground_speed, "velocity", "ground_speed")
    if rate is not None:
        vv = q(rate, "velocity", "rate")
        time = h / vv
        distance = gs * time
        angle = math.degrees(math.atan(vv / gs))
    else:
        angle = float(angle_deg)
        distance = h / math.tan(math.radians(angle))
        time = distance / gs
        vv = h / time
    return {"distance_NM": distance / NM, "distance_km": distance / 1e3, "time_min": time / 60,
            "descent_rate_ft_min": vv / FT * 60, "path_angle_deg": angle,
            "check": check("rule of thumb: 3° path ≈ 318 ft per NM", h / FT / (distance / NM),
                           math.tan(math.radians(angle)) * NM / FT, rel_tol=1e-9)}
