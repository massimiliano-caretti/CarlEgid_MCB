"""
carlegid_astro practical observing: sundial design (and its SVG), tonight's sky for a place, satellite passes from
TLEs (sgp4).
"""

from __future__ import annotations

import math

import carlegid_astro_stars as catalogue
import numpy as np

from carlegid_astro.bodies import moon_info, planet_magnitude
from carlegid_astro.core import (
    EARTH_RADIUS_KM,
    PLANETS,
    AstroError,
    Place,
    _times,
    compass,
    iso_local,
    local_day,
    note,
    parse_time,
    stamp,
)
from carlegid_astro.sky import _altitudes, altaz, skycoord_of, star_table
from carlegid_astro.sun import _clean, rise_set

# --------------------------------------------------------------------------- #
# Sundials
# --------------------------------------------------------------------------- #

def sundial(latitude: float, longitude: float, kind: str = "horizontal", wall_azimuth: float = 180.0,
            zone_meridian: float | None = None, hours: tuple[int, int] = (6, 18), gnomon_height: float = 1.0) -> dict:
    """
    Hour lines of a sundial (horizontal, vertical facing any azimuth, equatorial, polar) for a place, by vector
    geometry: the shadow of a polar style for the hour angle H lies in the plane through the Earth's axis and the Sun;
    its line on the dial is that plane cut by the dial's plane. zone_meridian (deg, e.g. 15 for CET) adds the longitude
    correction so the lines show zone mean time (then add the equation of time: table included).
    Angles are measured on the dial from the noon line (12 h local apparent time), positive towards the afternoon.
    """
    phi = math.radians(latitude)
    kind = kind.lower()
    # Local frame: x east, y north, z up. The polar axis points to the celestial pole of the hemisphere.
    pole = np.array([0.0, math.cos(phi), math.sin(phi)])
    if kind == "horizontal":
        normal, up_on_dial = np.array([0.0, 0.0, 1.0]), np.array([0.0, 1.0, 0.0])
    elif kind == "vertical":
        a = math.radians(wall_azimuth)
        normal = np.array([math.sin(a), math.cos(a), 0.0])         # the wall faces this azimuth
        up_on_dial = np.array([0.0, 0.0, 1.0])
    elif kind == "equatorial":
        normal, up_on_dial = pole.copy(), np.cross(np.array([1.0, 0.0, 0.0]), pole)
    elif kind == "polar":
        normal = np.cross(np.array([1.0, 0.0, 0.0]), pole)
        up_on_dial = pole.copy()
    else:
        raise AstroError("kind: horizontal, vertical (with wall_azimuth: 180 = facing south), equatorial, polar")
    right = np.cross(up_on_dial, normal)
    right /= np.linalg.norm(right)
    correction = 0.0 if zone_meridian is None else (zone_meridian - longitude)    # degrees of hour angle
    style_angle = math.degrees(math.asin(abs(float(np.dot(pole, normal)))))
    def shadow(ha_deg: float):
        """Direction of the style's shadow on the dial for the hour angle (None: Sun behind / along the style)."""
        ha = math.radians(ha_deg)
        # Sun on the celestial equator at hour angle ha, local frame (x east, y north, z up)
        sun = np.array([-math.sin(ha), -math.cos(ha) * math.sin(phi), math.cos(ha) * math.cos(phi)])
        if float(np.dot(sun, normal)) <= 1e-6:
            return None, "Sun behind the dial"
        direction = np.cross(normal, np.cross(pole, sun))
        norm = np.linalg.norm(direction)
        if norm < 1e-9:
            return None, "parallel to the style"
        direction /= norm
        sun_on_dial = sun - np.dot(sun, normal) * normal
        if float(np.dot(direction, sun_on_dial)) > 0:              # the shadow points away from the Sun
            direction = -direction
        return direction, ""

    noon, why = shadow(0.0)
    if noon is None:
        raise AstroError(f"this dial never sees the Sun at noon ({why}): check the wall azimuth")
    lines = []
    for hour in range(hours[0], hours[1] + 1):
        for minute in (0, 30):
            if hour == hours[1] and minute:
                continue
            direction, why = shadow(15 * (hour + minute / 60 - 12) - correction)
            label = f"{hour:02d}:{minute:02d}"
            if direction is None:
                lines.append({"time": label, "angle_deg": None, "note": why})
                continue
            angle = math.degrees(math.atan2(float(np.dot(direction, right)), float(np.dot(direction, noon))))
            lines.append({"time": label, "angle_deg": round(angle, 3)})
    out = {"kind": kind, "latitude": latitude, "longitude": longitude, "wall_azimuth": wall_azimuth if kind == "vertical" else None,
           "style_angle_deg": round(style_angle, 3), "longitude_correction_minutes": round(correction * 4, 2),
           "hour_lines": lines, "gnomon": f"a polar style parallel to the Earth's axis, at {round(style_angle, 2)}° to "
                                          "the dial plane, pointing to the celestial pole",
           "equation_of_time": "add the equation of time (table) to read clock time: clock = dial - EoT",
           "reading": "angles from the noon line, positive towards the afternoon side (seen facing the dial)"}
    if kind == "horizontal":
        out["formula_check"] = "tan(angle) = sin(latitude) · tan(hour angle)"
    elif kind == "vertical" and abs(((wall_azimuth - (180 if latitude >= 0 else 0)) + 180) % 360 - 180) < 1e-9:
        out["formula_check"] = "tan(angle) = cos(latitude) · tan(hour angle)"
    out["gnomon_height"] = gnomon_height
    return out


def sundial_svg(design: dict, size: int = 800) -> str:
    """An SVG drawing of the hour lines (to print and transfer to the dial plate)."""
    cx, cy = size / 2, size * 0.85 if design["kind"] in ("horizontal",) else size * 0.15
    flip = -1 if design["kind"] in ("horizontal",) else 1
    radius = size * 0.75
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 {size} {size}">',
             '<rect width="100%" height="100%" fill="white"/>',
             f'<text x="{size / 2}" y="24" text-anchor="middle" font-family="sans-serif" font-size="16">'
             f'{design["kind"].title()} sundial — latitude {design["latitude"]}°, longitude {design["longitude"]}°'
             f'{"" if design.get("wall_azimuth") is None else ", wall azimuth " + str(design["wall_azimuth"]) + "°"}</text>']
    for line in design["hour_lines"]:
        angle = line.get("angle_deg")
        if angle is None or abs(angle) > 89.5:
            continue
        theta = math.radians(angle)
        x2 = cx + radius * math.sin(theta)
        y2 = cy + flip * radius * math.cos(theta)
        full = line["time"].endswith(":00")
        parts.append(f'<line x1="{cx:.1f}" y1="{cy:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" stroke="black" '
                     f'stroke-width="{2 if full else 0.7}"/>')
        if full:
            parts.append(f'<text x="{x2:.1f}" y="{y2 + (12 if flip > 0 else -4):.1f}" font-family="sans-serif" '
                         f'font-size="14" text-anchor="middle">{int(line["time"][:2])}</text>')
    parts.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="5" fill="black"/>')
    parts.append(f'<text x="{size / 2}" y="{size - 8}" text-anchor="middle" font-family="sans-serif" font-size="12">'
                 f'Style angle {design["style_angle_deg"]}°; longitude correction {design["longitude_correction_minutes"]} min '
                 '(CarlEgid, computed)</text>')
    parts.append("</svg>")
    return "\n".join(parts)


# --------------------------------------------------------------------------- #
# Tonight
# --------------------------------------------------------------------------- #

def tonight(place: Place, date_text: str = "", min_altitude: float = 15.0, magnitude_limit: float = 2.5) -> dict:
    """
    What can be seen in the night starting on a date: darkness window (astronomical twilight), the Moon (phase, rise /
    set, how much it brightens the sky), the planets above min_altitude in the dark with their best time and
    brightness, the bright stars and deep-sky objects high in the middle of the night.
    """
    import astropy.units as u
    from astropy.coordinates import SkyCoord

    start, _ = local_day(date_text, place)
    noon = start + 12 * u.hour
    end = noon + 24 * u.hour
    sun_events = rise_set("sun", place, noon, end)
    dark = rise_set("sun", place, noon, end, -18.0)
    nautical = rise_set("sun", place, noon, end, -12.0)
    dusk = next((e for e in dark if e["event"] == "set"), None)
    dawn = next((e for e in dark if e["event"] == "rise"), None)
    window = (dusk["_t"], dawn["_t"]) if dusk and dawn else None
    if window is None:
        n_dusk = next((e for e in nautical if e["event"] == "set"), None)
        n_dawn = next((e for e in nautical if e["event"] == "rise"), None)
        if n_dusk and n_dawn:
            window = (n_dusk["_t"], n_dawn["_t"])
            note("no astronomical darkness tonight at this latitude: the nautical-twilight night is used")
    if window is None:
        sunset = next((e for e in sun_events if e["event"] == "set"), None)
        sunrise = next((e for e in sun_events if e["event"] == "rise"), None)
        if not (sunset and sunrise):
            raise AstroError("no night at this place on this date (midnight sun or polar night with no darkness)")
        window = (sunset["_t"], sunrise["_t"])
        note("the Sun does not go below -12°: the sky never gets really dark tonight")
    t_dark0, t_dark1 = window
    middle = t_dark0 + (t_dark1 - t_dark0) * 0.5
    grid = _times(t_dark0, t_dark1, 15.0)
    out = {"place": place.describe(), "night_of": iso_local(start, place.timezone)[:10],
           "sunset": _clean([e for e in sun_events if e["event"] == "set"][:1]),
           "darkness": {"begins": stamp(t_dark0, place), "ends": stamp(t_dark1, place),
                        "hours": round((t_dark1 - t_dark0).to_value(u.hour), 2)},
           "sunrise": _clean([e for e in sun_events if e["event"] == "rise"][:1])}
    moon = moon_info(middle, place)
    moon_alt = _altitudes("moon", grid, place)
    moon_up = float(np.mean(moon_alt > 0)) * 100
    out["moon"] = {"phase": moon["phase"], "illuminated_percent": moon["illuminated_percent"],
                   "up_during_darkness_percent": round(moon_up, 0),
                   "rise_set": _clean(rise_set("moon", place, noon, end)),
                   "advice": ("moonless dark sky: good for faint objects" if moon["illuminated_percent"] < 25 or moon_up < 20
                              else "bright Moon up for much of the night: planets, the Moon itself and double stars "
                                   "are best; faint galaxies and nebulae are washed out")}
    planets = []
    for name in PLANETS:
        alt = _altitudes(name, grid, place)
        best = int(np.argmax(alt))
        if alt[best] < min_altitude:
            continue
        mag = planet_magnitude(name, grid[best])
        az = float(altaz(skycoord_of(name, grid[best], place), grid[best], place).az.deg)
        visible = grid[alt >= min_altitude]
        planets.append({"planet": name.title(), "magnitude": round(mag, 1) if mag is not None else None,
                        "best_time": stamp(grid[best], place), "altitude_at_best": round(float(alt[best]), 1),
                        "direction_at_best": compass(az),
                        "visible_from": stamp(visible[0], place), "visible_until": stamp(visible[-1], place)})
    for name in ("mercury", "venus"):                     # often visible only in twilight
        if any(p["planet"].lower() == name for p in planets):
            continue
        for label, t_ref in (("evening", t_dark0 - 45 * u.min), ("morning", t_dark1 + 45 * u.min)):
            h = altaz(skycoord_of(name, t_ref, place), t_ref, place)
            if float(h.alt.deg) > 5:
                planets.append({"planet": name.title(), "twilight": label,
                                "magnitude": round(planet_magnitude(name, t_ref), 1),
                                "altitude": round(float(h.alt.deg), 1), "direction": compass(float(h.az.deg)),
                                "time": stamp(t_ref, place)})
    out["planets"] = sorted(planets, key=lambda p: p.get("magnitude") or 0)
    table = [row for row in star_table() if row["mag"] <= magnitude_limit or row["kind"] != "star"]
    coords = SkyCoord([r["ra"] for r in table] * u.deg, [r["dec"] for r in table] * u.deg, frame="icrs")
    h = altaz(coords, middle, place)
    high = []
    for row, alt, az in zip(table, h.alt.deg, h.az.deg):
        if alt >= max(min_altitude, 20.0) and (row["kind"] == "star" or row["mag"] <= 7):
            high.append({"name": row["name"], "kind": row["kind"], "constellation": catalogue.CONSTELLATIONS.get(
                row["constellation"], row["constellation"]), "magnitude": row["mag"], "altitude": round(float(alt), 0),
                "direction": compass(float(az)), "notes": row["notes"]})
    out["stars_high_at_midnight"] = sorted([s for s in high if s["kind"] == "star"], key=lambda s: s["magnitude"])[:15]
    out["deep_sky_high_at_midnight"] = sorted([s for s in high if s["kind"] != "star"], key=lambda s: s["magnitude"])
    out["constellations_high"] = sorted({s["constellation"] for s in high})
    out["middle_of_night"] = stamp(middle, place)
    note("visibility: altitude above the sea horizon; local obstacles, light pollution and weather not included "
         "(use a weather forecast for the clouds)")
    return out


# --------------------------------------------------------------------------- #
# Satellites (sgp4)
# --------------------------------------------------------------------------- #

def parse_tle(text: str) -> list[tuple[str, str, str]]:
    """(name, line1, line2) of every element set in a TLE / 3LE text."""
    lines = [line.rstrip() for line in str(text).splitlines() if line.strip()]
    out = []
    k = 0
    while k < len(lines):
        if lines[k].startswith("1 ") and k + 1 < len(lines) and lines[k + 1].startswith("2 "):
            name = lines[k - 1].strip() if k > 0 and not lines[k - 1].startswith(("1 ", "2 ")) else lines[k][2:7].strip()
            out.append((name.lstrip("0 ").strip() or name, lines[k], lines[k + 1]))
            k += 2
        else:
            k += 1
    if not out:
        raise AstroError("no two-line element set found (lines starting with '1 ' and '2 ')")
    return out


def satellite_passes(tle_text: str, place: Place, start, days: float = 3.0, min_altitude: float = 10.0,
                     visible_only: bool = False) -> dict:
    """Passes of a satellite (SGP4 propagation of its TLE) over a place: rise, culmination, set, visibility."""
    try:
        from sgp4.api import Satrec
    except ImportError:
        raise AstroError("sgp4 is not installed in this Python environment") from None
    import astropy.units as u
    from astropy.coordinates import GCRS, ITRS, TEME, AltAz, CartesianDifferential, CartesianRepresentation, get_sun

    name, line1, line2 = parse_tle(tle_text)[0]
    satellite = Satrec.twoline2rv(line1, line2)
    t0 = parse_time(start, place.timezone)
    days = min(max(float(days), 0.1), 10.0)
    times = _times(t0, t0 + days * u.day, 0.5)

    def state(ts):
        error, r, v = satellite.sgp4_array(np.atleast_1d(ts.jd1), np.atleast_1d(ts.jd2))
        teme = TEME(CartesianRepresentation(np.asarray(r).T * u.km,
                                            differentials=CartesianDifferential(np.asarray(v).T * u.km / u.s)),
                    obstime=ts)
        itrs = teme.transform_to(ITRS(obstime=ts))
        topo = itrs.cartesian.without_differentials() - place.location.get_itrs(ts).cartesian
        horizontal = ITRS(topo, obstime=ts, location=place.location).transform_to(AltAz(obstime=ts, location=place.location))
        gcrs = teme.transform_to(GCRS(obstime=ts)).cartesian.xyz.to_value(u.km).T
        return np.atleast_1d(error), horizontal, np.atleast_2d(gcrs)

    errors, horizontal, gcrs = state(times)
    alt = np.where(errors == 0, horizontal.alt.deg, -90.0)
    epoch_age = float((t0.jd - (satellite.jdsatepoch + satellite.jdsatepochF)))
    passes = []
    above = alt >= min_altitude
    k = 0
    while k < len(times):
        if not above[k]:
            k += 1
            continue
        j = k
        while j + 1 < len(times) and above[j + 1]:
            j += 1
        segment = times[k:j + 1]
        fine = _times(segment[0] - 30 * u.s, segment[-1] + 30 * u.s, 1 / 6)
        f_err, f_h, f_gcrs = state(fine)
        f_alt = np.where(f_err == 0, f_h.alt.deg, -90.0)
        ok = np.nonzero(f_alt >= min_altitude)[0]
        if ok.size:
            first, last, best = ok[0], ok[-1], int(np.argmax(f_alt))
            sun = get_sun(fine).cartesian.xyz.to_value(u.km).T
            sun_unit = sun / np.linalg.norm(sun, axis=1)[:, None]
            along = np.sum(f_gcrs * sun_unit, axis=1)
            perpendicular = np.linalg.norm(f_gcrs - along[:, None] * sun_unit, axis=1)
            sunlit = ~((along < 0) & (perpendicular < EARTH_RADIUS_KM))
            sun_alt = altaz(get_sun(fine[best]), fine[best], place).alt.deg
            lit = sunlit[first:last + 1]
            visible = bool(np.any(lit)) and float(sun_alt) < -6
            entry = {"rise": {**stamp(fine[first], place), "azimuth": round(float(f_h.az.deg[first]), 0),
                              "direction": compass(float(f_h.az.deg[first]))},
                     "culmination": {**stamp(fine[best], place), "altitude": round(float(f_alt[best]), 1),
                                     "azimuth": round(float(f_h.az.deg[best]), 0),
                                     "direction": compass(float(f_h.az.deg[best]))},
                     "set": {**stamp(fine[last], place), "azimuth": round(float(f_h.az.deg[last]), 0),
                             "direction": compass(float(f_h.az.deg[last]))},
                     "sunlit_percent": round(float(np.mean(lit)) * 100, 0), "observer_sun_altitude": round(float(sun_alt), 1),
                     "visible_to_the_eye": visible}
            if visible or not visible_only:
                passes.append(entry)
        k = j + 1
    note("satellite passes: SGP4 with the given TLE (accuracy degrades by ~1-3 km per day from the TLE epoch: use "
         "elements less than a few days old); visibility = satellite in sunlight (cylindrical Earth shadow) and the "
         "observer's Sun below -6°")
    return {"satellite": name, "tle_epoch_age_days": round(epoch_age, 2), "place": place.describe(),
            "minimum_altitude": min_altitude, "passes": passes,
            "warning": "the TLE is more than 7 days old: times may be off by minutes" if abs(epoch_age) > 7 else ""}
