"""QGroundControl missions (.plan JSON, .waypoints QGC WPL 110): reading, statistics, writing."""

from __future__ import annotations

import json
from typing import Any, Sequence

from engine.domains.engineering.aeronautics import AeroError
from engine.domains.engineering.mechanics.units import q, q_opt


# --------------------------------------------------------------------------- #
# Missions (QGroundControl)
# --------------------------------------------------------------------------- #

COMMANDS = {16: "waypoint", 17: "loiter", 19: "loiter time", 20: "return to launch", 21: "land", 22: "takeoff",
            84: "VTOL takeoff", 85: "VTOL land", 178: "change speed", 183: "set servo", 201: "set ROI",
            206: "camera trigger distance", 2000: "image start capture"}
NAV_COMMANDS = {16, 17, 19, 21, 22, 84, 85}


def read_mission(text: str, name: str = "mission") -> dict:
    """A QGroundControl .plan (JSON) or .waypoints (QGC WPL 110) mission -> items with lat / lon / alt."""
    items: list[dict] = []
    home = None
    stripped = str(text).lstrip()
    if stripped.startswith("{"):
        try:
            plan = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise AeroError(f"{name}: not valid JSON ({exc})") from None
        mission = plan.get("mission") or {}
        home_pos = mission.get("plannedHomePosition")
        if home_pos:
            home = {"lat": home_pos[0], "lon": home_pos[1], "alt": home_pos[2]}

        def walk(entries):
            for entry in entries:
                if entry.get("type") == "ComplexItem":
                    items.append({"command": entry.get("complexItemType", "complex"), "complex": True})
                    continue
                params = entry.get("params") or [0] * 7
                items.append({"command": int(entry.get("command", 0)), "frame": entry.get("frame"),
                              "lat": params[4], "lon": params[5], "alt": params[6], "params": params[:4]})
        walk(mission.get("items") or [])
        kind = "QGroundControl .plan"
    elif stripped.startswith("QGC WPL"):
        for line in stripped.splitlines()[1:]:
            parts = line.split()
            if len(parts) < 12:
                continue
            index, _current, frame, command = (int(parts[i]) for i in range(4))
            p = [float(v) for v in parts[4:11]]
            entry = {"command": command, "frame": frame, "lat": p[4], "lon": p[5], "alt": p[6], "params": p[:4]}
            if index == 0:
                home = {"lat": p[4], "lon": p[5], "alt": p[6]}
            else:
                items.append(entry)
        kind = "QGC WPL 110 .waypoints"
    else:
        raise AeroError(f"{name}: neither a QGroundControl .plan nor a QGC WPL .waypoints file")
    for item in items:
        if isinstance(item.get("command"), int):
            item["name"] = COMMANDS.get(item["command"], f"MAV_CMD {item['command']}")
    return {"kind": kind, "home": home, "items": items}


def mission_stats(mission: dict, speed: Any = "10 m/s", power: Any = None, battery_energy: Any = None,
                  height_limit: Any = "120 m") -> dict:
    from engine.domains.humanities.geography.coords import great_circle_m

    nav = [it for it in mission["items"] if it.get("command") in NAV_COMMANDS and it.get("lat") not in (None, 0)
           and it.get("lon") not in (None, 0)]
    route_points = ([mission["home"]] if mission.get("home") else []) + nav
    distance = sum(great_circle_m(a["lat"], a["lon"], b["lat"], b["lon"])
                   for a, b in zip(route_points, route_points[1:]))
    v = q(speed, "velocity", "speed")
    out: dict[str, Any] = {"kind": mission["kind"], "items": len(mission["items"]), "navigation_items": len(nav),
                           "route_distance_m": distance, "flight_time_min": distance / v / 60 if v else None}
    if mission.get("home"):
        home = mission["home"]
        out["max_distance_from_home_m"] = max((great_circle_m(home["lat"], home["lon"], p["lat"], p["lon"])
                                               for p in nav), default=0.0)
    limit = q(height_limit, "length", "height_limit")
    high = [i for i, it in enumerate(mission["items"]) if isinstance(it.get("alt"), (int, float))
            and it.get("frame") in (3, 10, None) and it["alt"] > limit]
    if high:
        out["warning"] = (f"{len(high)} item(s) above {limit:g} m (relative / terrain frame): above the EU open "
                          "category limit of 120 m")
    p = q_opt(power, "power", "power")
    if p:
        energy = p * distance / v / 3600 if v else None
        out["energy_needed_Wh"] = energy
        if battery_energy is not None and energy is not None:
            available = q(battery_energy, "energy", "battery_energy")
            out["battery_use_pct"] = energy / (available / 3600) * 100
            if out["battery_use_pct"] > 70:
                out.setdefault("warnings", []).append("the mission uses more than 70 % of the battery: keep a reserve")
    out["note"] = "straight legs at constant speed, no wind, no climb energy; plan reserves and check the rules"
    return out


def write_mission(waypoints: Sequence[Any], altitude: Any = "50 m", home: Any = None, fmt: str = "plan",
                  takeoff: bool = True, return_to_launch: bool = True, speed: Any = None) -> str:
    """A simple mission (takeoff, waypoints, RTL) as a .plan JSON or a .waypoints text; altitudes relative to home."""
    alt = q(altitude, "length", "altitude")
    points = []
    for wp in waypoints:
        if isinstance(wp, dict):
            points.append((float(wp["lat"]), float(wp["lon"]), q(wp.get("alt", alt), "length", "alt")))
        else:
            points.append((float(wp[0]), float(wp[1]), float(wp[2]) if len(wp) > 2 else alt))
    if not points:
        raise AeroError("at least one waypoint")
    for lat, lon, _ in points:
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise AeroError(f"waypoint {lat}, {lon} outside the valid range")
    h = (float(home[0]), float(home[1]), float(home[2]) if len(home) > 2 else 0.0) if home else \
        (points[0][0], points[0][1], 0.0)
    sequence = []
    if takeoff:
        sequence.append((22, 3, [0, 0, 0, 0, h[0], h[1], alt]))
    for lat, lon, a in points:
        sequence.append((16, 3, [0, 0, 0, 0, lat, lon, a]))
    if return_to_launch:
        sequence.append((20, 2, [0, 0, 0, 0, 0, 0, 0]))
    if fmt == "waypoints":
        lines = ["QGC WPL 110", f"0\t1\t0\t16\t0\t0\t0\t0\t{h[0]:.8f}\t{h[1]:.8f}\t{h[2]:.2f}\t1"]
        for i, (command, frame, p) in enumerate(sequence, start=1):
            lines.append("\t".join([str(i), "0", str(frame), str(command)] + [f"{v:.8f}" if k in (4, 5) else f"{v:g}"
                                                                           for k, v in enumerate(p)] + ["1"]))
        return "\n".join(lines) + "\n"
    items = [{"type": "SimpleItem", "autoContinue": True, "command": command, "doJumpId": i + 1, "frame": frame,
              "params": p, "AMSLAltAboveTerrain": None, "Altitude": p[6], "AltitudeMode": 1}
             for i, (command, frame, p) in enumerate(sequence)]
    plan = {"fileType": "Plan", "version": 1, "groundStation": "CarlEgid",
            "geoFence": {"circles": [], "polygons": [], "version": 2},
            "rallyPoints": {"points": [], "version": 2},
            "mission": {"version": 2, "firmwareType": 12, "vehicleType": 2, "cruiseSpeed": 15,
                        "hoverSpeed": q(speed, "velocity", "speed") if speed is not None else 5,
                        "plannedHomePosition": list(h), "items": items}}
    return json.dumps(plan, indent=2) + "\n"
