"""
Marine robots — autonomous surface vessels (USV), ROVs and AUVs: buoyancy and trim, thrusters, underwater sound and
acoustic links. Hull design and stability of boats belong to the Naval Architecture work; here the robot's view.

  buoyancy      weight vs buoyancy in fresh or sea water: net force, foam to add or ballast to remove for neutral
  trim          static pitch of a submerged vehicle from the horizontal offset between the centres of gravity and
                buoyancy, and the righting moment per degree (the CB must be above the CG)
  thruster      drag at a speed (0.5 rho Cd A v^2), thrust per thruster and shaft / electrical power
  sound_speed   speed of sound in sea water (Mackenzie 1981), checked against Medwin's formula
  acoustic_link time of flight and message time of an acoustic modem link
"""

from __future__ import annotations

import math
from typing import Any

from engine.core.checks import unverified_check
from engine.domains.engineering.mechanics.units import G0, q
from engine.domains.engineering.robotics import RoboticsError

WATER = {"fresh": 1000.0, "sea": 1025.0, "salt": 1025.0}


def _density(water: Any) -> float:
    if isinstance(water, str) and water.lower() in WATER:
        return WATER[water.lower()]
    return q(water, "density", "water density")


def buoyancy(mass: Any, displaced_volume: Any, water: Any = "sea", foam_density: Any = "200 kg/m3",
             ballast_density: Any = "11340 kg/m3") -> dict:
    """Net buoyancy of a vehicle (positive = floats up) and the foam or ballast that makes it neutral."""
    m = q(mass, "mass", "mass")
    volume = q(displaced_volume, "volume", "displaced_volume")
    rho = _density(water)
    weight, lift = m * G0, rho * volume * G0
    net = lift - weight
    result = {"weight_N": weight, "buoyancy_N": lift, "net_buoyancy_N": net, "net_buoyancy_kg": net / G0,
              "water_density_kg_m3": rho,
              "state": "positive (floats)" if net > 1e-9 else "negative (sinks)" if net < -1e-9 else "neutral",
              "check": unverified_check("Archimedes closed form; no second method")}
    if net < 0:
        foam = q(foam_density, "density", "foam_density")
        if foam >= rho:
            raise RoboticsError("the foam must be lighter than the water")
        result["foam_volume_for_neutral_m3"] = -net / G0 / (rho - foam)
        result["foam_volume_for_neutral_l"] = result["foam_volume_for_neutral_m3"] * 1000
    elif net > 0:
        lead = q(ballast_density, "density", "ballast_density")
        result["ballast_mass_for_neutral_kg"] = net / G0 / (1 - rho / lead)
        result["note"] = "ballast mass in water-displacing material (lead by default); ROVs usually keep a small " \
                         "positive buoyancy so they surface if the power fails"
    return result


def trim(mass: Any, cg: list[Any], cb: list[Any]) -> dict:
    """Pitch of a neutrally buoyant submerged vehicle: cg / cb = [x forward, z up] of the centres."""
    m = q(mass, "mass", "mass")
    xg, zg = q(cg[0], "length", "cg x"), q(cg[1], "length", "cg z")
    xb, zb = q(cb[0], "length", "cb x"), q(cb[1], "length", "cb z")
    bg = zb - zg
    if bg <= 0:
        return {"stable": False, "BG_m": bg,
                "warning": "the centre of buoyancy is not above the centre of gravity: the vehicle rolls over "
                           "(add foam high, weight low)"}
    pitch = math.degrees(math.atan2(xg - xb, bg))
    moment = m * G0 * bg * math.sin(math.radians(1))
    return {"stable": True, "BG_m": bg, "static_pitch_deg": pitch,
            "pitch_direction": "nose down" if pitch > 0 else "nose up" if pitch < 0 else "level",
            "righting_moment_per_degree_Nm": moment,
            # the lever balance is tan(pitch) = (xg - xb) / BG, the formula of the pitch itself
            "check": unverified_check("static moment balance closed form; no second method")}


def thruster(speed: Any, frontal_area: Any, drag_coefficient: float = 0.9, thrusters: int = 2, water: Any = "sea",
             propulsive_efficiency: float = 0.4, current: Any = 0) -> dict:
    """Thrust and power to hold a speed through the water (current = opposing water speed added to it)."""
    v = q(speed, "velocity", "speed") + q(current, "velocity", "current")
    area = q(frontal_area, "area", "frontal_area")
    rho = _density(water)
    n = int(thrusters)
    if n < 1 or not 0 < propulsive_efficiency <= 1:
        raise RoboticsError("at least one thruster, efficiency in (0, 1]")
    drag = 0.5 * rho * float(drag_coefficient) * area * v * v
    useful = drag * v
    return {"drag_N": drag, "drag_kgf": drag / G0, "thrust_per_thruster_N": drag / n,
            "thrust_per_thruster_kgf": drag / n / G0, "useful_power_W": useful,
            "electrical_power_W": useful / float(propulsive_efficiency),
            "speed_through_water_m_s": v,
            "note": "the drag coefficient of an open-frame ROV is ~0.8-1.2, of a streamlined AUV ~0.1-0.3 (frontal "
                    "area); measure it in a tow or bollard test when you can",
            "check": unverified_check("quadratic drag closed form; no second method")}


def sound_speed(temperature: Any, salinity: float = 35.0, depth: Any = 0) -> dict:
    """Speed of sound in sea water (Mackenzie 1981; valid 2-30 °C, 25-40 ppt, 0-8000 m)."""
    t = q(temperature, "temperature", "temperature") - 273.15
    s = float(salinity)
    d = q(depth, "length", "depth")
    c = (1448.96 + 4.591 * t - 5.304e-2 * t ** 2 + 2.374e-4 * t ** 3 + 1.340 * (s - 35) + 1.630e-2 * d
         + 1.675e-7 * d ** 2 - 1.025e-2 * t * (s - 35) - 7.139e-13 * t * d ** 3)
    medwin = 1449.2 + 4.6 * t - 0.055 * t ** 2 + 0.00029 * t ** 3 + (1.34 - 0.01 * t) * (s - 35) + 0.016 * d
    result = {"speed_m_s": c, "formula": "Mackenzie (1981)",
              "check": {"method": "Medwin (1975) simplified formula", "medwin_m_s": medwin,
                        "agrees": abs(c - medwin) <= 0.005 * c}}
    if not (2 <= t <= 30 and 25 <= s <= 40 and 0 <= d <= 8000):
        result["warning"] = "outside the validity range of the formula (2-30 °C, 25-40 ppt, 0-8000 m)"
    return result


def acoustic_link(distance: Any, bitrate: float, message_bytes: int, temperature: Any = "15 °C",
                  salinity: float = 35.0, depth: Any = 0) -> dict:
    """One-way and round-trip time of an acoustic modem message (bitrate in bit/s)."""
    r = q(distance, "length", "distance")
    c = sound_speed(temperature, salinity, depth)["speed_m_s"]
    flight = r / c
    transmit = int(message_bytes) * 8 / float(bitrate)
    return {"sound_speed_m_s": c, "time_of_flight_s": flight, "transmit_time_s": transmit,
            "one_way_s": flight + transmit, "round_trip_s": 2 * (flight + transmit),
            "note": "real modems add guard times, multipath and retries: the figure is a lower bound",
            "check": unverified_check("time of flight = distance / sound speed; no second method")}
