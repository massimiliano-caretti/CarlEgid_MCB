"""
Engine of the Astronautics domain agent (engine/domains/engineering/astronautics/agent.py): orbital mechanics, launchers
and the design of satellites, spacecraft and space stations. Every number is COMPUTED here (numpy and the standard
library, in CarlEgid's own process, offline), never by the model.

  bodies.py          gravitational parameters, radii, J2, rotation of the Sun, planets and the Moon, and the JPL
                     approximate Keplerian elements of the planets (positions for transfers and porkchop plots)
  orbits.py          two-body orbits, element / state conversions, Kepler's equation, transfers (Hohmann,
                     bi-elliptic, plane changes), Lambert's problem, J2 secular rates, sun-synchronous / GEO /
                     Molniya orbits, eclipses, rendezvous (phasing, Clohessy-Wiltshire), propagation, ground
                     tracks, coverage, Walker constellations, drag decay and station-keeping
  interplanetary.py  planet positions, patched-conic transfers and mission delta-v, launch windows and porkchop
                     grids, gravity assists, spheres of influence
  rockets.py         rocket equation, staging, ideal nozzle performance, a 2D ascent with gravity turn and drag,
                     amateur rocketry (Barrowman stability, flight with a motor's thrust curve, recovery)
  spacecraft.py      system budgets with margins (mass, power, delta-v, data, link...), link budget, solar arrays
                     and batteries, single-node thermal balance, CubeSat form factors, life support consumables,
                     artificial gravity, ballistic re-entry (deceleration and heating)
  formats.py         TLE / OMM, CCSDS OEM / OPM, RASP .eng motors, OpenRocket .ork / RockSim .rkt summaries, GMAT
                     scripts, CZML and KML ground tracks, Capella / SysML models (summaries), SysML v2 requirements
  plots.py           porkchop heat maps (Pillow); the other charts use the shared engine/domains/science/chemistry/plots.py

Units: inputs are quantities with units read by engine/domains/engineering/mechanics/units.py (shared with the Mechanics agent; a wrong
unit is refused); the few kinds that field lacks (radio frequency, data rate, gravitational parameter) are added to
its table here, and a few units of the field (km/s, AU) are added to existing kinds without changing any meaning.
Results are SI unless a key says otherwise (`_km`, `_deg`...).

Shared with other agents, not duplicated: satellite passes over a place and sky ephemerides stay with the Astronomy
agent (astro_satellite_passes, astro_compute); materials, structures, thermodynamics and reliability with the
Mechanics agent (mech_compute, also offered in this agent's runs); the ISA atmosphere and aircraft with Aeronautics.
"""

from __future__ import annotations

from engine.domains.engineering.mechanics import units as _units


class AstronauticsError(ValueError):
    """A computation that cannot be done with the given inputs (the message is for the model / the user)."""


# Kinds of quantity the mechanics unit table lacks (added once; the existing kinds are left untouched)
_EXTRA_KINDS = {
    "radio_frequency": ("Hz", {"Hz": 1, "kHz": 1e3, "MHz": 1e6, "GHz": 1e9}),
    "data_rate": ("bit/s", {"bit/s": 1, "bps": 1, "kbit/s": 1e3, "kbps": 1e3, "Mbit/s": 1e6, "Mbps": 1e6,
                            "Gbit/s": 1e9, "Gbps": 1e9}),
    "data_volume": ("bit", {"bit": 1, "kbit": 1e3, "Mbit": 1e6, "Gbit": 1e9, "B": 8, "kB": 8e3, "MB": 8e6,
                            "GB": 8e9, "TB": 8e12}),
    "gravitational_parameter": ("m³/s²", {"m3/s2": 1, "km3/s2": 1e9}),
    "heat_flux": ("W/m²", {"W/m2": 1, "kW/m2": 1e3, "MW/m2": 1e6, "W/cm2": 1e4}),
    "irradiance": ("W/m²", {"W/m2": 1, "kW/m2": 1e3}),
    "specific_power": ("W/kg", {"W/kg": 1, "kW/kg": 1e3}),
    "energy_density": ("J/kg", {"J/kg": 1, "Wh/kg": 3600, "kWh/kg": 3.6e6}),
}
for _kind, _table in _EXTRA_KINDS.items():
    _units.KINDS.setdefault(_kind, _table)
# Units of the field that existing kinds lack (only added: no existing unit changes meaning)
for _kind, _unit, _factor in (("velocity", "km/s", 1e3), ("length", "AU", 1.495978707e11),
                              ("length", "au", 1.495978707e11), ("length", "Mm", 1e6), ("mass", "kt", 1e6)):
    _units.KINDS[_kind][1].setdefault(_unit, _factor)
