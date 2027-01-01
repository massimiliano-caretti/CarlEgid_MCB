"""Model rocketry: RASP .eng motors, OpenRocket .ork and RockSim .rkt summaries."""

from __future__ import annotations

import gzip
import io
import zipfile
from pathlib import Path

from engine.domains.engineering.astronautics.formats.common import FormatError

# --------------------------------------------------------------------------- #
# RASP .eng motors
# --------------------------------------------------------------------------- #

def parse_eng(text: str) -> list[dict]:
    """Motors of a RASP .eng text: header (designation, diameter mm, length mm, delays, propellant kg, total kg,
    manufacturer) and the thrust curve [[t s, F N]]."""
    motors, current = [], None
    for raw in str(text or "").splitlines():
        line = raw.split(";", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        if current is None or (len(parts) >= 7 and not _is_number(parts[0])):
            if len(parts) < 7:
                raise FormatError(f"RASP header needs 7 fields (designation diameter length delays propellant "
                                  f"total manufacturer): {line!r}")
            current = {"designation": parts[0], "diameter_mm": float(parts[1]), "length_mm": float(parts[2]),
                       "delays": parts[3], "propellant_mass_kg": float(parts[4]), "total_mass_kg": float(parts[5]),
                       "manufacturer": " ".join(parts[6:]), "points": []}
            motors.append(current)
            continue
        if len(parts) >= 2 and _is_number(parts[0]) and _is_number(parts[1]):
            current["points"].append([float(parts[0]), float(parts[1])])
    if not motors or not motors[0]["points"]:
        raise FormatError("no motor with a thrust curve found in this .eng text")
    for motor in motors:
        pts = [[0.0, 0.0]] + motor["points"] if motor["points"][0][0] > 0 else motor["points"]
        impulse = sum((b[0] - a[0]) * (a[1] + b[1]) / 2 for a, b in zip(pts, pts[1:]))
        motor["total_impulse_Ns"] = impulse
        motor["burn_time_s"] = motor["points"][-1][0]
        motor["max_thrust_N"] = max(p[1] for p in motor["points"])
        motor["average_thrust_N"] = impulse / motor["burn_time_s"] if motor["burn_time_s"] else 0.0
        from engine.domains.engineering.astronautics.rockets import motor_class
        motor["class"] = motor_class(impulse)
    return motors


def _is_number(text: str) -> bool:
    try:
        float(text)
        return True
    except ValueError:
        return False


def write_eng(designation: str, diameter_mm: float, length_mm: float, delays: str, propellant_mass_kg: float,
              total_mass_kg: float, manufacturer: str, points: list, comment: str = "") -> str:
    pts = sorted((float(t), float(f)) for t, f in points)
    if not pts:
        raise FormatError("no thrust points")
    if pts[-1][1] != 0:
        raise FormatError("a RASP thrust curve must end with zero thrust")
    lines = [f"; {comment}"] if comment else []
    lines.append(f"{designation.replace(' ', '_')} {diameter_mm:g} {length_mm:g} {delays or '0'} "
                 f"{propellant_mass_kg:.4g} {total_mass_kg:.4g} {manufacturer.replace(' ', '_')}")
    lines += [f"   {t:.3f} {f:.2f}" for t, f in pts if t > 0 or f > 0]
    return "\n".join(lines) + "\n;\n"


# --------------------------------------------------------------------------- #
# OpenRocket .ork and RockSim .rkt
# --------------------------------------------------------------------------- #

def _ork_xml(path: Path) -> bytes:
    from engine.domains.engineering.astronautics import formats     # MAX_BYTES read on the package, where it is tuned

    max_bytes = formats.MAX_BYTES
    raw = Path(path).read_bytes()
    if raw[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            names = [n for n in archive.namelist() if n.endswith(".ork") or n.endswith(".xml")]
            if not names:
                raise FormatError("no rocket XML inside this .ork archive")
            with archive.open(names[0]) as member:
                data = member.read(max_bytes + 1)
    elif raw[:2] == b"\x1f\x8b":
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
            data = stream.read(max_bytes + 1)
    else:
        return raw
    if len(data) > max_bytes:                      # declared sizes can lie: the read itself is capped
        raise FormatError(f"the rocket XML inside this .ork expands beyond {max_bytes // 2**20} MB")
    return data


def summarise_ork(path: Path) -> dict:
    """Components (with lengths in m), motor configurations and stored simulation results of an OpenRocket file."""
    from engine.formats.common.safety import safe_xml

    root = safe_xml(_ork_xml(path))
    rocket = root.find("rocket")
    if rocket is None:
        raise FormatError("not an OpenRocket document (no <rocket>)")
    kinds = ("nosecone", "bodytube", "transition", "trapezoidfinset", "ellipticalfinset", "freeformfinset",
             "innertube", "parachute", "streamer", "masscomponent", "launchlug", "railbutton", "centeringring",
             "bulkhead", "tubecoupler", "engineblock", "shockcord")
    parts = []
    for element in rocket.iter():
        if element.tag in kinds:
            item = {"type": element.tag, "name": (element.findtext("name") or "").strip()}
            for key in ("length", "radius", "aftradius", "rootchord", "tipchord", "height", "fincount", "diameter",
                        "mass", "cd"):
                value = element.findtext(key)
                if value not in (None, "", "auto"):
                    item[key] = float(value) if _is_number(value) else value
            parts.append(item)
    motors = [{"designation": m.findtext("designation") or "", "manufacturer": m.findtext("manufacturer") or "",
               "delay": m.findtext("delay") or ""} for m in rocket.iter("motor")]
    sims = []
    for sim in root.iter("simulation"):
        data = sim.find("flightdata")
        entry = {"name": (sim.findtext("name") or "").strip()}
        if data is not None:
            for key in ("maxaltitude", "maxvelocity", "maxacceleration", "maxmach", "timetoapogee", "flighttime",
                        "groundhitvelocity", "launchrodvelocity"):
                if data.get(key) not in (None, "", "NaN"):
                    entry[key] = float(data.get(key))
        sims.append(entry)
    length = sum(p.get("length", 0.0) for p in parts if p["type"] in ("nosecone", "bodytube", "transition")
                 and isinstance(p.get("length"), float))
    return {"name": (rocket.findtext("name") or "").strip(), "version": root.get("version", ""),
            "components": parts, "outer_length_m": length, "motors": motors, "simulations": sims,
            "note": "lengths in metres (OpenRocket's internal unit); simulation values as stored by OpenRocket"}


def summarise_rkt(path: Path) -> dict:
    """The component tree of a RockSim .rkt (names, lengths in mm, masses in g as stored)."""
    from engine.formats.common.safety import safe_xml

    root = safe_xml(Path(path).read_bytes())
    parts = []
    for element in root.iter():
        name = element.findtext("Name")
        if name is not None and element.tag not in ("RockSimDocument", "DesignInformation"):
            item = {"type": element.tag, "name": name.strip()}
            for key in ("Len", "OD", "BaseDia", "RootChord", "TipChord", "SemiSpan", "FinCount", "KnownMass"):
                value = element.findtext(key)
                if value and _is_number(value):
                    item[key] = float(value)
            parts.append(item)
    if not parts:
        raise FormatError("no RockSim components found")
    return {"components": parts, "note": "RockSim stores lengths in mm and masses in g"}
