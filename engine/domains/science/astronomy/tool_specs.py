"""
Schemas of the Astronomy tools (engine/domains/science/astronomy/tools.py): the observer's place shared by most of
them, and the operation catalogues of astro_compute and astro_export (engine/tools/framework/operations.py), read by
the strict argument check and by find_tools. The helper engine/sandbox/helpers/astronomy_engine.py reads the keys of
`args` it knows and ignores the others, so the schemas stay open. Defaults are the values the helper uses; a value
the helper takes with `or` (0 or "" counts as unset) is said so where it matters.
"""

from __future__ import annotations

from engine.domains.framework.compute_catalogue import CATALOGUE, CATALOGUE_SPEC
from engine.domains.framework.operation_specs import obj
from engine.tools.framework.operations import OperationSpec


def num(description: str, **extra) -> dict:
    return {"type": "number", "description": description, **extra}


def integer(description: str, **extra) -> dict:
    return {"type": "integer", "description": description, **extra}


def text(description: str, **extra) -> dict:
    return {"type": "string", "description": description, **extra}


PLACE_PROPERTIES = {
    "latitude": num("Observer latitude, deg (north +), with longitude. When latitude / longitude are absent: the home "
                    "place of Settings (astronomy), else the approximate place of this computer's public IP",
                    minimum=-90, maximum=90),
    "longitude": num("Observer longitude, deg (east +; 0..360 is read as -180..180), with latitude",
                     minimum=-180, maximum=360),
    "elevation_m": num("Observer height above sea level, m (the home place's when that place is used, else 0)"),
    "timezone": text("IANA time zone of the place for local times, e.g. Europe/Rome; when absent: the astronomy time "
                     "zone of Settings, else the system's (give it for a place in another zone). Times are UTC when "
                     "no place is known"),
    "place_name": text("Name of the place shown in the result"),
}

TIME = text("Instant: ISO 8601 (local to the place unless it ends in Z or has an offset), 'now' or a Julian date "
            "('JD2451545.0'); now when absent")
DATE = text("Date YYYY-MM-DD (local to the place); today when absent")
START = text("Start: ISO 8601 or a Julian date ('JD...'); now when absent")
STOP = text("End: ISO 8601 or a Julian date; start + days when absent")
YEAR = integer("Year; the current year when absent")
FORMAT = text("Image format: png, svg or pdf (case and a leading dot ignored; another value is refused by the tool)",
              default="png")
FILENAME = text("File name without extension (the operation's name when absent; a free name is chosen, nothing is "
                "overwritten)")
OBJECT = text("Sun, Moon, a planet, a star or deep-sky object of the embedded list (e.g. Vega, M31), or 'RA Dec' "
              "(ICRS: degrees, or 'hh mm ss +dd mm ss')")
STEP_HOURS = num("Step between rows, hours (at most 400 rows)", default=24)


def days(value: float, extra: str = "") -> dict:
    return num(f"Length of the interval, days, when stop is absent{extra}", default=value)


INTERVAL = {"start": START, "stop": STOP}
SUNDIAL = {
    "kind": text("Dial plane", enum=["horizontal", "vertical", "equatorial", "polar"], default="horizontal"),
    "wall_azimuth": num("vertical dial: azimuth the wall faces, deg (180 = south)", default=180),
    "zone_meridian": num("Meridian of the time zone, deg (e.g. 15 for CET): the hour lines then show zone mean time; "
                         "local apparent time when absent"),
    "hours": {"type": "array", "items": {"type": "number"}, "minItems": 2, "default": [6, 18],
              "description": "First and last hour line [first, last], hours (truncated to whole hours; further "
                             "items are ignored)"},
    "gnomon_height": num("Height of the gnomon, drawing units", default=1.0),
    "latitude": num("Dial latitude, deg (the place's when absent)"),
    "longitude": num("Dial longitude, deg (the place's when absent)"),
    "year": integer("Year of the equation-of-time table; the current year when absent"),
}
CONSTITUENTS = {"type": "array", "description": "Harmonic constituents of the station (M2, S2, N2, K2, K1, O1, P1, "
                                                "Q1, M4...; unknown names are skipped)",
                "items": {"type": "object", "required": ["name", "amplitude"], "properties": {
                    "name": text("Constituent name, e.g. M2"),
                    "amplitude": num("Amplitude H (any length unit: the levels come out in it)"),
                    "phase": num("Greenwich phase lag G, deg (0 when absent)"),
                    "phase_GMT": num("Same as phase (NOAA's name), used when phase is absent")}}}
TIDES = {"constituents": CONSTITUENTS, "start": START, "time": text("Same as start, used when start is absent"),
         "hours": num("Length of the prediction, hours (clamped to 1-1488)", default=48),
         "step_minutes": num("Step of the computed series, minutes", default=10),
         "datum_offset": num("Mean level above the chart datum (Z0), same unit as the amplitudes", default=0)}
ELEMENTS = {"type": "object", "description": "Osculating orbital elements (J2000 ecliptic): e, i, node, peri and q "
                                             "or a; tp, or m + epoch for an elliptic orbit",
            "properties": {
                "e": num("Eccentricity"), "q": num("Perihelion distance, AU"), "a": num("Semi-major axis, AU"),
                "i": num("Inclination, deg"), "node": num("Longitude of the ascending node, deg"),
                "peri": num("Argument of perihelion, deg"), "tp": num("Time of perihelion, JD (TDB)"),
                "m": num("Mean anomaly at epoch, deg"), "epoch": num("Epoch of m, JD (TDB)"),
                "H": num("Absolute magnitude (asteroid H, G system)"), "G": num("Slope parameter"),
                "M1": num("Comet total absolute magnitude"), "K1": num("Comet magnitude slope", default=10.0),
                "name": text("Object name shown in the result"),
                "kind": text("comet or asteroid (from e and M1 when absent): comet selects the comet magnitude "
                             "formula for H / G; any other value counts as asteroid")},
            "required": ["e", "i", "node", "peri"]}
SMALL_BODY = {
    "elements": ELEMENTS, "mpc_line": text("One line of MPCORB.DAT or CometEls.txt (instead of elements)"),
    "time": text("Instant of one position (ISO 8601, 'now' or JD); now when absent"),
    "start": text("Start of an ephemeris (with stop or days); time, else now, when absent"),
    "stop": STOP, "days": num("Ephemeris length, days (30 when start is given without stop or days)"),
    "step_hours": STEP_HOURS}

COMPUTE_SPECS = {
    CATALOGUE: CATALOGUE_SPEC,
    "sun": OperationSpec("Sunrise, sunset, solar noon, twilights, day length, noon altitude, equation of time, "
                         "insolation of a day (needs a place)", obj({"date": DATE})),
    "today": OperationSpec("The Moon's phase, illumination, age, next phases, rise / set and, with a place, the "
                           "day's sunrise, sunset, noon, day length and twilights",
                           obj({"date": DATE, "time": text("Instant for the Moon (date when absent)")})),
    "tonight": OperationSpec("What can be seen in the night starting on a date: darkness window, the Moon, planets "
                             "and bright stars (needs a place)", obj({
                                 "date": DATE,
                                 "min_altitude": num("Lowest altitude counted, deg (0 counts as unset)", default=15),
                                 "magnitude_limit": num("Faintest star listed, magnitude", default=2.5)})),
    "moon": OperationSpec("Moon phase, illumination, age, distance, apparent diameter, libration, constellation, next "
                          "phases, rise / set", obj({"time": TIME})),
    "moon_phases": OperationSpec("New / full moons and quarters in an interval (at most about two years)",
                                 obj({**INTERVAL, "days": days(31)})),
    "eclipses": OperationSpec("Solar and lunar eclipses in an interval (at most 10 years), with the local "
                              "circumstances at the place when one is known", obj({
                                  **INTERVAL, "days": days(366),
                                  "kinds": {"type": "array", "items": {"type": "string", "enum": ["solar", "lunar"]},
                                            "default": ["solar", "lunar"], "description": "Kinds of eclipse"}})),
    "seasons": OperationSpec("Equinoxes and solstices of a year", obj({"year": YEAR})),
    "rise_set": OperationSpec("Rises, transits and sets of an object with azimuths (at most 62 days; needs a place)",
                              obj({"object": {**OBJECT, "default": "sun"}, **INTERVAL, "days": days(1)})),
    "ephemeris": OperationSpec("Positions of an object at regular steps (at most 400 rows)", obj({
        "object": OBJECT, **INTERVAL, "days": days(7), "step_hours": STEP_HOURS}, ("object",))),
    "planets": OperationSpec("The planets' positions, distances, magnitudes (and altitudes with a place) at an instant",
                             obj({"time": TIME})),
    "coordinates": OperationSpec("A position in every frame (ICRS, of date, ecliptic, galactic, horizontal, hour "
                                 "angle with a place) and its constellation: an object, or a frame with two angles",
                                 obj({"object": OBJECT,
                                      "frame": text("Frame of the given angles (altaz / hadec need a place)",
                                                    enum=["icrs", "j2000", "equatorial", "fk5", "galactic", "ecliptic",
                                                          "altaz", "horizontal", "hadec"]),
                                      "ra": num("Right ascension, deg (hadec: the hour angle, deg)"),
                                      "dec": num("Declination, deg"), "lon": num("Longitude (galactic / ecliptic), deg"),
                                      "lat": num("Latitude (galactic / ecliptic), deg"), "az": num("Azimuth, deg"),
                                      "alt": num("Altitude, deg"), "time": TIME})),
    "star": OperationSpec("A star or deep-sky object of the embedded list (position at the place when one is known)",
                          obj({"name": text("Its name, e.g. Vega, M31"), "object": text("Same as name"),
                               "time": TIME})),
    "stars_in_field": OperationSpec("Embedded-list stars and deep-sky objects within a radius of a sky position", obj({
        "ra": num("Centre right ascension, ICRS, deg"), "dec": num("Centre declination, ICRS, deg"),
        "radius_deg": num("Radius, deg", default=2.0)}, ("ra", "dec"))),
    "time": OperationSpec("An instant in UTC, TAI, TT, TDB, UT1, JD / MJD, sidereal and local solar time",
                          obj({"time": TIME})),
    "equation_of_time": OperationSpec("Equation of time (sundial minus clock) at an instant, or a year's table",
                                      obj({"time": text("Instant (ISO 8601 or JD); the year's table when absent"),
                                           "year": YEAR, "step_days": integer("Table step, days", default=7)})),
    "calendar": OperationSpec("A date in the Gregorian and Julian calendars, its Julian Day Number and weekday", obj({
        "date": text("YYYY-MM-DD (before year 1: astronomical numbering, 1 BC = 0)"),
        "calendar": text("Calendar the date is written in", enum=["gregorian", "julian"], default="gregorian")},
        ("date",))),
    "easter": OperationSpec("Easter Sunday, Gregorian and Julian (Orthodox), for a year or a range (at most 200 years)",
                            obj({"year": YEAR, "to_year": integer("Last year of a range (year when absent)")})),
    "day_length": OperationSpec("Day length over a year (needs a place)",
                                obj({"year": YEAR, "step_days": integer("Step, days", default=7)})),
    "sundial": OperationSpec("Hour lines of a sundial for the place, with an equation-of-time table (drawing: "
                             "astro_export sundial_drawing)", obj(SUNDIAL)),
    "earth": OperationSpec("WGS84 shape, normal gravity, degree lengths and Foucault pendulum at a latitude", obj({
        "latitude": num("Latitude, deg (the place's when absent, else 45)"),
        "height_m": num("Height above the ellipsoid, m", default=0.0)})),
    "polaris_latitude": OperationSpec("The observer's latitude from a measured altitude of Polaris", obj({
        "altitude": num("Measured altitude of Polaris, deg"), "time": TIME,
        "longitude": num("Observer longitude, deg (the place's when absent)"),
        "refraction_corrected": {"type": "boolean", "default": False,
                                 "description": "true when the altitude is already corrected for refraction"}},
        ("altitude",))),
    "milankovitch": OperationSpec("Obliquity, eccentricity and perihelion longitude trends (polynomials, within "
                                  "10,000 years of 2000)", obj({"year": num("Year (negative: BC)", default=2000)})),
    "small_body": OperationSpec("A comet or asteroid from given elements (two-body): one position (time) or an "
                                "ephemeris (start, stop | days); by name, online: astro_small_body", obj(SMALL_BODY)),
    "meteor_showers": OperationSpec("Peaks of the principal meteor showers of a year, the Moon at the peak, the "
                                    "radiant's best altitude in the dark with a place", obj({
                                        "year": YEAR,
                                        "shower": text("One shower by name or IMO code (e.g. Perseids, PER); all "
                                                       "when absent")})),
}

EXPORT_SPECS = {
    CATALOGUE: CATALOGUE_SPEC,
    "sky_chart": OperationSpec("Sky chart of the place at an instant (needs a place)", obj({
        "time": TIME, "magnitude_limit": num("Faintest star drawn, magnitude", default=4.5), "format": FORMAT,
        "filename": FILENAME})),
    "sun_path_chart": OperationSpec("The Sun's path on the equinox and solstice days (needs a place)",
                                    obj({"year": YEAR, "format": FORMAT, "filename": FILENAME})),
    "day_length_chart": OperationSpec("Day length over a year (needs a place)",
                                      obj({"year": YEAR, "format": FORMAT, "filename": FILENAME})),
    "analemma_chart": OperationSpec("Analemma of a year", obj({"year": YEAR, "format": FORMAT, "filename": FILENAME})),
    "sky_animation": OperationSpec("The sky turning over some hours (needs a place; MP4 needs FFmpeg)", obj({
        "start": START, "time": text("Same as start, used when start is absent"),
        "hours": num("Length, hours", default=8), "frames": integer("Frames", default=48),
        "format": text("Animation format: gif or mp4 (any other value gives gif)", default="gif"),
        "filename": FILENAME})),
    "sundial_drawing": OperationSpec("Sundial drawing (SVG) and its hour-line table (CSV)",
                                     obj({**SUNDIAL, "filename": FILENAME})),
    "calendar_ics": OperationSpec("An .ics calendar of computed events; the source operation's arguments go in the "
                                  "same args (satellite passes: astro_satellite_passes export_ics)", obj({
                                      "source": text("Events to export", enum=["moon_phases", "eclipses", "seasons",
                                                                               "rise_set"]),
                                      **INTERVAL, "days": num("Interval length, days, when stop is absent (31 for "
                                                              "moon_phases, 366 for eclipses, 1 for rise_set)"),
                                      "kinds": COMPUTE_SPECS["eclipses"].args["properties"]["kinds"],
                                      "year": YEAR, "object": {**OBJECT, "default": "sun"},
                                      "calendar_name": text("Calendar name", default="CarlEgid astronomy"),
                                      "filename": FILENAME}, ("source",))),
    "ephemeris_csv": OperationSpec("Ephemeris of an object as CSV (at most 400 rows)", obj({
        "object": OBJECT, **INTERVAL, "days": days(7), "step_hours": STEP_HOURS, "filename": FILENAME},
        ("object",))),
    "eclipse_path": OperationSpec("GeoJSON central line of the total / annular solar eclipses in an interval", obj({
        **INTERVAL, "days": days(366), "step_minutes": num("Step along the line, minutes", default=2),
        "filename": text("File name without extension (one file per eclipse; named after the eclipse when "
                         "absent)")})),
    "stellarium_script": OperationSpec("Stellarium script (.ssc) setting the place and time and pointing at an "
                                       "object", obj({"time": TIME, "object": text("Object Stellarium selects"),
                                                      "fov": num("Field of view, deg", default=60),
                                                      "filename": FILENAME})),
    "tide_chart": OperationSpec("Tide curve from harmonic constituents (fetched by name: astro_tides)",
                                obj({**TIDES, "format": FORMAT, "filename": FILENAME}, ("constituents",))),
}
