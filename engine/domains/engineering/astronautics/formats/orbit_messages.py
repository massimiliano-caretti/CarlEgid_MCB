"""Orbit data: TLE / 3LE, CCSDS OMM (KVN, XML, JSON), CCSDS OEM / OPM (KVN)."""

from __future__ import annotations

import json
import math
import re
from datetime import datetime, timedelta, timezone

from engine.domains.engineering.astronautics.formats.common import FormatError

# --------------------------------------------------------------------------- #
# TLE
# --------------------------------------------------------------------------- #

def tle_checksum(line: str) -> int:
    total = 0
    for char in line[:68]:
        if char.isdigit():
            total += int(char)
        elif char == "-":
            total += 1
    return total % 10


def _tle_float(text: str) -> float:
    """TLE assumed-decimal exponent fields: ' 12345-3' = 0.12345e-3."""
    text = text.strip()
    if not text or text in ("00000-0", "00000+0", "+00000-0", "-00000-0"):
        return 0.0
    match = re.fullmatch(r"([-+]?)(\d+)([-+]\d)", text)
    if not match:
        return float(text)
    return float(f"{match.group(1)}0.{match.group(2)}e{match.group(3)}")


def _tle_epoch(text: str) -> datetime:
    year = int(text[:2])
    year += 2000 if year < 57 else 1900
    return datetime(year, 1, 1, tzinfo=timezone.utc) + timedelta(days=float(text[2:]) - 1)


def _jd(moment: datetime) -> float:
    from engine.domains.engineering.astronautics.bodies import julian_date

    return julian_date(moment)


def parse_tle(text: str) -> list[dict]:
    """Every satellite of a TLE / 3LE text (name lines optional)."""
    lines = [line.rstrip() for line in str(text or "").splitlines() if line.strip()]
    sats, name = [], ""
    k = 0
    while k < len(lines):
        line = lines[k]
        if line.startswith("1 ") and k + 1 < len(lines) and lines[k + 1].startswith("2 "):
            l1, l2 = line, lines[k + 1]
            if len(l1) < 68 or len(l2) < 68:
                raise FormatError(f"TLE line too short for {name or l1[2:7]}: {len(l1)} / {len(l2)} characters")
            epoch = _tle_epoch(l1[18:32])
            sat = {"name": name.lstrip("0 ").strip() if name else "", "norad": int(l1[2:7]),
                   "classification": l1[7], "international_designator": l1[9:17].strip(),
                   "epoch": epoch.strftime("%Y-%m-%dT%H:%M:%S.%fZ"), "epoch_jd": _jd(epoch),
                   "mean_motion_dot": float(l1[33:43]), "mean_motion_ddot": _tle_float(l1[44:52]),
                   "bstar": _tle_float(l1[53:61]), "element_set": int(l1[64:68] or 0),
                   "i_deg": float(l2[8:16]), "raan_deg": float(l2[17:25]), "e": float("0." + l2[26:33].strip()),
                   "argp_deg": float(l2[34:42]), "mean_anomaly_deg": float(l2[43:51]),
                   "mean_motion_rev_day": float(l2[52:63]), "revolution": int(l2[63:68] or 0)}
            sat["checksums_ok"] = (len(l1) >= 69 and len(l2) >= 69 and tle_checksum(l1) == int(l1[68])
                                   and tle_checksum(l2) == int(l2[68]))
            if int(l2[2:7]) != sat["norad"]:
                raise FormatError(f"TLE lines of different satellites ({sat['norad']} / {l2[2:7]})")
            mu = 3.986004418e14
            n = sat["mean_motion_rev_day"] * 2 * math.pi / 86400
            a = (mu / n ** 2) ** (1 / 3)
            sat["a_km"] = a / 1e3
            sat["perigee_altitude_km"] = (a * (1 - sat["e"]) - 6378137.0) / 1e3
            sat["apogee_altitude_km"] = (a * (1 + sat["e"]) - 6378137.0) / 1e3
            sat["period_min"] = 1440 / sat["mean_motion_rev_day"]
            sats.append(sat)
            name = ""
            k += 2
        else:
            name = line[2:] if line.startswith("0 ") else line
            k += 1
    if not sats:
        raise FormatError("no TLE found (two lines starting with '1 ' and '2 ')")
    return sats


def _exp_field(value: float) -> str:
    if value == 0:
        return " 00000-0"
    exponent = math.floor(math.log10(abs(value))) + 1
    mantissa = round(abs(value) / 10 ** exponent * 1e5)
    if mantissa >= 100000:
        mantissa //= 10
        exponent += 1
    return f"{'-' if value < 0 else ' '}{mantissa:05d}{'-' if exponent < 0 else '+'}{abs(exponent)}"


def format_tle(name: str, norad: int, epoch: str, i_deg: float, raan_deg: float, e: float, argp_deg: float,
               mean_anomaly_deg: float, mean_motion_rev_day: float, bstar: float = 0.0, mean_motion_dot: float = 0.0,
               international_designator: str = "", revolution: int = 0, element_set: int = 999) -> str:
    """A 3LE text with checksums (an element set made by the user, e.g. for a planned orbit)."""
    moment = datetime.fromisoformat(str(epoch).replace("Z", "+00:00"))
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    start = datetime(moment.year, 1, 1, tzinfo=timezone.utc)
    day = (moment - start).total_seconds() / 86400 + 1
    if not 0 <= e < 1:
        raise FormatError("eccentricity must be 0..1")
    ndot = f"{mean_motion_dot:.8f}".replace("0.", ".", 1) if mean_motion_dot >= 0 else \
        f"{mean_motion_dot:.8f}".replace("-0.", "-.", 1)
    l1 = (f"1 {int(norad):05d}U {international_designator:<8.8} {moment.year % 100:02d}{day:012.8f} "
          f"{ndot:>10} {_exp_field(0.0)} {_exp_field(bstar)} 0 {int(element_set) % 10000:4d}")
    l2 = (f"2 {int(norad):05d} {i_deg % 180:8.4f} {raan_deg % 360:8.4f} {round(e * 1e7):07d} {argp_deg % 360:8.4f} "
          f"{mean_anomaly_deg % 360:8.4f} {mean_motion_rev_day:11.8f}{int(revolution) % 100000:5d}")
    l1 += str(tle_checksum(l1))
    l2 += str(tle_checksum(l2))
    return f"{name[:24]}\n{l1}\n{l2}\n"


# --------------------------------------------------------------------------- #
# OMM
# --------------------------------------------------------------------------- #

_OMM_KEYS = {"OBJECT_NAME": "name", "NORAD_CAT_ID": "norad", "EPOCH": "epoch", "MEAN_MOTION": "mean_motion_rev_day",
             "ECCENTRICITY": "e", "INCLINATION": "i_deg", "RA_OF_ASC_NODE": "raan_deg",
             "ARG_OF_PERICENTER": "argp_deg", "MEAN_ANOMALY": "mean_anomaly_deg", "BSTAR": "bstar",
             "OBJECT_ID": "international_designator", "MEAN_MOTION_DOT": "mean_motion_dot"}


def parse_omm(text: str) -> list[dict]:
    """OMM messages (KVN, XML, or the JSON list of CelesTrak) as the same dicts as parse_tle."""
    body = str(text or "").strip()
    records: list[dict] = []
    if body.startswith("[") or body.startswith("{"):
        data = json.loads(body)
        records = data if isinstance(data, list) else [data]
    elif body.startswith("<"):
        from engine.formats.common.safety import safe_xml

        root = safe_xml(body)
        current: dict = {}
        for element in root.iter():
            tag = element.tag.split("}")[-1]
            if tag in ("omm", "segment") and current.get("MEAN_MOTION") is not None:
                records.append(current)
                current = {}
            if tag in _OMM_KEYS and element.text:
                current[tag] = element.text.strip()
        if current:
            records.append(current)
    else:
        current = {}
        for line in body.splitlines():
            if "=" not in line or line.strip().startswith("COMMENT"):
                continue
            key, value = (part.strip() for part in line.split("=", 1))
            if key == "CCSDS_OMM_VERS" and current:
                records.append(current)
                current = {}
            current[key] = re.sub(r"\s*\[[^\]]*\]$", "", value)   # the whole value, its [unit] off (review 2026-10-29)
        records += [current] if current else []
    sats = []
    for record in records:
        if record.get("MEAN_MOTION") is None:
            continue
        sat = {}
        for key, name in _OMM_KEYS.items():
            if key in record:
                value = record[key]
                sat[name] = value if name in ("name", "epoch", "international_designator") else float(value)
        sat["norad"] = int(sat.get("norad") or 0)
        sat["epoch_jd"] = _jd(datetime.fromisoformat(str(sat["epoch"]).replace("Z", "") + "+00:00"))
        sat["period_min"] = 1440 / sat["mean_motion_rev_day"]
        sats.append(sat)
    if not sats:
        raise FormatError("no OMM record with MEAN_MOTION found")
    return sats


# --------------------------------------------------------------------------- #
# CCSDS OEM / OPM (KVN)
# --------------------------------------------------------------------------- #

def _kvn_header(kind: str, originator: str) -> list[str]:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    return [f"CCSDS_{kind}_VERS = 2.0", f"CREATION_DATE = {now}", f"ORIGINATOR = {originator}", ""]


def write_oem(states: list[dict], object_name: str = "SATELLITE", object_id: str = "UNKNOWN",
              center: str = "EARTH", frame: str = "EME2000", originator: str = "CarlEgid") -> str:
    """CCSDS OEM 2.0 KVN from [{time (ISO, UTC), r_km [x, y, z], v_km_s [vx, vy, vz]}]."""
    if not states:
        raise FormatError("no states to write")
    lines = _kvn_header("OEM", originator)
    start, stop = states[0]["time"].rstrip("Z"), states[-1]["time"].rstrip("Z")
    lines += ["META_START", f"OBJECT_NAME = {object_name}", f"OBJECT_ID = {object_id}", f"CENTER_NAME = {center}",
              f"REF_FRAME = {frame}", "TIME_SYSTEM = UTC", f"START_TIME = {start}", f"STOP_TIME = {stop}",
              "META_STOP", ""]
    for state in states:
        r, v = state["r_km"], state["v_km_s"]
        lines.append(f"{state['time'].rstrip('Z')} " + " ".join(f"{c:.6f}" for c in r) + " " +
                     " ".join(f"{c:.9f}" for c in v))
    return "\n".join(lines) + "\n"


def parse_oem(text: str) -> dict:
    """Segments of an OEM KVN: metadata and the ephemeris lines (time, position km, velocity km/s)."""
    segments, meta, rows, in_meta = [], {}, [], False
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("COMMENT"):
            continue
        if line == "META_START":
            if rows or meta:
                segments.append({"meta": meta, "states": rows})
            meta, rows, in_meta = {}, [], True
            continue
        if line == "META_STOP":
            in_meta = False
            continue
        if in_meta and "=" in line:
            key, value = (p.strip() for p in line.split("=", 1))
            meta[key] = value
            continue
        if line.startswith("COVARIANCE_START"):
            in_meta = True                    # skip the covariance block
            continue
        if line.startswith("COVARIANCE_STOP"):
            in_meta = False
            continue
        parts = line.split()
        if len(parts) >= 7 and re.match(r"\d{4}-", parts[0]):
            values = [float(p) for p in parts[1:7]]
            rows.append({"time": parts[0], "r_km": values[:3], "v_km_s": values[3:6]})
    if rows or meta:
        segments.append({"meta": meta, "states": rows})
    if not any(s["states"] for s in segments):
        raise FormatError("no ephemeris lines found in this OEM")
    return {"segments": segments, "states": sum(len(s["states"]) for s in segments)}


def write_opm(time: str, r_km: list, v_km_s: list, object_name: str = "SATELLITE", object_id: str = "UNKNOWN",
              center: str = "EARTH", frame: str = "EME2000", elements: dict | None = None, mass_kg: float | None = None,
              originator: str = "CarlEgid") -> str:
    """CCSDS OPM 2.0 KVN: the state vector, optional osculating Keplerian elements and spacecraft mass."""
    lines = _kvn_header("OPM", originator)
    lines += [f"OBJECT_NAME = {object_name}", f"OBJECT_ID = {object_id}", f"CENTER_NAME = {center}",
              f"REF_FRAME = {frame}", "TIME_SYSTEM = UTC", "", f"EPOCH = {str(time).rstrip('Z')}"]
    for axis, value in zip("XYZ", r_km):
        lines.append(f"{axis} = {float(value):.6f} [km]")
    for axis, value in zip("XYZ", v_km_s):
        lines.append(f"{axis}_DOT = {float(value):.9f} [km/s]")
    if elements:
        lines += ["", f"SEMI_MAJOR_AXIS = {elements['a_km']:.6f} [km]", f"ECCENTRICITY = {elements['e']:.9f}",
                  f"INCLINATION = {elements['i_deg']:.6f} [deg]", f"RA_OF_ASC_NODE = {elements['raan_deg']:.6f} [deg]",
                  f"ARG_OF_PERICENTER = {elements['argp_deg']:.6f} [deg]",
                  f"TRUE_ANOMALY = {elements['nu_deg']:.6f} [deg]", "GM = 398600.4418 [km**3/s**2]"]
    if mass_kg is not None:
        lines += ["", f"MASS = {float(mass_kg):.3f} [kg]"]
    return "\n".join(lines) + "\n"


def parse_opm(text: str) -> dict:
    values: dict[str, str] = {}
    for raw in str(text or "").splitlines():
        if "=" in raw and not raw.strip().startswith("COMMENT"):
            key, value = (p.strip() for p in raw.split("=", 1))
            values[key] = re.sub(r"\s*\[.*\]$", "", value)
    try:
        r = [float(values[k]) for k in ("X", "Y", "Z")]
        v = [float(values[k]) for k in ("X_DOT", "Y_DOT", "Z_DOT")]
    except KeyError as exc:
        raise FormatError(f"OPM without the state vector ({exc.args[0]} missing)") from None
    data = {"object_name": values.get("OBJECT_NAME", ""), "center": values.get("CENTER_NAME", ""),
            "frame": values.get("REF_FRAME", ""), "epoch": values.get("EPOCH", ""), "r_km": r, "v_km_s": v}
    if "SEMI_MAJOR_AXIS" in values:
        data["elements"] = {k.lower(): float(values[k]) for k in ("SEMI_MAJOR_AXIS", "ECCENTRICITY", "INCLINATION",
                                                                   "RA_OF_ASC_NODE", "ARG_OF_PERICENTER")
                            if k in values}
    if "MASS" in values:
        data["mass_kg"] = float(values["MASS"])
    return data
