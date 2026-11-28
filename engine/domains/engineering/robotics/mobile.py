"""
Wheeled ground robots: kinematics of the common drives, wheel odometry, drive motor and battery sizing.

  diff_drive   differential drive (also skid-steer and tracks, with a slip factor on the track width): wheel speeds
               <-> body speed and turn rate, turning radius
  ackermann    car-like steering: turning radius <-> steering angle, inner / outer wheel angles
  mecanum      four mecanum (or X-arranged omni) wheels: wheel speeds <-> vx, vy, yaw rate
  odometry     pose from cumulative encoder ticks of a differential drive (exact arc integration)
  drive_sizing torque, speed and power per driven wheel for a mass, slope, acceleration and top speed, traction check
  battery      runtime from capacity and average power, average and peak current, C-rate

Every result carries a "check" computed another way (a round trip through the inverse kinematics, a closed form).
"""

from __future__ import annotations

import math
from typing import Any, Sequence

from engine.core.checks import unverified_check
from engine.domains.engineering.mechanics.units import G0, q, q_opt
from engine.domains.engineering.robotics import RoboticsError


def angle(value: Any, name: str) -> float:
    """An angle in radians: a bare number is in DEGREES (as robot specifications give it), a string carries its unit."""
    if isinstance(value, (int, float)):
        return math.radians(float(value))
    return q(value, "angle", name)


def _close(a: float, b: float, scale: float = 1.0) -> bool:
    return abs(a - b) <= 1e-9 * max(1.0, abs(scale), abs(a), abs(b))


# --------------------------------------------------------------------------- #
# Kinematics
# --------------------------------------------------------------------------- #

def diff_drive(wheel_radius: Any, track_width: Any, left: Any = None, right: Any = None, v: Any = None,
               omega: Any = None, slip_factor: float = 1.0) -> dict:
    """
    Differential drive. Give the wheel speeds (left, right as angular velocities: '120 rpm', '5 rad/s') or the body
    speed v and turn rate omega. slip_factor >= 1 widens the effective track for skid-steer and tracked robots.
    """
    r = q(wheel_radius, "length", "wheel_radius")
    width = q(track_width, "length", "track_width") * float(slip_factor)
    if r <= 0 or width <= 0 or slip_factor < 1:
        raise RoboticsError("wheel radius and track width must be positive, slip_factor >= 1")
    if left is not None and right is not None:
        wl, wr = q(left, "angular_velocity", "left"), q(right, "angular_velocity", "right")
        speed, rate = r * (wr + wl) / 2, r * (wr - wl) / width
    elif v is not None and omega is not None:
        speed, rate = q(v, "velocity", "v"), q(omega, "angular_velocity", "omega")
        wl, wr = (speed - rate * width / 2) / r, (speed + rate * width / 2) / r
    else:
        raise RoboticsError("give left and right wheel speeds, or v and omega")
    back_v, back_w = r * (wr + wl) / 2, r * (wr - wl) / width
    radius = math.inf if abs(rate) < 1e-12 else speed / rate
    return {"v_m_s": speed, "omega_rad_s": rate, "omega_deg_s": math.degrees(rate),
            "turning_radius_m": radius if math.isfinite(radius) else "straight line",
            "left_wheel_rad_s": wl, "right_wheel_rad_s": wr, "left_wheel_rpm": wl * 60 / (2 * math.pi),
            "right_wheel_rpm": wr * 60 / (2 * math.pi), "effective_track_m": width,
            "check": {"method": "round trip through the inverse kinematics",
                      "agrees": _close(back_v, speed) and _close(back_w, rate)}}


def ackermann(wheelbase: Any, track_width: Any, steering_angle: Any = None, radius: Any = None,
              max_steering_angle: Any = None) -> dict:
    """Car-like steering (bicycle model, radius to the rear-axle centre): give steering_angle or radius."""
    length = q(wheelbase, "length", "wheelbase")
    track = q(track_width, "length", "track_width")
    if steering_angle is not None:
        delta = angle(steering_angle, "steering_angle")
        if abs(delta) < 1e-9:
            raise RoboticsError("a zero steering angle drives straight")
        r = length / math.tan(abs(delta))
    elif radius is not None:
        r = q(radius, "length", "radius")
        delta = math.atan(length / r)
    else:
        raise RoboticsError("give steering_angle or radius")
    if r <= track / 2:
        raise RoboticsError("the radius is inside the inner wheel: not reachable with Ackermann steering")
    inner, outer = math.atan(length / (r - track / 2)), math.atan(length / (r + track / 2))
    result = {"radius_rear_axle_m": r, "steering_angle_deg": math.degrees(abs(delta)),
              "inner_wheel_deg": math.degrees(inner), "outer_wheel_deg": math.degrees(outer),
              "turning_circle_diameter_m": 2 * math.hypot(r + track / 2, length),
              "check": {"method": "Ackermann condition cot(outer) - cot(inner) = track / wheelbase",
                        "agrees": _close(1 / math.tan(outer) - 1 / math.tan(inner), track / length)}}
    if max_steering_angle is not None:
        limit = angle(max_steering_angle, "max_steering_angle")
        result["minimum_radius_m"] = length / math.tan(limit)
        if inner > limit:
            result["warning"] = "the inner wheel angle exceeds the maximum steering angle"
    return result


def mecanum(wheel_radius: Any, half_length: Any, half_width: Any, wheels: Sequence[Any] | None = None,
            vx: Any = None, vy: Any = None, omega: Any = None) -> dict:
    """
    Four mecanum wheels (front-left, front-right, rear-left, rear-right, rollers in the usual X pattern seen from
    above); half_length / half_width = distances of the wheel contact from the centre. Give wheels [4 speeds] or vx,
    vy, omega (x forward, y left, counter-clockwise positive).
    """
    r = q(wheel_radius, "length", "wheel_radius")
    k = q(half_length, "length", "half_length") + q(half_width, "length", "half_width")

    def inverse(a: float, b: float, w: float) -> list[float]:
        return [(a - b - k * w) / r, (a + b + k * w) / r, (a + b - k * w) / r, (a - b + k * w) / r]

    if wheels is not None:
        if len(wheels) != 4:
            raise RoboticsError("four wheel speeds: front-left, front-right, rear-left, rear-right")
        speeds = [q(w, "angular_velocity", f"wheel{i + 1}") for i, w in enumerate(wheels)]
        fl, fr, rl, rr = speeds
        a, b, w = r / 4 * (fl + fr + rl + rr), r / 4 * (-fl + fr + rl - rr), r / (4 * k) * (-fl + fr - rl + rr)
    elif vx is not None or vy is not None or omega is not None:
        a, b = q(vx or 0, "velocity", "vx"), q(vy or 0, "velocity", "vy")
        w = q(omega or 0, "angular_velocity", "omega")
        speeds = inverse(a, b, w)
    else:
        raise RoboticsError("give wheels [fl, fr, rl, rr] or vx, vy, omega")
    back = inverse(a, b, w)
    return {"vx_m_s": a, "vy_m_s": b, "omega_rad_s": w, "speed_m_s": math.hypot(a, b),
            "direction_deg": math.degrees(math.atan2(b, a)),
            "wheels_rad_s": dict(zip(("front_left", "front_right", "rear_left", "rear_right"), speeds)),
            "wheels_rpm": dict(zip(("front_left", "front_right", "rear_left", "rear_right"),
                                   [s * 60 / (2 * math.pi) for s in speeds])),
            "check": {"method": "round trip through the inverse kinematics (exact for consistent wheel speeds)",
                      "agrees": all(_close(x, y) for x, y in zip(back, speeds)),
                      "note": "wheel speeds that disagree are averaged in the least-squares sense: they mean slip"}}


def odometry(wheel_radius: Any, track_width: Any, ticks_per_revolution: int, left_ticks: Sequence[float],
             right_ticks: Sequence[float], x0: Any = 0, y0: Any = 0, theta0: Any = 0) -> dict:
    """Pose of a differential drive from CUMULATIVE encoder counts (exact arc integration between samples)."""
    r = q(wheel_radius, "length", "wheel_radius")
    width = q(track_width, "length", "track_width")
    if len(left_ticks) != len(right_ticks) or len(left_ticks) < 2:
        raise RoboticsError("left_ticks and right_ticks: the same number of cumulative samples (at least 2)")
    per_tick = 2 * math.pi * r / float(ticks_per_revolution)
    x, y, theta = q(x0, "length", "x0"), q(y0, "length", "y0"), angle(theta0, "theta0")
    start_theta = theta
    poses = [[x, y, math.degrees(theta)]]
    distance = 0.0
    for i in range(1, len(left_ticks)):
        dl = (float(left_ticks[i]) - float(left_ticks[i - 1])) * per_tick
        dr = (float(right_ticks[i]) - float(right_ticks[i - 1])) * per_tick
        ds, dtheta = (dl + dr) / 2, (dr - dl) / width
        if abs(dtheta) < 1e-12:
            x += ds * math.cos(theta)
            y += ds * math.sin(theta)
        else:
            radius = ds / dtheta
            x += radius * (math.sin(theta + dtheta) - math.sin(theta))
            y -= radius * (math.cos(theta + dtheta) - math.cos(theta))
        theta += dtheta
        distance += abs(ds)
        poses.append([x, y, math.degrees(theta)])
    total_heading = ((float(right_ticks[-1]) - float(right_ticks[0])) - (float(left_ticks[-1]) - float(left_ticks[0]))
                     ) * per_tick / width
    picks = sorted({round(i * (len(poses) - 1) / 20) for i in range(21)})
    return {"final_pose": {"x_m": x, "y_m": y, "theta_deg": math.degrees(theta)},
            "distance_travelled_m": distance, "metres_per_tick": per_tick,
            "poses": [poses[i] for i in picks], "_poses": poses,
            "check": {"method": "total heading change from the tick totals alone",
                      "agrees": _close(theta - start_theta, total_heading)}}


# --------------------------------------------------------------------------- #
# Sizing
# --------------------------------------------------------------------------- #

def drive_sizing(mass: Any, wheel_radius: Any, driven_wheels: int, max_speed: Any, acceleration: Any = "0.5 m/s2",
                 slope: Any = 0, rolling_coefficient: float = 0.015, efficiency: float = 0.8,
                 friction_coefficient: float = 0.7, total_wheels: int | None = None,
                 safety_factor: float = 1.5) -> dict:
    """Torque, speed and power for each driven wheel (slope as an angle in degrees or '%' grade)."""
    m = q(mass, "mass", "mass")
    r = q(wheel_radius, "length", "wheel_radius")
    v = q(max_speed, "velocity", "max_speed")
    a = q(acceleration, "acceleration", "acceleration")
    if isinstance(slope, str) and slope.strip().endswith("%"):
        theta = math.atan(float(slope.strip()[:-1].replace(",", ".")) / 100)
    else:
        theta = angle(slope, "slope")
    n = int(driven_wheels)
    if n < 1 or not 0 < efficiency <= 1:
        raise RoboticsError("at least one driven wheel, efficiency in (0, 1]")
    rolling = m * G0 * rolling_coefficient * math.cos(theta)
    grade = m * G0 * math.sin(theta)
    inertial = m * a
    force = rolling + grade + inertial
    cruise_force = rolling + grade
    torque = force * r / n
    wheel_speed = v / r
    peak_power = force * v / n / efficiency                # accelerating at top speed: the worst case
    cruise_power = cruise_force * v / n / efficiency
    result = {"traction_force_N": force, "forces_N": {"rolling": rolling, "grade": grade, "acceleration": inertial},
              "torque_per_wheel_Nm": torque, "torque_with_safety_factor_Nm": torque * safety_factor,
              "wheel_speed_rpm": wheel_speed * 60 / (2 * math.pi), "wheel_speed_rad_s": wheel_speed,
              "peak_power_per_motor_W": peak_power, "cruise_power_per_motor_W": cruise_power,
              # torque x wheel speed is force x speed again: not a verification
              "check": unverified_check("traction force closed form; no second method")}
    wheels = int(total_wheels or n)
    available = friction_coefficient * m * G0 * math.cos(theta) * n / wheels
    result["traction_available_N"] = available
    if force > available:
        result["warning"] = ("the wheels would slip: the driven wheels carry too little weight for this slope / "
                             "acceleration (more driven wheels, more grip or less acceleration)")
    return result


def battery(average_power: Any, capacity_Wh: float | None = None, capacity_Ah: float | None = None,
            voltage_V: float | None = None, usable_fraction: float = 0.8, efficiency: float = 0.9,
            peak_power: Any = None) -> dict:
    """Runtime from the battery capacity (Wh, or Ah with the nominal voltage) and the average power drawn."""
    power = q(average_power, "power", "average_power")
    if capacity_Wh is None:
        if capacity_Ah is None or voltage_V is None:
            raise RoboticsError("give capacity_Wh, or capacity_Ah and voltage_V")
        capacity_Wh = float(capacity_Ah) * float(voltage_V)
    energy = float(capacity_Wh) * float(usable_fraction) * float(efficiency)
    if power <= 0 or energy <= 0:
        raise RoboticsError("power and capacity must be positive")
    hours = energy / power
    result = {"usable_energy_Wh": energy, "runtime_h": hours, "runtime_min": hours * 60,
              "check": unverified_check("runtime = usable energy / power; no second method")}
    if voltage_V:
        current = power / float(voltage_V) / float(efficiency)
        result["average_current_A"] = current
        if capacity_Ah or capacity_Wh:
            ah = float(capacity_Ah) if capacity_Ah else float(capacity_Wh) / float(voltage_V)
            result["average_C_rate"] = current / ah
            peak = q_opt(peak_power, "power", "peak_power")
            if peak:
                result["peak_current_A"] = peak / float(voltage_V) / float(efficiency)
                result["peak_C_rate"] = result["peak_current_A"] / ah
    return result
