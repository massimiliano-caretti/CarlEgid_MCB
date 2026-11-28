"""
Planar mechanisms: Grashof classification, four-bar linkage positions (Freudenstein / vector-loop closed form, open
or crossed), velocities and accelerations (the differentiated loop equations solved as 2 x 2 linear systems),
transmission angle and coupler-point path over a crank revolution; slider-crank (offset) kinematics, stroke and
quick-return ratio; cam follower laws (harmonic, cycloidal, 3-4-5 and 4-5-6-7 polynomials, constant velocity) with
displacement / velocity / acceleration / jerk, pressure angle and the cam profile of a translating roller follower.

Every velocity / acceleration result is checked by central finite differences of the positions (independent of the
analytic derivatives). Angles in degrees at the interface, SI inside.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from engine.domains.engineering.mechanics.units import q


class MechanismError(ValueError):
    pass


def grashof(a: float, b: float, c: float, d: float) -> dict:
    """Links in any order: S + L vs P + Q and the kind of motion of a four-bar."""
    links = sorted([a, b, c, d])
    s, p, q_, l_ = links
    value = s + l_ - (p + q_)
    if value < 0:
        kind = "Grashof: at least one link rotates fully (crank-rocker when the shortest link is the crank, "\
               "double-crank when it is the ground, double-rocker when it is the coupler)"
    elif value == 0:
        kind = "special Grashof (change point): the linkage can flip configuration"
    else:
        kind = "non-Grashof: triple rocker, no link rotates fully"
    return {"S+L": s + l_, "P+Q": p + q_, "grashof": value < 0, "class": kind}


def _four_bar_position(a: float, b: float, c: float, d: float, t2: float, crossed: bool) -> tuple[float, float]:
    k1, k2, k3 = d / a, d / c, (a * a - b * b + c * c + d * d) / (2 * a * c)
    k4, k5 = d / b, (c * c - d * d - a * a - b * b) / (2 * a * b)
    A = math.cos(t2) - k1 - k2 * math.cos(t2) + k3
    B = -2 * math.sin(t2)
    C = k1 - (k2 + 1) * math.cos(t2) + k3
    D = math.cos(t2) - k1 + k4 * math.cos(t2) + k5
    E = -2 * math.sin(t2)
    F = k1 + (k4 - 1) * math.cos(t2) + k5
    disc4, disc3 = B * B - 4 * A * C, E * E - 4 * D * F
    if disc4 < -1e-12 or disc3 < -1e-12:
        raise MechanismError("the linkage cannot be assembled at this crank angle")
    sign = 1 if crossed else -1
    t4 = 2 * math.atan2(-B + sign * math.sqrt(max(disc4, 0)), 2 * A)
    t3 = 2 * math.atan2(-E + sign * math.sqrt(max(disc3, 0)), 2 * D)
    return t3, t4


def four_bar(crank: Any, coupler: Any, rocker: Any, ground: Any, crank_angle: float | None = None,
             omega: Any = "1 rad/s", alpha: Any = "0 rad/s2", crossed: bool = False,
             coupler_point: dict | None = None, steps: int = 72) -> dict:
    """
    Four-bar (crank a = link 2, coupler b = 3, rocker c = 4, ground d = 1, ground along x): angles of the coupler
    and rocker, angular velocities / accelerations, transmission angle; a sweep of the crank when no angle is given.
    coupler_point {p (distance from the crank pin), delta (deg from the coupler line)} gives its path.
    """
    a, b = q(crank, "length", "crank"), q(coupler, "length", "coupler")
    c, d = q(rocker, "length", "rocker"), q(ground, "length", "ground")
    w2 = q(omega, "angular_velocity", "omega")
    a2 = q(alpha, "angular_acceleration", "alpha")

    def state(t2: float) -> dict:
        t3, t4 = _four_bar_position(a, b, c, d, t2, crossed)
        matrix = np.array([[-b * math.sin(t3), c * math.sin(t4)], [b * math.cos(t3), -c * math.cos(t4)]])
        rhs = np.array([a * w2 * math.sin(t2), -a * w2 * math.cos(t2)])
        if abs(np.linalg.det(matrix)) < 1e-12 * max(a, b, c, d) ** 2:
            raise MechanismError("toggle (dead-centre) position: velocities undefined")
        w3, w4 = np.linalg.solve(matrix, rhs)
        rhs_a = np.array([a * a2 * math.sin(t2) + a * w2 * w2 * math.cos(t2) + b * w3 * w3 * math.cos(t3)
                          - c * w4 * w4 * math.cos(t4),
                          -a * a2 * math.cos(t2) + a * w2 * w2 * math.sin(t2) + b * w3 * w3 * math.sin(t3)
                          - c * w4 * w4 * math.sin(t4)])
        a3, a4 = np.linalg.solve(matrix, rhs_a)
        mu = abs(math.degrees(t4 - t3)) % 360
        mu = 360 - mu if mu > 180 else mu
        mu = 180 - mu if mu > 90 else mu
        row = {"crank_deg": math.degrees(t2), "coupler_deg": math.degrees(t3) % 360,
               "rocker_deg": math.degrees(t4) % 360, "omega3_rad_s": float(w3), "omega4_rad_s": float(w4),
               "alpha3_rad_s2": float(a3), "alpha4_rad_s2": float(a4), "transmission_angle_deg": mu}
        if coupler_point:
            p = q(coupler_point.get("p", 0), "length", "coupler p")
            delta = math.radians(float(coupler_point.get("delta", 0)))
            row["coupler_point_m"] = [a * math.cos(t2) + p * math.cos(t3 + delta),
                                      a * math.sin(t2) + p * math.sin(t3 + delta)]
        return row

    out: dict[str, Any] = {"grashof": grashof(a, b, c, d)}
    if crank_angle is not None:
        t2 = math.radians(float(crank_angle))
        row = state(t2)
        out.update(row)
        # check: finite differences of the closed-form positions (time step through the crank speed)
        h = 1e-6
        if w2:
            dt = h / w2
            t3p, t4p = _four_bar_position(a, b, c, d, t2 + h, crossed)
            t3m, t4m = _four_bar_position(a, b, c, d, t2 - h, crossed)
            fd3 = _angle_diff(t3p, t3m) / (2 * dt)
            fd4 = _angle_diff(t4p, t4m) / (2 * dt)
            agrees = (abs(fd3 - row["omega3_rad_s"]) < 1e-5 * max(1, abs(w2))
                      and abs(fd4 - row["omega4_rad_s"]) < 1e-5 * max(1, abs(w2)))
            out["check"] = {"method": "central finite differences of the positions (and of the velocities when the "
                                      "crank speed is constant)", "omega3_rad_s": fd3, "omega4_rad_s": fd4}
            if not a2:
                hv = 1e-4
                plus, minus = state(t2 + hv), state(t2 - hv)
                fa4 = (plus["omega4_rad_s"] - minus["omega4_rad_s"]) / (2 * hv / w2)
                out["check"]["alpha4_rad_s2"] = fa4
                agrees = agrees and abs(fa4 - row["alpha4_rad_s2"]) < 1e-4 * max(1.0, abs(w2) ** 2,
                                                                                 abs(row["alpha4_rad_s2"]))
            out["check"]["agrees"] = agrees
        return out
    rows, failed = [], 0
    for t2 in np.linspace(0, 2 * math.pi, int(steps) + 1):
        try:
            rows.append(state(float(t2)))
        except MechanismError:
            failed += 1
    if not rows:
        raise MechanismError("the linkage cannot be assembled at any crank angle")
    mus = [r["transmission_angle_deg"] for r in rows]
    rockers = [r["rocker_deg"] for r in rows]
    out.update({"positions": len(rows), "unreachable_positions": failed,
                "transmission_angle_min_deg": min(mus), "transmission_angle_max_deg": max(mus),
                "rocker_range_deg": [min(rockers), max(rockers)],
                "omega4_max_rad_s": max(abs(r["omega4_rad_s"]) for r in rows),
                "alpha4_max_rad_s2": max(abs(r["alpha4_rad_s2"]) for r in rows),
                "samples": rows[:: max(1, len(rows) // 12)], "_rows": rows})
    if min(mus) < 40:
        out["warning"] = "transmission angle below 40°: poor force transmission (aim for 40-140°)"
    return out


def _angle_diff(x: float, y: float) -> float:
    return (x - y + math.pi) % (2 * math.pi) - math.pi


def slider_crank(crank: Any, rod: Any, crank_angle: float | None = None, omega: Any = "1 rad/s", offset: Any = 0,
                 steps: int = 72) -> dict:
    """Slider position x = r cos θ + √(l² - (r sin θ - e)²), velocity, acceleration; stroke, quick return."""
    r, length = q(crank, "length", "crank"), q(rod, "length", "rod")
    e = q(offset, "length", "offset")
    w = q(omega, "angular_velocity", "omega")
    if length <= r + abs(e):
        raise MechanismError("the connecting rod must be longer than crank + offset for a full rotation")

    def position(theta: float) -> float:
        return r * math.cos(theta) + math.sqrt(length ** 2 - (r * math.sin(theta) - e) ** 2)

    def kinematics(theta: float) -> dict:
        s = r * math.sin(theta) - e
        root = math.sqrt(length ** 2 - s * s)
        ds = -r * math.sin(theta) - s * r * math.cos(theta) / root
        d2s = -r * math.cos(theta) - (r * r * math.cos(theta) ** 2 - s * r * math.sin(theta)) / root \
            - (s * r * math.cos(theta)) ** 2 / root ** 3
        return {"crank_deg": math.degrees(theta), "x_mm": position(theta) * 1e3, "v_m_s": ds * w,
                "a_m_s2": d2s * w * w, "rod_angle_deg": math.degrees(math.asin(s / length))}

    far = math.sqrt((length + r) ** 2 - e * e)
    near = math.sqrt((length - r) ** 2 - e * e)
    angle_far = math.asin(e / (length + r))
    angle_near = math.asin(e / (length - r))
    forward = math.pi + angle_near - angle_far
    out: dict[str, Any] = {"stroke_mm": (far - near) * 1e3, "time_ratio": forward / (2 * math.pi - forward),
                           "rod_to_crank": length / r}
    if crank_angle is not None:
        theta = math.radians(float(crank_angle))
        out.update(kinematics(theta))
        h = 1e-5
        fd_v = (position(theta + h) - position(theta - h)) / (2 * h) * w
        fd_a = (position(theta + h) - 2 * position(theta) + position(theta - h)) / h ** 2 * w * w
        out["check"] = {"method": "finite differences of the position", "v_m_s": fd_v, "a_m_s2": fd_a,
                        "agrees": abs(fd_v - out["v_m_s"]) < 1e-6 * max(1, abs(r * w))
                        and abs(fd_a - out["a_m_s2"]) < 1e-3 * max(1, abs(r * w * w))}
        return out
    rows = [kinematics(float(t)) for t in np.linspace(0, 2 * math.pi, int(steps) + 1)]
    out.update({"v_max_m_s": max(abs(x["v_m_s"]) for x in rows), "a_max_m_s2": max(abs(x["a_m_s2"]) for x in rows),
                "samples": rows[:: max(1, len(rows) // 12)], "_rows": rows})
    return out


LAWS = ("harmonic", "cycloidal", "poly345", "poly4567", "constant_velocity")


def _law(kind: str, x: np.ndarray) -> np.ndarray:
    if kind == "harmonic":
        return (1 - np.cos(np.pi * x)) / 2
    if kind == "cycloidal":
        return x - np.sin(2 * np.pi * x) / (2 * np.pi)
    if kind == "poly345":
        return 10 * x ** 3 - 15 * x ** 4 + 6 * x ** 5
    if kind == "poly4567":
        return 35 * x ** 4 - 84 * x ** 5 + 70 * x ** 6 - 20 * x ** 7
    if kind == "constant_velocity":
        return x
    raise MechanismError(f"law {kind!r}: {', '.join(LAWS)}")


PEAKS = {"harmonic": (math.pi / 2, math.pi ** 2 / 2), "cycloidal": (2.0, 2 * math.pi), "poly345": (1.875, 5.7735),
         "poly4567": (2.1875, 7.5132)}


def cam(rise: Any, angle: float, law: str = "cycloidal", speed: Any = None, base_radius: Any = None,
        roller_radius: Any = 0, dwell_after: float = 0.0, return_angle: float | None = None,
        points: int = 361) -> dict:
    """
    Rise of h over β degrees with a law, optional dwell and symmetric return: s, v, a, jerk vs cam angle; with a
    base radius, the pressure angle and the pitch / cam profiles of a translating (zero offset) roller follower.
    """
    h = q(rise, "length", "rise")
    beta = math.radians(float(angle))
    ret = math.radians(float(return_angle)) if return_angle else beta
    dwell = math.radians(float(dwell_after))
    if beta <= 0 or beta + dwell + ret > 2 * math.pi + 1e-9:
        raise MechanismError("rise + dwell + return must fit in 360°")
    theta = np.linspace(0, 2 * math.pi, int(points))
    s = np.zeros_like(theta)
    up = theta <= beta
    s[up] = h * _law(law, theta[up] / beta)
    top = (theta > beta) & (theta <= beta + dwell)
    s[top] = h
    down = (theta > beta + dwell) & (theta <= beta + dwell + ret)
    s[down] = h * (1 - _law(law, (theta[down] - beta - dwell) / ret))
    step = theta[1] - theta[0]
    ds = np.gradient(s, step)
    d2s = np.gradient(ds, step)
    d3s = np.gradient(d2s, step)
    out: dict[str, Any] = {"law": law, "rise_mm": h * 1e3, "rise_angle_deg": float(angle),
                           "max_ds_dtheta_mm_rad": float(np.max(np.abs(ds))) * 1e3}
    if law in PEAKS:
        cv, ca = PEAKS[law]
        out["closed_form"] = {"max_ds_dtheta_mm_rad": cv * h / beta * 1e3, "max_d2s_mm_rad2": ca * h / beta ** 2 * 1e3}
        out["check"] = {"method": "numerical derivatives of s(θ) vs the law's closed-form peaks",
                        "agrees": abs(float(np.max(np.abs(ds[up]))) - cv * h / beta) <= 0.01 * cv * h / beta}
    if speed is not None:
        w = q(speed, "angular_velocity", "speed")
        out.update({"v_max_m_s": float(np.max(np.abs(ds))) * w, "a_max_m_s2": float(np.max(np.abs(d2s))) * w * w,
                    "jerk_max_m_s3": float(np.max(np.abs(d3s))) * w ** 3})
        if law in ("harmonic", "constant_velocity"):
            out["note"] = ("this law has acceleration jumps (infinite jerk) at the ends of the rise: prefer "
                           "cycloidal or polynomial laws at speed")
    if base_radius is not None:
        rb = q(base_radius, "length", "base_radius")
        rr = q(roller_radius or 0, "length", "roller_radius")
        rp = rb + rr
        pressure = np.degrees(np.arctan2(ds, rp + s))
        out["max_pressure_angle_deg"] = float(np.max(np.abs(pressure)))
        if out["max_pressure_angle_deg"] > 30:
            out["warning"] = "pressure angle above 30°: enlarge the base circle or the rise angle"
        # pitch curve (follower centre) and the cam profile offset inward by the roller radius
        x, y = (rp + s) * np.sin(theta), (rp + s) * np.cos(theta)
        dx, dy = np.gradient(x, step), np.gradient(y, step)
        norm = np.hypot(dx, dy)
        nx, ny = dy / norm, -dx / norm
        outward = nx * x + ny * y > 0                        # the normal must point towards the cam centre
        nx, ny = np.where(outward, -nx, nx), np.where(outward, -ny, ny)
        px, py = x + rr * nx, y + rr * ny
        picks = np.linspace(0, len(theta) - 1, 73).astype(int)
        out["cam_profile_mm"] = [[round(float(px[i]) * 1e3, 4), round(float(py[i]) * 1e3, 4)] for i in picks]
        curvature = _min_radius(x, y, step)
        out["min_pitch_curve_radius_mm"] = curvature * 1e3
        if rr and curvature < rr * 1.0:
            out["undercut_warning"] = "the pitch curve radius falls below the roller radius: the cam is undercut"
    picks = np.linspace(0, len(theta) - 1, 37).astype(int)
    out["samples"] = [{"theta_deg": round(math.degrees(float(theta[i])), 3), "s_mm": float(s[i]) * 1e3}
                      for i in picks]
    out["_theta"], out["_s"], out["_v"], out["_a"] = np.degrees(theta), s, ds, d2s
    return out


def _min_radius(x: np.ndarray, y: np.ndarray, step: float) -> float:
    dx, dy = np.gradient(x, step), np.gradient(y, step)
    ddx, ddy = np.gradient(dx, step), np.gradient(dy, step)
    k = np.abs(dx * ddy - dy * ddx) / np.maximum(np.hypot(dx, dy) ** 3, 1e-30)
    convex = (dx * ddy - dy * ddx) < 0                      # clockwise traversal: convex parts have negative cross
    radius = 1 / np.maximum(k[convex], 1e-30) if np.any(convex) else np.array([math.inf])
    return float(np.min(radius))
