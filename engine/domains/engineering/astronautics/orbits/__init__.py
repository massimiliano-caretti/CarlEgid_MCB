"""
Orbital mechanics (two-body problem plus the secular effect of J2, drag and solar pressure), in SI internally.

Core (SI floats and numpy vectors): stumpff(), kepler_E(), elements_to_state(), state_to_elements(),
propagate_universal() (universal-variable Kepler problem, Curtis algorithm 3.4), lambert_solve() (universal
variables, Curtis algorithm 5.2), j2_rates(), gmst(), eci_to_geodetic(), density() (exponential atmosphere).

Operations (keyword arguments with units, see engine/domains/engineering/astronautics/quantities.py; each returns a dict, with a "check"
computed an independent way where one exists and "warnings" for absurd inputs): orbit, state_from_elements,
elements_from_state, kepler, hohmann, bielliptic, plane_change, lambert, j2, sun_synchronous, repeat_ground_track,
synchronous, molniya, eclipse, phasing, cw_rendezvous, propagate, ground_track, coverage, walker, decay,
station_keeping, solar_pressure.

Methods and sources: Vallado, "Fundamentals of Astrodynamics and Applications" (4th ed.); Curtis, "Orbital Mechanics
for Engineering Students"; Wertz & Larson, "Space Mission Analysis and Design" (SMAD). The atmosphere for drag is
Vallado's exponential model (table 8-4, from CIRA-72 / US Standard Atmosphere 1976): a STATIC mean model, so
lifetimes can be off by a factor of several with solar activity — said in every result that uses it.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: common, mechanics, design, operations. Every name of the old module stays importable
# from here: its imports, then its definitions (re-exports).
import math
from typing import Any

import numpy as np

from engine.domains.engineering.astronautics import AstronauticsError
from engine.domains.engineering.astronautics.bodies import (BODIES, DAY, EARTH_ROTATION, SIDEREAL_DAY, SOLAR_CONSTANT, SUN_SYNC_RATE,
                                        Body, body, iso_date, julian_date)
from engine.domains.engineering.astronautics.quantities import deg, qty, vector

from engine.domains.engineering.astronautics.orbits.common import (
    DRAG_NOTE,
    LIGHT_SPEED,
    TWO_BODY_NOTE,
    TWO_PI,
    WGS84_F,
    _body,
    _deg_out,
    _radius,
    _state_out,
    _warnings,
)
from engine.domains.engineering.astronautics.orbits.mechanics import (
    _ATMOSPHERE,
    _rotation,
    density,
    eccentric_from_true,
    eci_to_geodetic,
    elements_to_state,
    gmst,
    kepler_E,
    lambert_solve,
    propagate_universal,
    state_to_elements,
    stumpff,
    true_from_eccentric,
)
from engine.domains.engineering.astronautics.orbits.design import (
    _cw_matrix,
    _eclipse,
    _elements_in,
    bielliptic,
    cw_rendezvous,
    eclipse,
    elements_from_state,
    hohmann,
    j2,
    j2_rates,
    kepler,
    lambert,
    molniya,
    orbit,
    phasing,
    plane_change,
    repeat_ground_track,
    state_from_elements,
    sun_synchronous,
    synchronous,
)
from engine.domains.engineering.astronautics.orbits.operations import (
    _orbit_input,
    _secular_states,
    _times,
    coverage,
    decay,
    ground_track,
    propagate,
    solar_pressure,
    station_keeping,
    walker,
)
