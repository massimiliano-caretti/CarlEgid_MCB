"""
Safety figures before a robot moves near people: stopping distance of a mobile robot and the protective separation
distance of speed and separation monitoring for collaborative robots (the ISO/TS 15066 / ISO 10218-2 concept with the
ISO 13855 human approach speed). Concepts for planning a test, never a substitute for the standards' text or the risk
assessment of the real cell.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from engine.domains.engineering.mechanics.units import q
from engine.domains.engineering.robotics import RoboticsError


def stopping_distance(speed: Any, deceleration: Any, reaction_time: Any = "0.1 s") -> dict:
    """Distance travelled from the stop signal: v t_r + v^2 / (2 a)."""
    v = q(speed, "velocity", "speed")
    a = q(deceleration, "acceleration", "deceleration")
    tr = q(reaction_time, "time", "reaction_time")
    if a <= 0:
        raise RoboticsError("the deceleration must be positive")
    reaction, braking = v * tr, v * v / (2 * a)
    stop_time = tr + v / a
    # check: the speed profile (constant during the reaction, then decelerating) integrated numerically
    times = np.linspace(0.0, stop_time, 20_001)
    speeds = np.where(times <= tr, v, np.maximum(v - a * (times - tr), 0.0))
    numeric = float(np.sum((speeds[1:] + speeds[:-1]) / 2 * np.diff(times)))
    return {"stopping_distance_m": reaction + braking, "reaction_part_m": reaction, "braking_part_m": braking,
            "stopping_time_s": stop_time,
            "check": {"method": "numerical integral of the speed profile (constant, then a linear ramp)",
                      "distance_m": numeric,
                      "agrees": abs(numeric - (reaction + braking)) <= 1e-4 * max(1e-9, reaction + braking)}}


def separation_distance(robot_speed: Any, reaction_time: Any, stopping_time: Any, human_speed: Any = "1.6 m/s",
                        robot_stopping_distance: Any = None, intrusion_distance: Any = 0,
                        sensor_uncertainty: Any = 0, robot_uncertainty: Any = 0) -> dict:
    """
    Protective separation distance Sp = Sh + Sr + Ss + C + Zd + Zr: Sh = vh (Tr + Ts), Sr = vr Tr, Ss = the robot's
    stopping distance (vr Ts / 2 for a linear stop when not given).
    """
    vr, vh = q(robot_speed, "velocity", "robot_speed"), q(human_speed, "velocity", "human_speed")
    tr, ts = q(reaction_time, "time", "reaction_time"), q(stopping_time, "time", "stopping_time")
    parts = {"human_Sh_m": vh * (tr + ts), "robot_reaction_Sr_m": vr * tr,
             "robot_stopping_Ss_m": (q(robot_stopping_distance, "length", "robot_stopping_distance")
                                     if robot_stopping_distance is not None else vr * ts / 2),
             "intrusion_C_m": q(intrusion_distance, "length", "intrusion_distance"),
             "sensor_Zd_m": q(sensor_uncertainty, "length", "sensor_uncertainty"),
             "robot_Zr_m": q(robot_uncertainty, "length", "robot_uncertainty")}
    total = sum(parts.values())
    # no "check": a second sum of the same terms cannot disagree, so it would prove nothing
    return {"protective_separation_m": total, "parts": parts,
            "note": "concept of ISO/TS 15066 speed and separation monitoring; the standards' text, the measured "
                    "stopping data of the robot and the cell's risk assessment prevail"}
