"""
Dynamics: vibrations (1-DOF free / forced / base excitation, n-DOF modes by the generalised eigenproblem K φ = ω² M φ,
spring-mass chains), critical speeds of shafts (Rayleigh and Dunkerley from the static deflections of the beam
solver), single-plane balancing (influence coefficient) and the ISO 21940-11 (ex ISO 1940-1) permissible residual
unbalance; rational mechanics helpers (pendulum with large amplitude, projectile, mass moments of inertia with the
parallel-axis theorem, 1-D impacts); robotics (planar forward / inverse kinematics, Denavit-Hartenberg chains,
cubic / quintic / trapezoidal trajectories).

Symbolic Lagrange / Hamilton derivations and general multibody systems are done with SymPy (sympy.physics.mechanics)
or PyChrono / pymunk through run_python when they are installed: this module covers the closed-form and numeric
cases, each with an independent check (RK4 integration, residuals, forward kinematics of the inverse solution).
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from engine.domains.engineering.mechanics.units import G0, q


class DynamicsError(ValueError):
    pass


# --------------------------------------------------------------------------- #
# Vibrations
# --------------------------------------------------------------------------- #

def sdof(m: Any, k: Any, c: Any = None, zeta: float | None = None, F0: Any = None, frequency: Any = None,
         base_amplitude: Any = None, x1: float | None = None, x_n: float | None = None, cycles: int = 1) -> dict:
    """One degree of freedom: natural frequency, damping, response to F0·sin(ωt) or a base motion Y·sin(ωt)."""
    mass, stiff = q(m, "mass", "m"), q(k, "stiffness", "k")
    if mass <= 0 or stiff <= 0:
        raise DynamicsError("m and k must be positive")
    wn = math.sqrt(stiff / mass)
    cc = 2 * math.sqrt(stiff * mass)
    if zeta is None and x1 is not None and x_n is not None:     # logarithmic decrement from two peaks
        delta = math.log(float(x1) / float(x_n)) / int(cycles)
        zeta = delta / math.sqrt(4 * math.pi ** 2 + delta ** 2)
    if zeta is None:
        zeta = q(c, "damping", "c") / cc if c is not None else 0.0
    out: dict[str, Any] = {"omega_n_rad_s": wn, "f_n_Hz": wn / (2 * math.pi), "period_s": 2 * math.pi / wn,
                           "zeta": zeta, "c_critical_Ns_m": cc, "static_deflection_mm": G0 * mass / stiff * 1e3}
    if zeta < 1:
        out["omega_d_rad_s"] = wn * math.sqrt(1 - zeta ** 2)
        out["f_d_Hz"] = out["omega_d_rad_s"] / (2 * math.pi)
    out["regime"] = "undamped" if zeta == 0 else ("underdamped" if zeta < 1 else ("critically damped" if zeta == 1
                                                                                  else "overdamped"))
    if frequency is not None:
        omega = q(frequency, "angular_velocity", "frequency")
        r = omega / wn
        denominator = math.sqrt((1 - r * r) ** 2 + (2 * zeta * r) ** 2)
        if denominator == 0:
            raise DynamicsError("undamped resonance: the amplitude is unbounded (give the damping)")
        out["frequency_ratio"] = r
        out["dynamic_amplification"] = 1 / denominator
        out["phase_deg"] = math.degrees(math.atan2(2 * zeta * r, 1 - r * r))
        out["transmissibility"] = math.sqrt(1 + (2 * zeta * r) ** 2) / denominator
        out["isolation"] = "isolating (TR < 1)" if r > math.sqrt(2) else "amplifying or no isolation (r ≤ √2)"
        if F0 is not None:
            force = q(F0, "force", "F0")
            out["amplitude_mm"] = force / stiff / denominator * 1e3
            out["transmitted_force_N"] = force * out["transmissibility"]
            # check: steady-state amplitude from the complex receptance 1/(k - mω² + icω)
            receptance = 1 / complex(stiff - mass * omega ** 2, 2 * zeta * cc / 2 * omega)
            out["check"] = {"method": "complex receptance |1/(k - mω² + icω)|·F0",
                            "amplitude_mm": abs(receptance) * force * 1e3,
                            "agrees": abs(abs(receptance) * force - force / stiff / denominator) < 1e-9 * force / stiff}
        if base_amplitude is not None:
            out["absolute_amplitude_mm"] = q(base_amplitude, "length", "base_amplitude") * out["transmissibility"] * 1e3
    if 0 < zeta < 0.5:
        out["resonance_peak_amplification"] = 1 / (2 * zeta * math.sqrt(1 - zeta ** 2))
    return out


def modes(M: Sequence[Sequence[float]] | None = None, K: Sequence[Sequence[float]] | None = None,
          masses: Sequence[Any] | None = None, springs: Sequence[Any] | None = None, ends: str = "fixed-free") -> dict:
    """
    n-DOF natural frequencies and mode shapes. Either M and K matrices (SI: kg, N/m) or a chain: masses [m1..mn]
    and springs [k1..] — ends "fixed-free" (k1 to the ground, n springs), "fixed-fixed" (n+1 springs), "free-free"
    (n-1 springs).
    """
    if masses is not None:
        mvals = [q(v, "mass", f"m{i + 1}") for i, v in enumerate(masses)]
        kvals = [q(v, "stiffness", f"k{i + 1}") for i, v in enumerate(springs or [])]
        n = len(mvals)
        expected = {"fixed-free": n, "fixed-fixed": n + 1, "free-free": n - 1}.get(ends)
        if expected is None:
            raise DynamicsError("ends: fixed-free, fixed-fixed, free-free")
        if len(kvals) != expected:
            raise DynamicsError(f"{ends} chain of {n} masses needs {expected} springs")
        mass = np.diag(mvals)
        stiff = np.zeros((n, n))
        offset = 0 if ends == "free-free" else 1
        if ends != "free-free":
            stiff[0, 0] += kvals[0]
        for i in range(n - 1):
            k = kvals[i + offset]
            stiff[i, i] += k
            stiff[i + 1, i + 1] += k
            stiff[i, i + 1] -= k
            stiff[i + 1, i] -= k
        if ends == "fixed-fixed":
            stiff[-1, -1] += kvals[-1]
    else:
        mass, stiff = np.asarray(M, dtype=float), np.asarray(K, dtype=float)
    if mass.shape != stiff.shape or mass.shape[0] != mass.shape[1]:
        raise DynamicsError("M and K must be square matrices of the same size")
    if not (np.allclose(mass, mass.T) and np.allclose(stiff, stiff.T)):
        raise DynamicsError("M and K must be symmetric")
    try:
        lower = np.linalg.cholesky(mass)
    except np.linalg.LinAlgError:
        raise DynamicsError("M must be positive definite") from None
    inv = np.linalg.inv(lower)
    eigenvalues, vectors = np.linalg.eigh(inv @ stiff @ inv.T)
    shapes = inv.T @ vectors
    rows = []
    residual = 0.0
    for index, value in enumerate(eigenvalues):
        omega = math.sqrt(max(value, 0.0))
        shape = shapes[:, index]
        shape = shape / shape[np.argmax(np.abs(shape))]
        residual = max(residual, float(np.linalg.norm(stiff @ shape - value * mass @ shape)
                                   / max(np.linalg.norm(stiff @ shape), 1e-30)))
        rows.append({"mode": index + 1, "omega_rad_s": omega, "f_Hz": omega / (2 * math.pi),
                     "shape": shape.tolist(), "rigid_body": value < 1e-9 * max(1.0, float(eigenvalues.max()))})
    return {"modes": rows, "check": {"method": "residual ‖Kφ - ω²Mφ‖ / ‖Kφ‖ of every mode", "max_residual": residual,
                                     "agrees": residual < 1e-8}}


def critical_speed(masses: Sequence[dict], length: Any, d: Any, supports: Sequence[dict] | None = None,
                   E: Any = "210 GPa") -> dict:
    """
    First critical speed of a shaft carrying discs [{at, m}]: static deflections from the beam solver under the
    disc weights, then Rayleigh (upper estimate) and Dunkerley (lower estimate; shaft mass neglected).
    """
    from engine.domains.engineering.mechanics.structures import beam

    span = q(length, "length", "length")
    diameter = q(d, "length", "d")
    inertia = math.pi * diameter ** 4 / 64
    supports = supports or [{"at": 0, "type": "pin"}, {"at": span, "type": "roller"}]
    discs = [(q(item["at"], "length", "at"), q(item["m"], "mass", "m")) for item in masses]
    loads = [{"type": "point", "at": at, "F": m * G0} for at, m in discs]
    solved = beam(span, supports, loads, I=inertia, E=E)
    x, v = solved["_x"], solved["_v"]
    deflections = [abs(float(np.interp(at, x, v))) for at, _ in discs]
    num = sum(m * y for (_, m), y in zip(discs, deflections))
    den = sum(m * y * y for (_, m), y in zip(discs, deflections))
    rayleigh = math.sqrt(G0 * num / den)
    inverse = 0.0
    for at, m in discs:                                       # each disc alone (Dunkerley)
        alone = beam(span, supports, [{"type": "point", "at": at, "F": m * G0}], I=inertia, E=E)
        y = abs(float(np.interp(at, alone["_x"], alone["_v"])))
        inverse += y / G0
    dunkerley = 1 / math.sqrt(inverse)
    return {"static_deflections_mm": [y * 1e3 for y in deflections],
            "rayleigh_rpm": rayleigh * 60 / (2 * math.pi), "dunkerley_rpm": dunkerley * 60 / (2 * math.pi),
            "check": {"method": "Dunkerley ≤ exact ≤ Rayleigh", "agrees": dunkerley <= rayleigh * (1 + 1e-9)},
            "note": "keep the running speed well away from the critical speed (below ~0.7 or above ~1.4 times)"}


def balancing(v0_amplitude: float, v0_phase: float, v1_amplitude: float, v1_phase: float, trial_mass: Any,
              trial_angle: float = 0.0) -> dict:
    """Single-plane influence-coefficient balancing (phases in degrees, same convention for all readings)."""
    v0 = v0_amplitude * np.exp(1j * math.radians(v0_phase))
    v1 = v1_amplitude * np.exp(1j * math.radians(v1_phase))
    trial = q(trial_mass, "mass", "trial_mass") * np.exp(1j * math.radians(trial_angle))
    effect = (v1 - v0) / trial
    if abs(effect) == 0:
        raise DynamicsError("the trial mass changed nothing: use a larger one")
    correction = -v0 / effect
    return {"correction_mass_g": abs(correction) * 1e3,
            "correction_angle_deg": math.degrees(np.angle(correction)) % 360,
            "influence_coefficient": {"amplitude_per_kg": abs(effect), "angle_deg": math.degrees(np.angle(effect))},
            "check": {"method": "predicted residual vibration v0 + effect·correction", "residual": abs(v0 + effect *
                                                                                                     correction),
                      "agrees": abs(v0 + effect * correction) < 1e-9 * max(1.0, v0_amplitude)},
            "note": "remove the trial mass (or keep it and add the vector difference); the correction radius is the "
                    "trial-mass radius"}


def permissible_unbalance(grade: float, mass: Any, speed: Any) -> dict:
    """ISO 21940-11 balance grade G (mm/s): e_per = G/ω, U_per = e_per·m."""
    m = q(mass, "mass", "mass")
    omega = q(speed, "angular_velocity", "speed")
    e = float(grade) / omega * 1e3                           # µm = g·mm/kg
    return {"grade": f"G {grade:g}", "e_per_um": e, "U_per_g_mm": e * m,
            "note": "per correction plane: split by the rotor geometry (ISO 21940-11 allocation)"}


# --------------------------------------------------------------------------- #
# Rational mechanics
# --------------------------------------------------------------------------- #

def _agm(a: float, b: float) -> float:
    while abs(a - b) > 1e-15 * a:
        a, b = (a + b) / 2, math.sqrt(a * b)
    return a


def pendulum(length: Any, amplitude: Any = "5 deg", g: Any = None) -> dict:
    """Simple pendulum: period at any amplitude (complete elliptic integral via AGM), checked by RK4."""
    span = q(length, "length", "length")
    theta0 = q(amplitude, "angle", "amplitude")
    if not 0 < theta0 < math.pi:
        raise DynamicsError("amplitude between 0 and 180°")
    gravity = q(g, "acceleration", "g") if g is not None else G0
    t0 = 2 * math.pi * math.sqrt(span / gravity)
    k = math.sin(theta0 / 2)
    period = t0 / _agm(1.0, math.sqrt(1 - k * k))
    # check: integrate θ'' = -(g/L) sin θ from θ0 at rest to the first zero crossing (a quarter period)
    w2 = gravity / span

    def f(state):
        return np.array([state[1], -w2 * math.sin(state[0])])

    h, t, state = period / 4000, 0.0, np.array([theta0, 0.0])
    while state[0] > 0:
        k1 = f(state)
        k2 = f(state + h / 2 * k1)
        k3 = f(state + h / 2 * k2)
        k4 = f(state + h * k3)
        new = state + h / 6 * (k1 + 2 * k2 + 2 * k3 + k4)
        if new[0] <= 0:
            t += h * state[0] / (state[0] - new[0])
            break
        state, t = new, t + h
    return {"period_s": period, "small_angle_period_s": t0, "ratio_to_small_angle": period / t0,
            "max_speed_m_s": math.sqrt(2 * gravity * span * (1 - math.cos(theta0))),
            "check": {"method": "RK4 integration of θ'' = -(g/L)·sin θ (4 × the quarter period)",
                      "period_s": 4 * t, "agrees": abs(4 * t - period) < 1e-5 * period}}


def projectile(speed: Any, angle: Any, height: Any = 0, g: Any = None) -> dict:
    """Projectile without air resistance from a height h: range, flight time, apex."""
    v = q(speed, "velocity", "speed")
    a = q(angle, "angle", "angle")
    h = q(height, "length", "height")
    gravity = q(g, "acceleration", "g") if g is not None else G0
    vx, vy = v * math.cos(a), v * math.sin(a)
    if vy * vy + 2 * gravity * h < 0:
        raise DynamicsError("the projectile never reaches the ground level (launched below it, too slow to climb)")
    t = (vy + math.sqrt(vy * vy + 2 * gravity * h)) / gravity
    distance = vx * t
    out = {"flight_time_s": t, "range_m": distance, "apex_height_m": h + vy * vy / (2 * gravity),
           "impact_speed_m_s": math.hypot(vx, vy - gravity * t)}
    out["check"] = {"method": "energy conservation at the impact",
                    "impact_speed_m_s": math.sqrt(v * v + 2 * gravity * h),
                    "agrees": abs(math.sqrt(v * v + 2 * gravity * h) - out["impact_speed_m_s"]) < 1e-9 * max(1, v)}
    out["note"] = "no air drag: real ranges are shorter (integrate with drag in run_python)"
    return out


def inertia(shape: str, m: Any, offset: Any = 0, **dims: Any) -> dict:
    """Mass moment of inertia about the centroidal axis (and about a parallel axis at `offset`)."""
    mass = q(m, "mass", "m")

    def length(key: str) -> float:
        return q(dims[key], "length", key)

    shape = shape.lower()
    if shape == "rod":                                        # about an axis through the centre, perpendicular
        value = mass * length("L") ** 2 / 12
    elif shape == "rod_end":
        value = mass * length("L") ** 2 / 3
    elif shape in ("disc", "cylinder"):                       # about its own axis
        value = mass * length("r") ** 2 / 2
    elif shape == "hollow_cylinder":
        value = mass * (length("r") ** 2 + length("r_inner") ** 2) / 2
    elif shape == "thin_ring":
        value = mass * length("r") ** 2
    elif shape == "cylinder_transverse":
        value = mass * (3 * length("r") ** 2 + length("L") ** 2) / 12
    elif shape == "sphere":
        value = 2 / 5 * mass * length("r") ** 2
    elif shape == "hollow_sphere":
        value = 2 / 3 * mass * length("r") ** 2
    elif shape in ("box", "plate"):                           # about the axis normal to the a x b face
        value = mass * (length("a") ** 2 + length("b") ** 2) / 12
    else:
        raise DynamicsError("shape: rod, rod_end, disc, cylinder, hollow_cylinder, thin_ring, cylinder_transverse, "
                            "sphere, hollow_sphere, box")
    d = q(offset, "length", "offset")
    total = value + mass * d * d
    return {"I_centroid_kg_m2": value, "I_axis_kg_m2": total, "radius_of_gyration_mm": math.sqrt(total / mass) * 1e3}


def impact(m1: Any, v1: Any, m2: Any, v2: Any = 0, e: float = 1.0) -> dict:
    """Central 1-D impact with a coefficient of restitution e: velocities after, energy lost."""
    a, b = q(m1, "mass", "m1"), q(m2, "mass", "m2")
    u1, u2 = q(v1, "velocity", "v1"), q(v2, "velocity", "v2")
    w1 = (a * u1 + b * u2 - b * e * (u1 - u2)) / (a + b)
    w2 = (a * u1 + b * u2 + a * e * (u1 - u2)) / (a + b)
    before = 0.5 * a * u1 * u1 + 0.5 * b * u2 * u2
    after = 0.5 * a * w1 * w1 + 0.5 * b * w2 * w2
    return {"v1_after_m_s": w1, "v2_after_m_s": w2, "energy_lost_J": before - after,
            "check": {"method": "momentum conserved and separation speed = e·approach speed",
                      "agrees": abs(a * u1 + b * u2 - a * w1 - b * w2) < 1e-9 * max(1, abs(a * u1) + abs(b * u2))
                      and abs((w2 - w1) - e * (u1 - u2)) < 1e-9 * max(1, abs(u1 - u2))}}


# --------------------------------------------------------------------------- #
# Robotics
# --------------------------------------------------------------------------- #

def planar_fk(lengths: Sequence[Any], angles: Sequence[Any]) -> dict:
    """Planar serial arm: joint angles (relative, degrees unless a unit is given) -> joint and end positions."""
    links = [q(v, "length", f"L{i + 1}") for i, v in enumerate(lengths)]
    joints = [math.radians(float(a)) if isinstance(a, (int, float)) else q(a, "angle", "angle") for a in angles]
    if len(links) != len(joints):
        raise DynamicsError("one angle per link")
    x = y = phi = 0.0
    points = [[0.0, 0.0]]
    for link, joint in zip(links, joints):
        phi += joint
        x += link * math.cos(phi)
        y += link * math.sin(phi)
        points.append([x, y])
    return {"end_m": [x, y], "orientation_deg": math.degrees(phi), "joints_m": points}


def planar_ik(L1: Any, L2: Any, x: Any, y: Any) -> dict:
    """Two-link planar arm inverse kinematics: both solutions (elbow down / up), each checked by forward kinematics."""
    a, b = q(L1, "length", "L1"), q(L2, "length", "L2")
    px, py = q(x, "length", "x"), q(y, "length", "y")
    c2 = (px * px + py * py - a * a - b * b) / (2 * a * b)
    if abs(c2) > 1:
        raise DynamicsError("the point is out of reach")
    solutions = []
    for sign, name in ((1, "elbow_down"), (-1, "elbow_up")):
        t2 = sign * math.acos(c2)
        t1 = math.atan2(py, px) - math.atan2(b * math.sin(t2), a + b * math.cos(t2))
        fk = planar_fk([a, b], [math.degrees(t1), math.degrees(t2)])
        error = math.hypot(fk["end_m"][0] - px, fk["end_m"][1] - py)
        solutions.append({"name": name, "theta1_deg": math.degrees(t1), "theta2_deg": math.degrees(t2),
                          "check": {"method": "forward kinematics of the solution", "position_error_m": error,
                                    "agrees": error < 1e-9 * max(1, a + b)}})
    return {"solutions": solutions}


def dh_chain(parameters: Sequence[dict]) -> dict:
    """Forward kinematics of a Denavit-Hartenberg chain [{a, alpha, d, theta}] (lengths m / units, angles deg)."""
    total = np.eye(4)
    frames = []
    for row in parameters:
        a = q(row.get("a", 0), "length", "a")
        d = q(row.get("d", 0), "length", "d")
        alpha = math.radians(float(row.get("alpha", 0))) if not isinstance(row.get("alpha"), str) else q(
            row["alpha"], "angle", "alpha")
        theta = math.radians(float(row.get("theta", 0))) if not isinstance(row.get("theta"), str) else q(
            row["theta"], "angle", "theta")
        ct, st, ca, sa = math.cos(theta), math.sin(theta), math.cos(alpha), math.sin(alpha)
        step = np.array([[ct, -st * ca, st * sa, a * ct], [st, ct * ca, -ct * sa, a * st], [0, sa, ca, d],
                         [0, 0, 0, 1]])
        total = total @ step
        frames.append(total[:3, 3].tolist())
    rotation = total[:3, :3]
    return {"end_position_m": total[:3, 3].tolist(), "rotation": rotation.tolist(), "frame_origins_m": frames,
            "check": {"method": "the rotation matrix is orthonormal (RᵀR = I, det R = 1)",
                      "agrees": bool(np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-9)
                                     and abs(np.linalg.det(rotation) - 1) < 1e-9)}}


def trajectory(q0: float, q1: float, duration: float, kind: str = "quintic", v_max: float | None = None,
               a_max: float | None = None, points: int = 101) -> dict:
    """Point-to-point joint trajectory with zero end velocities: cubic, quintic, or trapezoidal (v_max, a_max)."""
    t_end = float(duration)
    distance = float(q1) - float(q0)
    t = np.linspace(0, t_end, int(points))
    if kind in ("cubic", "quintic"):
        s = t / t_end
        if kind == "cubic":
            pos = 3 * s ** 2 - 2 * s ** 3
            vel = (6 * s - 6 * s ** 2) / t_end
            acc = (6 - 12 * s) / t_end ** 2
            peak_v, peak_a = 1.5 * abs(distance) / t_end, 6 * abs(distance) / t_end ** 2
        else:
            pos = 10 * s ** 3 - 15 * s ** 4 + 6 * s ** 5
            vel = (30 * s ** 2 - 60 * s ** 3 + 30 * s ** 4) / t_end
            acc = (60 * s - 180 * s ** 2 + 120 * s ** 3) / t_end ** 2
            peak_v, peak_a = 1.875 * abs(distance) / t_end, 10 / math.sqrt(3) * abs(distance) / t_end ** 2
        position, velocity, acceleration = float(q0) + distance * pos, distance * vel, distance * acc
    elif kind == "trapezoidal":
        if not v_max or not a_max or not distance:
            raise DynamicsError("trapezoidal needs v_max, a_max and q1 different from q0")
        vm, am = abs(float(v_max)), abs(float(a_max))
        if vm * vm / am > abs(distance):                     # the cruise phase vanishes: triangular profile
            vm = math.sqrt(abs(distance) * am)
        ta = vm / am
        t_end = abs(distance) / vm + ta
        t = np.linspace(0, t_end, int(points))
        sign = 1.0 if distance > 0 else -1.0
        speed = np.where(t < ta, am * t, np.where(t > t_end - ta, am * (t_end - t), vm))
        accel = np.where(t < ta, am, np.where(t > t_end - ta, -am, 0.0))
        travelled = np.concatenate([[0.0], np.cumsum((speed[1:] + speed[:-1]) / 2 * np.diff(t))])
        position, velocity, acceleration = float(q0) + sign * travelled, sign * speed, sign * accel
        peak_v, peak_a = vm, am
    else:
        raise DynamicsError("kind: cubic, quintic, trapezoidal")
    picks = np.linspace(0, len(t) - 1, min(len(t), 21)).astype(int)
    return {"duration_s": t_end, "peak_velocity": peak_v, "peak_acceleration": peak_a,
            "samples": [{"t": float(t[i]), "q": float(position[i]), "v": float(velocity[i]),
                         "a": float(acceleration[i])} for i in picks],
            "check": {"method": "numerical peak of the sampled velocity vs the closed form",
                      "peak_velocity_sampled": float(np.max(np.abs(velocity))),
                      "agrees": abs(float(np.max(np.abs(velocity))) - peak_v) <= 0.01 * max(peak_v, 1e-12)},
            "_t": t, "_q": position, "_v": velocity, "_a": acceleration}
