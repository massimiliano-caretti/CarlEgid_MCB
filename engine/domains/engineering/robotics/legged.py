"""
Legged robots and bipeds: balance and gait figures on the linear inverted pendulum (LIPM) and the cart-table model.

  capture_point   where to step to come to rest: xi = x + v / omega, omega = sqrt(g / z) (checked by simulating the
                  pendulum with the foot at the capture point: the speed decays to zero)
  zmp             zero-moment point of the cart-table model p = x - z / g * x'' (one state, or a sampled CoM path,
                  with the support polygon when given)
  support_margin  static stability: convex hull of the feet contacts, CoM projection inside or not, distance to the
                  nearest edge
  gait            Froude number, stride, cadence and stance time of a gait (walking / running regime)
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from engine.core.checks import unverified_check
from engine.domains.engineering.mechanics.units import G0, q
from engine.domains.engineering.robotics import RoboticsError


def _omega(com_height: Any, g: Any) -> tuple[float, float]:
    z = q(com_height, "length", "com_height")
    gravity = q(g, "acceleration", "g") if g is not None else G0
    if z <= 0:
        raise RoboticsError("the centre of mass height must be positive")
    return z, math.sqrt(gravity / z)


def capture_point(com_height: Any, position: Any = 0, velocity: Any = 0, g: Any = None) -> dict:
    """Instantaneous capture point of a LIPM (one horizontal axis; call once per axis)."""
    z, omega = _omega(com_height, g)
    x = q(position, "length", "position")
    v = q(velocity, "velocity", "velocity")
    xi = x + v / omega
    # check: integrate the pendulum with the foot at xi; the CoM must come to rest over it
    state, dt = np.array([x, v]), 1e-3
    for _ in range(int(3 / omega / dt)):
        def f(s):
            return np.array([s[1], omega ** 2 * (s[0] - xi)])
        k1 = f(state)
        k2 = f(state + dt / 2 * k1)
        k3 = f(state + dt / 2 * k2)
        k4 = f(state + dt * k3)
        state = state + dt / 6 * (k1 + 2 * k2 + 2 * k3 + k4)
    return {"capture_point_m": xi, "step_from_com_m": xi - x, "omega_rad_s": omega, "time_constant_s": 1 / omega,
            "check": {"method": "LIPM simulated with the foot at the capture point (3 time constants)",
                      "speed_left_m_s": float(state[1]), "agrees": abs(float(state[1])) <= 0.06 * max(abs(v), 1e-9)}}


def zmp(com_height: Any, position: Any = None, acceleration: Any = None, times: Sequence[float] | None = None,
        positions: Sequence[float] | None = None, support: Sequence[float] | None = None, g: Any = None) -> dict:
    """
    Cart-table ZMP. One state (position, acceleration) or a CoM path sampled at times (s) with positions (m): the
    acceleration comes from second differences. support = [min, max] of the foot along this axis.
    """
    z = q(com_height, "length", "com_height")
    gravity = q(g, "acceleration", "g") if g is not None else G0
    if positions is not None:
        t = np.asarray(times, dtype=float)
        x = np.asarray(positions, dtype=float)
        if t.size != x.size or t.size < 3 or np.any(np.diff(t) <= 0):
            raise RoboticsError("times (increasing) and positions: the same length, at least 3 samples")
        acc = np.gradient(np.gradient(x, t), t)
        p = x - z / gravity * acc
        result = {"zmp_m": p.tolist(), "com_acceleration_m_s2": acc.tolist(), "zmp_range_m": [float(p.min()),
                                                                                               float(p.max())]}
    else:
        x0 = q(position or 0, "length", "position")
        a0 = q(acceleration or 0, "acceleration", "acceleration")
        p = np.array([x0 - z / gravity * a0])
        result = {"zmp_m": float(p[0])}
    if support is not None:
        low, high = sorted(q(v, "length", "support") for v in support)
        inside = bool(np.all((p >= low) & (p <= high)))
        result["inside_support"] = inside
        result["margin_m"] = float(min(np.min(p - low), np.min(high - p)))
        if not inside:
            result["warning"] = "the ZMP leaves the support area: the foot tips over (step or slow down)"
    # The moment balance about the ZMP is the formula p = x - z x''/g itself: putting p back proves nothing
    result["check"] = unverified_check("cart-table model closed form; no second method")
    return result


def _hull(points: np.ndarray) -> np.ndarray:
    """Convex hull (Andrew's monotone chain), counter-clockwise."""
    pts = sorted(set(map(tuple, points.tolist())))
    if len(pts) < 3:
        return np.array(pts)

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return np.array(lower[:-1] + upper[:-1])


def _segment_distance(p: np.ndarray, a: np.ndarray, b: np.ndarray) -> float:
    ab = b - a
    t = 0.0 if not ab.any() else float(np.clip(np.dot(p - a, ab) / np.dot(ab, ab), 0, 1))
    return float(np.linalg.norm(p - (a + t * ab)))


def support_margin(contacts: Sequence[Sequence[Any]], com: Sequence[Any]) -> dict:
    """Static stability of a legged robot: is the CoM projection inside the support polygon, and by how much."""
    pts = np.array([[q(c[0], "length", "contact x"), q(c[1], "length", "contact y")] for c in contacts])
    point = np.array([q(com[0], "length", "com x"), q(com[1], "length", "com y")])
    if len(pts) < 3:
        raise RoboticsError("at least three contact points (a statically stable stance)")
    hull = _hull(pts)
    if len(hull) < 3:
        raise RoboticsError("the contacts are on a line: no support area")
    edges = [(hull[i], hull[(i + 1) % len(hull)]) for i in range(len(hull))]
    inside = all((b[0] - a[0]) * (point[1] - a[1]) - (b[1] - a[1]) * (point[0] - a[0]) >= 0 for a, b in edges)
    distance = min(_segment_distance(point, a, b) for a, b in edges)
    # check: ray casting, independent of the hull orientation
    crossings = 0
    for a, b in edges:
        if (a[1] > point[1]) != (b[1] > point[1]):
            x_at = a[0] + (point[1] - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
            crossings += x_at > point[0]
    x, y = hull[:, 0], hull[:, 1]
    result = {"stable": inside, "stability_margin_m": distance if inside else -distance,
              "support_polygon_m": hull.tolist(),
              "support_area_m2": float(0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))),
              "check": {"method": "ray casting point-in-polygon", "agrees": inside == bool(crossings % 2) or
                        distance < 1e-12}}
    if not inside:
        result["warning"] = "the centre of mass is outside the support polygon: the robot falls unless it is moving"
    return result


def gait(leg_length: Any, speed: Any, step_length: Any = None, cadence: Any = None, duty_factor: float | None = None,
         g: Any = None) -> dict:
    """Froude number Fr = v^2 / (g L) and the step figures (give step_length or cadence in steps per second)."""
    length = q(leg_length, "length", "leg_length")
    v = q(speed, "velocity", "speed")
    gravity = q(g, "acceleration", "g") if g is not None else G0
    froude = v * v / (gravity * length)
    result = {"froude_number": froude,
              "regime": ("walking" if froude < 0.5 else "walk-run transition" if froude < 1.0
                         else "running only (a stiff-legged walk is impossible above Fr = 1)"),
              "max_walking_speed_m_s": math.sqrt(gravity * length)}
    if step_length is not None:
        step = q(step_length, "length", "step_length")
        result["cadence_steps_s"] = v / step
    elif cadence is not None:
        rate = q(cadence, "frequency", "cadence")
        step = v / rate
        result["step_length_m"] = step
    else:
        step = None
    if step is not None:
        period = step / v
        result["step_period_s"] = period
        result["relative_step_length"] = step / length
        if duty_factor is not None:
            result["stance_time_s"] = 2 * period * float(duty_factor)
            result["swing_time_s"] = 2 * period * (1 - float(duty_factor))
            result["support"] = ("double support phases (walking)" if duty_factor > 0.5
                                 else "flight phases (running)" if duty_factor < 0.5 else "no overlap")
    # sqrt(Fr g L) gives back the speed Fr was computed from: not a verification
    result["check"] = unverified_check("Froude number definition; no second method")
    return result
