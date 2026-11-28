"""
Observational astronomy and astronomical geography computed with astropy + numpy (the "Astronomy" agent's engine;
also importable by run_python: `import carlegid_astro`). Every number comes from these computations, never from a
language model; every result says which ephemeris and which method produced it and how precise it is.

    import carlegid_astro as ga
    place = ga.Place(43.84, 10.50, 19, "Europe/Rome", "Bologna")
    ga.sun_day(place, "2026-06-21")                 # sunrise / sunset / twilights / noon / day length / insolation
    ga.seasons(2027)                                # equinoxes, solstices, perihelion, aphelion
    ga.moon_info("2026-10-10T20:00", place)         # phase, illumination, libration, rise / set
    ga.eclipses("2027-01-01", "2027-12-31", place)  # solar and lunar eclipses (+ local circumstances)

Ephemeris: astropy's "builtin" (ERFA: VSOP87-based Earth, simplified planets, a Meeus / ELP lunar theory: about
1-10 arcsec for the Sun and the Moon over 1900-2100, ~1 arcmin for the planets) unless a JPL file (DE421 .bsp) is
given and jplephem is installed: then astropy uses it (milliarcseconds). IERS tables are never downloaded (the
sandbox is offline): outside the bundled table UT1-UTC is taken as 0 (< 1 s) and polar motion is ignored.

Conventions: angles in degrees; times returned as ISO strings in UTC ("Z") and, when the place has a time zone, in
local civil time; altitudes are geometric unless "apparent" (standard refraction); rise / set use the standard
altitudes (-0.833 deg for the Sun's upper limb with refraction, the Moon's topocentric semidiameter + refraction,
-0.567 deg for planets and stars); twilights -6 / -12 / -18 deg (geometric centre of the Sun).

The package's modules: core (constants, notes, set-up, places and times), sky (objects, coordinates, root finding),
sun (rise / set, seasons, calendars, the Earth), bodies (coordinates, the Moon, the planets), eclipses, observing
(sundials, tonight, satellites), tides_exports (tides, iCalendar, Stellarium); every name is re-exported here.
"""

from __future__ import annotations

import csv  # noqa: F401
import datetime as dt  # noqa: F401
import gzip  # noqa: F401
import math  # noqa: F401
import os  # noqa: F401
import re  # noqa: F401
import warnings  # noqa: F401
import zlib  # noqa: F401
from dataclasses import dataclass  # noqa: F401
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError  # noqa: F401

import numpy as np  # noqa: F401

import carlegid_astro_stars as catalogue  # noqa: F401

from carlegid_astro.core import (  # noqa: F401
    ANOMALISTIC_MONTH, AstroError, BODIES, DRACONIC_MONTH, EARTH_RADIUS_KM, K_PENUMBRA, K_UMBRA, MOON_RADIUS_KM,
    NAMES_IT, PLANETS, Place, REFRACTION_HORIZON, SIDEREAL_DAY_H, SIDEREAL_MONTH, SOLAR_CONSTANT, SUN_RADIUS_KM,
    SUN_SEMIDIAMETER, SYNODIC_MONTH, TROPICAL_YEAR, TWILIGHTS, WGS84_A, WGS84_B, WGS84_E2, WGS84_F, _EPHEMERIS,
    _notes, _times, compass, dms, duration, ephemeris_label, hms, iso_local, iso_utc, local_day, note, parse_time,
    place_from, setup, stamp, take_notes
)
from carlegid_astro.sky import (  # noqa: F401
    _altitudes, _angle_crossings, _crossings, _dms_deg, _external, _hms_deg, _minimum, _scalar, _semidiameter,
    _where, _wrap180, altaz, body_name, find_star, load_catalogue, skycoord_of, standard_altitude, star_table
)
from carlegid_astro.sun import (  # noqa: F401
    WEEKDAYS, _clean, _has_ut1, _leap, calendar_date, convert_calendar, daily_insolation, day_length_year,
    earth_facts, easter, equation_of_time, equation_of_time_year, julian_day_number, milankovitch, rise_set,
    seasons, sun_day, sun_ecliptic_longitude, time_scales, transits
)
from carlegid_astro.bodies import (  # noqa: F401
    PHASES, _pair, body_state, convert_coordinates, ephemeris, latitude_from_polaris, libration, moon_elongation,
    moon_info, moon_phases, phase_name, planet_magnitude
)
from carlegid_astro.eclipses import (  # noqa: F401
    _axis_distance, _geocentric_km, _obscuration, _shadow_axis, central_line, eclipses, local_solar_eclipse,
    lunar_eclipse_at, solar_eclipse_at
)
from carlegid_astro.observing import (  # noqa: F401
    parse_tle, satellite_passes, sundial, sundial_svg, tonight
)
from carlegid_astro.tides_exports import (  # noqa: F401
    CONSTITUENTS, _astro_arguments, _fold, _ics_escape, _nodal, constituent_speed, ics, stellarium_script,
    tide_prediction
)

# `from carlegid_astro import *` exports the same names as the single module did (not the submodules)
__all__ = sorted(name for name, value in globals().items() if not name.startswith("_")
                 and getattr(value, "__name__", "").partition(".")[0:2] != ("carlegid_astro", "."))
