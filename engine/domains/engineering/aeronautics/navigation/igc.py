"""IGC flight records: header, fixes, duration, heights, climb rates, distances."""

from __future__ import annotations

import re

from engine.domains.engineering.aeronautics import AeroError


# --------------------------------------------------------------------------- #
# IGC
# --------------------------------------------------------------------------- #

def _igc_coordinate(text: str, degrees: int) -> float:
    value = int(text[:degrees]) + int(text[degrees:-1]) / 60000
    return -value if text[-1] in "SW" else value


def read_igc(text: str) -> dict:
    from engine.domains.humanities.geography.coords import great_circle_m

    header: dict[str, str] = {}
    fixes: list[dict] = []
    has_g = False
    date = None
    for line in str(text).splitlines():
        line = line.strip()
        if not line:
            continue
        kind = line[0]
        if kind == "A":
            header["logger"] = line[1:]
        elif kind == "H":
            match = re.match(r"H[FOP]([A-Z]{3})([^:]*):?(.*)", line)
            if match:
                code, label, value = match.groups()
                if code == "DTE":
                    digits = re.search(r"(\d{6})", line[5:])
                    if digits:
                        d = digits.group(1)
                        date = f"20{d[4:6]}-{d[2:4]}-{d[0:2]}"
                        header["date"] = date
                else:
                    header[{"PLT": "pilot", "GTY": "glider_type", "GID": "glider_id", "CID": "competition_id",
                            "CCL": "class", "SIT": "site", "FTY": "logger_type"}.get(code, code.lower())] = \
                        (value or label).strip()
        elif kind == "B" and len(line) >= 35:
            try:
                seconds = int(line[1:3]) * 3600 + int(line[3:5]) * 60 + int(line[5:7])
                lat = _igc_coordinate(line[7:15], 2)
                lon = _igc_coordinate(line[15:24], 3)
                valid = line[24] == "A"
                pressure_alt = int(line[25:30])
                gnss_alt = int(line[30:35])
            except ValueError:
                continue
            fixes.append({"t": seconds, "lat": lat, "lon": lon, "valid": valid, "pressure_alt": pressure_alt,
                          "gnss_alt": gnss_alt})
        elif kind == "G":
            has_g = True
    if len(fixes) < 2:
        raise AeroError("not an IGC flight: fewer than two B (fix) records")
    for a, b in zip(fixes, fixes[1:]):                           # flights over midnight UTC
        if b["t"] < a["t"] - 43200:
            b["t"] += 86400
    duration = fixes[-1]["t"] - fixes[0]["t"]
    use_gnss = all(f["pressure_alt"] == 0 for f in fixes)
    alt_key = "gnss_alt" if use_gnss else "pressure_alt"
    alts = [f[alt_key] for f in fixes]
    distance = sum(great_circle_m(a["lat"], a["lon"], b["lat"], b["lon"]) for a, b in zip(fixes, fixes[1:]))
    straight = great_circle_m(fixes[0]["lat"], fixes[0]["lon"], fixes[-1]["lat"], fixes[-1]["lon"])
    farthest = max(great_circle_m(fixes[0]["lat"], fixes[0]["lon"], f["lat"], f["lon"]) for f in fixes)
    # climb rates over windows of at least 20 s (the latest fix 20 s or more before each fix, within 2 minutes)
    rates = []
    j = 0
    for fix in fixes:
        while j + 1 < len(fixes) and fixes[j + 1]["t"] <= fix["t"] - 20:
            j += 1
        dt = fix["t"] - fixes[j]["t"]
        if 20 <= dt <= 120:
            rates.append((fix[alt_key] - fixes[j][alt_key]) / dt)
    climbs = [r for r in rates if r > 0.5]
    out = {"header": header, "fixes": len(fixes), "invalid_fixes": sum(not f["valid"] for f in fixes),
           "start_utc": _clock(fixes[0]["t"]), "end_utc": _clock(fixes[-1]["t"]), "duration_min": duration / 60,
           "altitude_source": "GNSS" if use_gnss else "pressure (ISA 1013.25 hPa)",
           "max_altitude_m": max(alts), "min_altitude_m": min(alts), "start_altitude_m": alts[0],
           "altitude_gain_m": max(alts) - alts[0], "track_distance_km": distance / 1e3,
           "start_to_finish_km": straight / 1e3, "max_distance_from_start_km": farthest / 1e3,
           "max_climb_rate_20s_m_s": max(rates) if rates else None,
           "max_sink_rate_20s_m_s": min(rates) if rates else None,
           "mean_climb_in_lift_m_s": sum(climbs) / len(climbs) if climbs else None,
           "security_record": "present (validate with the logger maker's VALI program)" if has_g else "absent",
           "_fixes": fixes}
    if duration > 0:
        out["average_ground_speed_km_h"] = distance / duration * 3.6
    return out


def _clock(seconds: int) -> str:
    seconds %= 86400
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"
