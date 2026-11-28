"""
Engine side of the Aeronautics agent (engine/domains/engineering/aeronautics/agent.py): aircraft, helicopters and drones.
Every number is COMPUTED here (numpy and the standard library, in CarlEgid's own process) or by the free programs the
user installed (XFOIL, AVL, JSBSim... run by the agent's tools), never by the model. Inputs are quantities with
units read by engine.domains.engineering.mechanics.units (shared with the Mechanics agent); important results carry an independent
"check" and "warnings" for absurd or unsafe values.

  atmosphere.py    ISA 1976 standard atmosphere (0-86 km, with a temperature deviation), pressure / density altitude,
                   airspeeds (CAS / EAS / TAS / Mach); the troposphere is checked against engine.domains.humanities.geography.meteo
  airfoils.py      NACA 4 / 5-digit sections, Selig / Lednicer .dat files, geometry, thin-airfoil theory, a
                   Hess-Smith panel method, XFOIL polars (reading) and XFOIL command scripts
  wings.py         planform (MAC, aspect ratio), Prandtl lifting line, vortex lattice, AVL input files and outputs
  design.py        constraint diagram, weight sizing (fuel or battery), tail volume sizing, centre of gravity,
                   neutral point and static margin
  performance.py   drag polar, level flight, range / endurance (jet, propeller, electric), take-off and landing
                   rolls, climb and ceilings, glide, turns, the V-n diagram, the wing as a beam (engine.domains.engineering.mechanics)
  stability.py     longitudinal and lateral-directional modes from stability derivatives, MIL-F-8785C handling
                   qualities, PID step responses
  propulsion.py    propellers (momentum and blade-element momentum theory), turbojet / turbofan cycles, piston
                   engine altitude lapse, electric motors and batteries
  rotors.py        helicopter rotors (hover, forward flight power) and multicopter drone sizing
  logs.py          PX4 ULog (.ulg) and ArduPilot DataFlash (.bin) flight logs read without extra libraries
  navigation.py    wind triangle, crosswind, routes, METAR / TAF decoding, IGC glider tracks, OpenAir airspace,
                   QGroundControl missions (.plan / .waypoints)
  rules.py         drone and pilot rules (EU 2019/947 and 2019/945, EASA, ENAC) with their sources
  windtunnel.py    wind-tunnel data: speed and Reynolds number, wall corrections, polar analysis vs theory (the
                   fits and the compatibility test of engine.domains.science.physics.experiment)

Results are for study and design, never for real operational flight decisions: the aircraft's official manuals and
data, and the authorities, rule.
"""

from __future__ import annotations

from typing import Any


class AeroError(ValueError):
    """A computation, a file or a fetch that did not succeed (the message is for the model / the user)."""


def aeronautics_settings(settings: Any):
    from engine.core.settings import AeronauticsSettings
    return getattr(settings, "aeronautics", None) or AeronauticsSettings()


def check(method: str, value: Any, reference: Any, rel_tol: float = 0.01, abs_tol: float = 0.0) -> dict:
    """An independent check: {method, value, reference, agrees} (relative tolerance, with an absolute floor)."""
    try:
        agrees = abs(float(value) - float(reference)) <= max(rel_tol * abs(float(reference)), abs_tol)
    except (TypeError, ValueError):
        agrees = value == reference
    return {"method": method, "value": value, "reference": reference, "agrees": bool(agrees)}


def linear_fit(x, y) -> dict:
    """Least-squares line y = a + b x with standard uncertainties (engine.domains.science.physics.experiment.fit, shared with Physics)."""
    from engine.domains.science.physics.experiment import FitError, fit

    try:
        result = fit(list(map(float, x)), list(map(float, y)), model="linear")
    except FitError as exc:
        raise AeroError(str(exc)) from exc
    values = {row["name"]: row for row in result["parameters"]}
    return {"slope": values["b"]["value"], "slope_uncertainty": values["b"]["uncertainty"],
            "intercept": values["a"]["value"], "intercept_uncertainty": values["a"]["uncertainty"],
            "points": result["points"], "reduced_chi2": result["reduced_chi2"]}


def force(value: Any, name: str) -> float:
    """A force in N; a mass ('900 g', '2 kg', as in motor and propeller tables) is read as its weight."""
    from engine.domains.engineering.mechanics.units import G0, UnitError, q

    try:
        return q(value, "force", name)
    except UnitError:
        try:
            return q(value, "mass", name) * G0
        except UnitError:
            raise UnitError(f"{name}: a force ('8 N', '0.9 kgf') or the mass it lifts ('900 g')") from None
