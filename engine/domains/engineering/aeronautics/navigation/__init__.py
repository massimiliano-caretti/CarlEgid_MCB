"""
Flight and navigation: the calculations of flight planning and the aviation text / track formats.

  wind_triangle      true course + TAS + wind -> heading, wind correction angle, ground speed (check: the vector sum)
  crosswind          runway heading + wind -> headwind / crosswind components
  route              legs between waypoints on the WGS84 ellipsoid (engine.domains.humanities.geography.coords, Vincenty): distance,
                     course, time and fuel with a ground speed and a fuel flow
  descent            top of descent for a glide path or a descent rate
  decode_metar /     METAR / SPECI and TAF in the WMO / ICAO code: wind, visibility, weather, clouds, temperature,
  decode_taf         QNH, trends and change groups; ceiling, flight category (FAA bands), relative humidity
  read_igc           IGC glider / paraglider flight records: header, fixes, duration, heights, climb rates, track and
                     straight distances (the G security record is noted, not validated)
  read_openair       OpenAir airspace files: class, name, limits, polygons, circles and arcs (densified)
  airspace_check     a track against airspaces: horizontal inclusion and the vertical limits (FL, ft / m AMSL;
                     AGL limits need the terrain and are flagged)
  read_mission /     QGroundControl .plan (JSON) and .waypoints (QGC WPL 110) missions: items, distance, time,
  write_mission      energy, heights above the 120 m open-category limit
"""

# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: planning, weather, igc, airspace, missions. Every name of the old module stays
# importable from here: its imports, then its definitions (re-exports).
import json
import math
import re
from typing import Any, Sequence

from engine.domains.engineering.aeronautics import AeroError, check
from engine.domains.engineering.mechanics.units import q, q_opt

from engine.domains.engineering.aeronautics.navigation.planning import (
    KT, FT, NM, _angle, wind_triangle, crosswind, route, descent,
)
from engine.domains.engineering.aeronautics.navigation.weather import (
    WEATHER, COVER, _WIND, _VAR, _CLOUD, _TEMP, _QNH, _RVR, _WX, _speed_kt, _temperature, _weather, _groups,
    eval_fraction, _derived, decode_metar, decode_taf,
)
from engine.domains.engineering.aeronautics.navigation.igc import (
    _igc_coordinate, read_igc, _clock,
)
from engine.domains.engineering.aeronautics.navigation.airspace import (
    _openair_point, _arc, read_openair, _split_db, _limit_m, _inside, airspace_check,
)
from engine.domains.engineering.aeronautics.navigation.missions import (
    COMMANDS, NAV_COMMANDS, read_mission, mission_stats, write_mission,
)
