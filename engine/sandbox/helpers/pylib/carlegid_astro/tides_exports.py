"""
carlegid_astro tides (harmonic prediction from constituents) and exports (iCalendar, Stellarium scripts).
"""

from __future__ import annotations

import datetime as dt
import zlib

import numpy as np

from carlegid_astro.core import AstroError, Place, iso_local, note, parse_time

# --------------------------------------------------------------------------- #
# Tides (harmonic prediction)
# --------------------------------------------------------------------------- #

# Doodson numbers (tau, s, h, p, N', p1) and phase offsets (deg) of the main constituents
CONSTITUENTS = {
    "M2": ((2, 0, 0, 0, 0, 0), 0), "S2": ((2, 2, -2, 0, 0, 0), 0), "N2": ((2, -1, 0, 1, 0, 0), 0),
    "K2": ((2, 2, 0, 0, 0, 0), 0), "2N2": ((2, -2, 0, 2, 0, 0), 0), "NU2": ((2, -1, 2, -1, 0, 0), 0),
    "L2": ((2, 1, 0, -1, 0, 0), 180), "T2": ((2, 2, -3, 0, 0, 1), 0), "MU2": ((2, -2, 2, 0, 0, 0), 0),
    "K1": ((1, 1, 0, 0, 0, 0), 90), "O1": ((1, -1, 0, 0, 0, 0), -90), "P1": ((1, 1, -2, 0, 0, 0), -90),
    "Q1": ((1, -2, 0, 1, 0, 0), -90), "J1": ((1, 2, 0, -1, 0, 0), 90), "M4": ((4, 0, 0, 0, 0, 0), 0),
    "MS4": ((4, 2, -2, 0, 0, 0), 0), "MN4": ((4, -1, 0, 1, 0, 0), 0), "M6": ((6, 0, 0, 0, 0, 0), 0),
    "MF": ((0, 2, 0, 0, 0, 0), 0), "MM": ((0, 1, 0, -1, 0, 0), 0), "SA": ((0, 0, 1, 0, 0, 0), 0),
    "SSA": ((0, 0, 2, 0, 0, 0), 0),
}


def _astro_arguments(hours_from_j2000: np.ndarray):
    """Mean longitudes (deg) of the Moon s, Sun h, lunar perigee p, node N, solar perigee p1; tau (lunar time)."""
    T = hours_from_j2000 / (24 * 36525)
    s = 218.3164477 + 481267.88123421 * T
    h = 280.46646 + 36000.76983 * T
    p = 83.3532465 + 4069.0137287 * T
    n = 125.04452 - 1934.136261 * T
    p1 = 282.93735 + 1.71946 * T
    ut_hours = (hours_from_j2000 + 12.0) % 24.0                # J2000 = 12h UT
    tau = 15.0 * ut_hours + h - s
    return tau, s, h, p, n, p1


def _nodal(name: str, n_deg: np.ndarray):
    """Nodal factor f and correction u (deg) of a constituent (Schureman / Doodson approximations)."""
    N = np.radians(n_deg)
    f_m2 = 1.0004 - 0.0373 * np.cos(N) + 0.0002 * np.cos(2 * N)
    u_m2 = -2.14 * np.sin(N)
    if name in ("M2", "N2", "2N2", "NU2", "MU2", "L2"):
        return f_m2, u_m2
    if name in ("S2", "P1", "T2", "SA", "SSA"):
        return np.ones_like(N), np.zeros_like(N)
    if name == "K1":
        return (1.0060 + 0.1150 * np.cos(N) - 0.0088 * np.cos(2 * N) + 0.0006 * np.cos(3 * N),
                -8.86 * np.sin(N) + 0.68 * np.sin(2 * N) - 0.07 * np.sin(3 * N))
    if name in ("O1", "Q1"):
        return (1.0089 + 0.1871 * np.cos(N) - 0.0147 * np.cos(2 * N) + 0.0014 * np.cos(3 * N),
                10.80 * np.sin(N) - 1.34 * np.sin(2 * N) + 0.19 * np.sin(3 * N))
    if name == "J1":
        return 1.0129 + 0.1676 * np.cos(N) - 0.0170 * np.cos(2 * N), -12.94 * np.sin(N) + 1.34 * np.sin(2 * N)
    if name == "K2":
        return (1.0241 + 0.2863 * np.cos(N) + 0.0083 * np.cos(2 * N) - 0.0015 * np.cos(3 * N),
                -17.74 * np.sin(N) + 0.68 * np.sin(2 * N) - 0.04 * np.sin(3 * N))
    if name in ("M4", "MN4"):
        return f_m2 ** 2, 2 * u_m2
    if name == "MS4":
        return f_m2, u_m2
    if name == "M6":
        return f_m2 ** 3, 3 * u_m2
    if name == "MF":
        return 1.043 + 0.414 * np.cos(N), -23.74 * np.sin(N) + 2.68 * np.sin(2 * N) - 0.38 * np.sin(3 * N)
    if name == "MM":
        return 1.000 - 0.130 * np.cos(N), np.zeros_like(N)
    return np.ones_like(N), np.zeros_like(N)


def constituent_speed(name: str) -> float:
    """Angular speed (deg / hour) from the Doodson numbers: a check of the tables."""
    numbers, _ = CONSTITUENTS[name]
    rates = np.array([0.0, 481267.88123421, 36000.76983, 4069.0137287, 1934.136261, 1.71946]) / (24 * 36525)
    rates[0] = 15.0 + rates[2] - rates[1]
    return float(np.dot(numbers, rates))


def tide_prediction(constituents: list[dict], start, hours: float = 48.0, step_minutes: float = 10.0,
                    datum_offset: float = 0.0, zone: str = "") -> dict:
    """
    Harmonic tide prediction: h(t) = Z0 + sum f H cos(V0 + u - G) with Greenwich phase lags G (e.g. NOAA phase_GMT)
    and amplitudes H (any length unit). Returns the series and the high / low waters.
    """
    import astropy.units as u

    t0 = parse_time(start, zone)
    count = int(min(max(hours, 1.0), 24 * 62) * 60 / step_minutes) + 1
    t = t0 + np.arange(count) * step_minutes * u.min
    hours_j2000 = (t.utc.jd - 2451545.0) * 24.0
    tau, s, h, p, n, p1 = _astro_arguments(hours_j2000)
    args = np.vstack([tau, s, h, p, -n, p1])
    level = np.full(count, float(datum_offset))
    used, skipped = [], []
    for item in constituents:
        name = str(item.get("name") or "").upper()
        if name not in CONSTITUENTS:
            skipped.append(name)
            continue
        numbers, offset = CONSTITUENTS[name]
        V = np.dot(np.array(numbers, dtype=float), args) + offset
        f, uu = _nodal(name, n)
        level += f * float(item["amplitude"]) * np.cos(np.radians(V + uu - float(item.get("phase", item.get("phase_GMT", 0))) ))
        used.append(name)
    if not used:
        raise AstroError("no known constituent (M2, S2, N2, K2, K1, O1, P1, Q1, M4...) with amplitude and phase")
    extremes = []
    for k in range(1, count - 1):
        if level[k] > level[k - 1] and level[k] >= level[k + 1]:
            extremes.append({"event": "high water", "time": iso_local(t[k], zone, False), "level": round(float(level[k]), 3)})
        elif level[k] < level[k - 1] and level[k] <= level[k + 1]:
            extremes.append({"event": "low water", "time": iso_local(t[k], zone, False), "level": round(float(level[k]), 3)})
    note("tides: harmonic method with Doodson arguments and Schureman nodal corrections; the constituents given are "
         "the only ones used (weather surges, seiches and shallow-water effects not included)")
    return {"constituents_used": used, "constituents_unknown": skipped, "extremes": extremes,
            "series": [(iso_local(t[k], zone, False), round(float(level[k]), 3)) for k in range(0, count, max(1, count // 300))],
            "_times": t, "_level": level}


# --------------------------------------------------------------------------- #
# Exports: iCalendar, CSV, Stellarium
# --------------------------------------------------------------------------- #

def _ics_escape(text: str) -> str:
    return str(text).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> str:
    out, data = [], line.encode("utf-8")
    while len(data) > 75:
        cut = 75 if not out else 74
        while cut > 0 and (data[cut] & 0xC0) == 0x80:
            cut -= 1
        out.append(data[:cut].decode("utf-8"))
        data = data[cut:]
    out.append(data.decode("utf-8"))
    return "\r\n ".join(out)


def ics(events: list[dict], calendar_name: str = "CarlEgid astronomy") -> str:
    """
    An iCalendar (RFC 5545) text: events = [{"title", "start" (ISO UTC), "end" (optional), "description",
    "location"}]. Times in UTC; a 15-minute event when no end is given.
    """
    stamp_now = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//CarlEgid//Astronomy//EN", "CALSCALE:GREGORIAN",
             f"X-WR-CALNAME:{_ics_escape(calendar_name)}"]
    for k, event in enumerate(events):
        start = dt.datetime.fromisoformat(str(event["start"]).replace("Z", "+00:00")).astimezone(dt.timezone.utc)
        end = dt.datetime.fromisoformat(str(event["end"]).replace("Z", "+00:00")).astimezone(dt.timezone.utc) \
            if event.get("end") else start + dt.timedelta(minutes=15)
        # stable across runs (hash() of a str changes per process): importing the file again updates, not duplicates
        uid = f"{start.strftime('%Y%m%dT%H%M%S')}-{k}-{zlib.crc32(str(event.get('title', '')).encode()):08x}@carlegid"
        lines += ["BEGIN:VEVENT", f"UID:{uid}", f"DTSTAMP:{stamp_now}",
                  f"DTSTART:{start.strftime('%Y%m%dT%H%M%SZ')}", f"DTEND:{end.strftime('%Y%m%dT%H%M%SZ')}",
                  _fold(f"SUMMARY:{_ics_escape(event.get('title', 'Astronomical event'))}")]
        if event.get("description"):
            lines.append(_fold(f"DESCRIPTION:{_ics_escape(event['description'])}"))
        if event.get("location"):
            lines.append(_fold(f"LOCATION:{_ics_escape(event['location'])}"))
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def stellarium_script(place: Place | None, time_value, target: str = "", fov: float = 60.0) -> str:
    """A Stellarium script (.ssc) that sets the place and the time and points at an object."""
    t = parse_time(time_value, place.timezone if place else "")
    lines = ["// Stellarium script written by CarlEgid", "core.clear(\"natural\");"]
    if place is not None:
        lines.append(f'core.setObserverLocation({place.longitude}, {place.latitude}, {place.elevation}, 1, '
                     f'"{(place.name or "CarlEgid place").replace(chr(34), "")}", "Earth");')
    lines.append(f'core.setDate("{t.utc.isot[:19]}", "utc");')
    if target:
        lines += [f'core.selectObjectByName("{target.replace(chr(34), "")}", true);', "StelMovementMgr.setFlagTracking(true);"]
    lines += [f"StelMovementMgr.zoomTo({float(fov)}, 1);", "core.wait(1);"]
    return "\n".join(lines) + "\n"
