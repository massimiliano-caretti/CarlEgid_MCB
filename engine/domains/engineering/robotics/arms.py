"""
Robot arms on a Denavit-Hartenberg model (standard convention): forward kinematics with the end pose as position and
roll / pitch / yaw, the geometric Jacobian, manipulability and singularities, numerical inverse kinematics (damped
least squares from several starting points, inside the joint limits), the reachable workspace sampled inside the
limits, static joint torques of a planar arm under gravity (motor choice) and the grip force of a friction gripper.

A model is a list of rows {a, alpha, d, theta, joint: revolute | prismatic, limits: [low, high]}: lengths with a
unit or in metres, angles in degrees (theta is the joint offset); joint values are degrees for revolute joints and
lengths for prismatic ones. Forward kinematics is checked against engine/domains/engineering/mechanics/dynamics.dh_chain, the inverse
kinematics by forward kinematics of the solution.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from engine.core.checks import unverified_check
from engine.domains.engineering.mechanics import units
from engine.domains.engineering.mechanics.units import G0, q
from engine.domains.engineering.robotics import RoboticsError
from engine.domains.engineering.robotics.mobile import angle

MAX_JOINTS = 12


def _model(dh: Sequence[dict]) -> list[dict]:
    if not dh or len(dh) > MAX_JOINTS:
        raise RoboticsError(f"dh: 1 to {MAX_JOINTS} rows {{a, alpha, d, theta, joint, limits}}")
    rows = []
    for i, row in enumerate(dh):
        kind = str(row.get("joint") or row.get("type") or "revolute").lower()
        if kind not in ("revolute", "prismatic"):
            raise RoboticsError(f"row {i + 1}: joint revolute or prismatic")
        prismatic = kind == "prismatic"
        limits = row.get("limits")
        if limits is not None:
            if len(limits) != 2:
                raise RoboticsError(f"row {i + 1}: limits [low, high]")
            low, high = ((q(limits[0], "length", f"J{i + 1} low"), q(limits[1], "length", f"J{i + 1} high"))
                         if prismatic else (angle(limits[0], "limit"), angle(limits[1], "limit")))
            if low > high:
                raise RoboticsError(f"row {i + 1}: the low limit is above the high limit")
        else:
            low, high = (0.0, 1.0) if prismatic else (-math.pi, math.pi)
        rows.append({"a": q(row.get("a", 0), "length", f"a{i + 1}"), "alpha": angle(row.get("alpha", 0), "alpha"),
                     "d": q(row.get("d", 0), "length", f"d{i + 1}"), "theta": angle(row.get("theta", 0), "theta"),
                     "prismatic": prismatic, "low": low, "high": high, "limited": limits is not None})
    return rows


def _joints(model: list[dict], joints: Sequence[Any] | None) -> np.ndarray:
    if joints is None:
        return np.zeros(len(model))
    if len(joints) != len(model):
        raise RoboticsError(f"one joint value per row ({len(model)})")
    return np.array([q(v, "length", f"q{i + 1}") if row["prismatic"] else angle(v, f"q{i + 1}")
                     for i, (row, v) in enumerate(zip(model, joints))])


def _frames(model: list[dict], qs: np.ndarray) -> list[np.ndarray]:
    total = np.eye(4)
    frames = [total]
    for row, value in zip(model, qs):
        theta = row["theta"] + (0.0 if row["prismatic"] else value)
        d = row["d"] + (value if row["prismatic"] else 0.0)
        ct, st, ca, sa = math.cos(theta), math.sin(theta), math.cos(row["alpha"]), math.sin(row["alpha"])
        step = np.array([[ct, -st * ca, st * sa, row["a"] * ct], [st, ct * ca, -ct * sa, row["a"] * st],
                         [0, sa, ca, d], [0, 0, 0, 1]])
        total = total @ step
        frames.append(total)
    return frames


def _jacobian(model: list[dict], qs: np.ndarray) -> np.ndarray:
    frames = _frames(model, qs)
    end = frames[-1][:3, 3]
    columns = []
    for row, frame in zip(model, frames[:-1]):
        z, origin = frame[:3, 2], frame[:3, 3]
        columns.append(np.concatenate([z, np.zeros(3)]) if row["prismatic"]
                       else np.concatenate([np.cross(z, end - origin), z]))
    return np.array(columns).T


def rpy(rotation: np.ndarray) -> list[float]:
    """Roll, pitch, yaw (Z-Y-X, degrees) of a rotation matrix."""
    pitch = math.asin(max(-1.0, min(1.0, -rotation[2, 0])))
    if abs(math.cos(pitch)) < 1e-9:                     # gimbal lock: yaw set to 0
        return [math.degrees(math.atan2(-rotation[1, 2], rotation[1, 1])), math.degrees(pitch), 0.0]
    return [math.degrees(math.atan2(rotation[2, 1], rotation[2, 2])), math.degrees(pitch),
            math.degrees(math.atan2(rotation[1, 0], rotation[0, 0]))]


def rotation_rpy(roll: float, pitch: float, yaw: float) -> np.ndarray:
    """Rotation matrix of roll, pitch, yaw in RADIANS (Z-Y-X)."""
    cr, sr, cp, sp, cy, sy = (math.cos(roll), math.sin(roll), math.cos(pitch), math.sin(pitch), math.cos(yaw),
                              math.sin(yaw))
    return np.array([[cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr],
                     [sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr],
                     [-sp, cp * sr, cp * cr]])


def _mechanics_check(model: list[dict], qs: np.ndarray) -> list[float]:
    """End position by engine/domains/engineering/mechanics dh_chain (its inputs are not recorded twice)."""
    from engine.domains.engineering.mechanics.dynamics import dh_chain

    rows = [{"a": row["a"], "d": row["d"] + (value if row["prismatic"] else 0.0),
             "alpha": math.degrees(row["alpha"]),
             "theta": math.degrees(row["theta"] + (0.0 if row["prismatic"] else value))}
            for row, value in zip(model, qs)]
    with units.recording():
        return dh_chain(rows)["end_position_m"]


def forward(dh: Sequence[dict], joints: Sequence[Any] | None = None) -> dict:
    """End-effector pose and the origins of every frame."""
    model = _model(dh)
    qs = _joints(model, joints)
    frames = _frames(model, qs)
    end = frames[-1]
    other = np.array(_mechanics_check(model, qs))
    outside = [i + 1 for i, (row, v) in enumerate(zip(model, qs)) if row["limited"] and not row["low"] <= v <= row["high"]]
    result = {"end_position_m": end[:3, 3].tolist(), "end_rpy_deg": rpy(end[:3, :3]),
              "rotation": end[:3, :3].tolist(), "frame_origins_m": [f[:3, 3].tolist() for f in frames],
              "check": {"method": "engine/mechanics dh_chain on the same model",
                        "agrees": bool(np.allclose(other, end[:3, 3], atol=1e-9))}}
    if outside:
        result["warning"] = f"joints outside their limits: {outside}"
    return result


def manipulability(dh: Sequence[dict], joints: Sequence[Any] | None = None) -> dict:
    """Yoshikawa manipulability, singular values and condition number of the Jacobian at a configuration."""
    model = _model(dh)
    qs = _joints(model, joints)
    jac = _jacobian(model, qs)
    linear = jac[:3]
    values = np.linalg.svd(linear, compute_uv=False)
    reach = sum(abs(r["a"]) + abs(r["d"]) for r in model) or 1.0
    index = float(np.prod(values))                     # Yoshikawa: product of the singular values
    gram = linear @ linear.T if linear.shape[1] >= 3 else linear.T @ linear
    rank = int(np.sum(values > 1e-9 * reach))
    result = {"jacobian": jac.tolist(), "singular_values_position": values.tolist(),
              "manipulability_position": index, "rank_position": rank,
              "condition_number": float(values[0] / values[-1]) if values[-1] > 1e-12 else "infinite",
              "singular": bool(values[-1] < 1e-6 * reach),
              "check": {"method": "sqrt(det(J Jt)) (or sqrt(det(Jt J)) with fewer than 3 joints)",
                        "agrees": abs(math.sqrt(max(0.0, float(np.linalg.det(gram)))) - index)
                        <= 1e-9 * max(1.0, index)}}
    if result["singular"]:
        result["warning"] = ("near a singularity: some Cartesian directions cannot be moved, joint speeds blow up "
                             "nearby; plan around this configuration")
    return result


def _rotation_error(target: np.ndarray, current: np.ndarray) -> np.ndarray:
    error = target @ current.T
    return 0.5 * np.array([error[2, 1] - error[1, 2], error[0, 2] - error[2, 0], error[1, 0] - error[0, 1]])


def inverse(dh: Sequence[dict], position: Sequence[Any], orientation_rpy: Sequence[Any] | None = None,
            initial: Sequence[Any] | None = None, restarts: int = 12, tolerance: Any = "0.01 mm",
            seed: int = 0) -> dict:
    """
    Joint values reaching a position (and an orientation as roll, pitch, yaw in degrees, when given): damped least
    squares from the initial guess and from random starts inside the limits; every distinct solution found is listed.
    """
    model = _model(dh)
    target = np.array([q(v, "length", axis) for v, axis in zip(position, "xyz")])
    if len(target) != 3:
        raise RoboticsError("position [x, y, z]")
    goal_rot = None
    if orientation_rpy is not None:
        r, p, y = (angle(v, n) for v, n in zip(orientation_rpy, ("roll", "pitch", "yaw")))
        goal_rot = rotation_rpy(r, p, y)
    tol = q(tolerance, "length", "tolerance")
    low = np.array([row["low"] for row in model])
    high = np.array([row["high"] for row in model])
    rng = np.random.default_rng(int(seed))
    starts = [_joints(model, initial) if initial is not None else np.clip(np.zeros(len(model)), low, high)]
    starts += [rng.uniform(low, high) for _ in range(max(0, int(restarts)))]
    solutions: list[dict] = []
    best = None
    for start in starts:
        qs = start.copy()
        for _ in range(400):
            frame = _frames(model, qs)[-1]
            error = target - frame[:3, 3]
            jac = _jacobian(model, qs)
            if goal_rot is not None:
                error = np.concatenate([error, _rotation_error(goal_rot, frame[:3, :3])])
            else:
                jac = jac[:3]
            if np.linalg.norm(error[:3]) < tol and (goal_rot is None or np.linalg.norm(error[3:]) < 1e-6):
                break
            damping = 1e-3
            step = jac.T @ np.linalg.solve(jac @ jac.T + damping ** 2 * np.eye(len(error)), error)
            qs = np.clip(qs + step, low, high)
        frame = _frames(model, qs)[-1]
        pos_err = float(np.linalg.norm(target - frame[:3, 3]))
        rot_err = float(np.linalg.norm(_rotation_error(goal_rot, frame[:3, :3]))) if goal_rot is not None else 0.0
        if best is None or (pos_err, rot_err) < best[0]:
            best = ((pos_err, rot_err), qs.copy())
        if pos_err < tol and rot_err < 1e-5:
            shown = [float(v) if row["prismatic"] else math.degrees(v) for row, v in zip(model, qs)]
            if not any(np.allclose(shown, s["joints"], atol=1e-3) for s in solutions):
                solutions.append({"joints": shown, "position_error_m": pos_err})
    if not solutions:
        (pos_err, rot_err), qs = best
        return {"reached": False, "closest_joints": [float(v) if row["prismatic"] else math.degrees(v)
                                                     for row, v in zip(model, qs)],
                "position_error_m": pos_err, "orientation_error": rot_err,
                "warning": "the target is out of reach (or outside the joint limits) for this model"}
    first = solutions[0]["joints"]
    check = np.array(_mechanics_check(model, _joints(model, first)))
    return {"reached": True, "solutions": solutions[:8], "solutions_found": len(solutions),
            "units": "degrees for revolute joints, metres for prismatic ones",
            "check": {"method": "forward kinematics of the first solution (engine/mechanics dh_chain)",
                      "position_error_m": float(np.linalg.norm(check - target)),
                      "agrees": bool(np.linalg.norm(check - target) < max(tol, 1e-9) * 1.01)}}


def workspace(dh: Sequence[dict], samples: int = 4000, seed: int = 0) -> dict:
    """End positions of random configurations inside the joint limits: reach, bounding box."""
    model = _model(dh)
    count = max(100, min(int(samples), 50_000))
    rng = np.random.default_rng(int(seed))
    low = np.array([row["low"] for row in model])
    high = np.array([row["high"] for row in model])
    points = np.array([_frames(model, rng.uniform(low, high))[-1][:3, 3] for _ in range(count)])
    distance = np.linalg.norm(points, axis=1)
    horizontal = np.linalg.norm(points[:, :2], axis=1)
    # each joint moves the next frame by at most sqrt(a^2 + |d + q|^2): |d| + max|q| for a prismatic joint
    bound = sum(math.hypot(r["a"], abs(r["d"]) + (max(abs(r["low"]), abs(r["high"])) if r["prismatic"] else 0))
                for r in model)
    return {"samples": count, "max_reach_m": float(distance.max()), "min_reach_m": float(distance.min()),
            "max_horizontal_reach_m": float(horizontal.max()), "bounding_box_m": {
                "min": points.min(axis=0).tolist(), "max": points.max(axis=0).tolist()},
            "note": "sampled: the true extremes can be slightly larger than the sampled ones",
            "_points": points,
            "check": {"method": "no sample beyond the sum of the link lengths", "bound_m": bound,
                      "agrees": bool(distance.max() <= bound + 1e-9)}}


def arm_statics(lengths: Sequence[Any], angles: Sequence[Any], link_masses: Sequence[Any] | None = None,
                payload: Any = 0, motor_masses: Sequence[Any] | None = None, gear_ratio: float | None = None,
                gear_efficiency: float = 0.9) -> dict:
    """
    Holding torques of a planar arm in a vertical plane (relative joint angles in degrees from the horizontal):
    uniform links, a motor mass at each distal joint, a payload at the tip. With gear_ratio, the motor torque.
    """
    links = [q(v, "length", f"L{i + 1}") for i, v in enumerate(lengths)]
    n = len(links)
    rel = [angle(a, f"theta{i + 1}") for i, a in enumerate(angles)]
    if len(rel) != n:
        raise RoboticsError("one angle per link")
    masses = [q(m, "mass", f"m_link{i + 1}") for i, m in enumerate(link_masses or [0] * n)]
    motors = [q(m, "mass", f"m_motor{i + 2}") for i, m in enumerate(motor_masses or [0] * (n - 1))]
    tip = q(payload, "mass", "payload")
    if len(masses) != n or len(motors) != n - 1:
        raise RoboticsError("link_masses: one per link; motor_masses: one per joint after the first")
    torques = _torques(links, rel, masses, motors, tip)
    total_weight = (sum(masses) + sum(motors) + tip) * G0
    centre = _centre_x(links, rel, masses, motors, tip)
    result = {"holding_torques_Nm": torques, "worst_joint": int(np.argmax(np.abs(torques))) + 1,
              "check": {"method": "joint 1 torque = total weight x horizontal distance of the centre of mass",
                        "agrees": abs(total_weight * centre - torques[0]) <= 1e-9 * max(1, abs(torques[0]))}}
    stretched = _torques(links, [0.0] * n, masses, motors, tip)
    result["worst_case_horizontal_Nm"] = stretched
    if gear_ratio:
        result["motor_torque_Nm"] = [abs(t) / float(gear_ratio) / float(gear_efficiency) for t in stretched]
        result["note"] = "motor torques for the arm stretched horizontally (the worst static case), before dynamics"
    return result


def _points(links: list[float], rel: list[float], masses: list[float], motors: list[float],
            tip: float) -> tuple[list[float], list[tuple[int, float, float]]]:
    """Joint x positions and the point weights (index of the link carrying it, x, weight) of a planar arm."""
    n = len(links)
    phi, x = 0.0, 0.0
    points: list[tuple[int, float, float]] = []          # (index of the link carrying it, x, weight)
    xs = []
    for i in range(n):
        phi += rel[i]
        xs.append(x)
        points.append((i, x + links[i] / 2 * math.cos(phi), masses[i] * G0))
        x += links[i] * math.cos(phi)
        if i < n - 1:
            points.append((i, x, motors[i] * G0))
    points.append((n - 1, x, tip * G0))
    return xs, points


def _torques(links: list[float], rel: list[float], masses: list[float], motors: list[float],
             tip: float) -> list[float]:
    """Gravity torque at each joint from the masses beyond it (horizontal lever arms)."""
    xs, points = _points(links, rel, masses, motors, tip)
    return [sum(w * (px - xs[k]) for i, px, w in points if i >= k) for k in range(len(links))]


def _centre_x(links: list[float], rel: list[float], masses: list[float], motors: list[float], tip: float) -> float:
    """Horizontal position of the centre of mass, from the absolute angles summed independently."""
    absolute = np.cumsum(rel)
    ends = np.concatenate([[0.0], np.cumsum(np.array(links) * np.cos(absolute))])
    moment = sum(m * (ends[i] + ends[i + 1]) / 2 for i, m in enumerate(masses))
    moment += sum(m * ends[i + 1] for i, m in enumerate(motors)) + tip * ends[-1]
    total = sum(masses) + sum(motors) + tip
    return moment / total if total else 0.0


def gripper_force(mass: Any, friction_coefficient: float, fingers: int = 2, acceleration: Any = 0,
                  safety_factor: float = 2.0) -> dict:
    """Normal force per finger of a friction grip holding an object lifted vertically."""
    m = q(mass, "mass", "mass")
    a = q(acceleration, "acceleration", "acceleration")
    mu, n = float(friction_coefficient), int(fingers)
    if mu <= 0 or n < 2:
        raise RoboticsError("friction coefficient > 0 and at least two fingers")
    force = m * (G0 + a) * float(safety_factor) / (mu * n)
    return {"force_per_finger_N": force, "total_squeeze_N": force * n, "load_N": m * (G0 + a),
            # friction / safety factor = load is the formula of the force itself
            "check": unverified_check("friction grip closed form; no second method")}
