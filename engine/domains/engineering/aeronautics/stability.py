"""
Dynamic stability and control: the eigenvalues of the linearised aircraft (Nelson, "Flight Stability and Automatic
Control", ch. 4-5) and the handling-qualities limits of MIL-F-8785C (1980).

  longitudinal   dimensional derivatives (Xu, Xw, Zu, Zw, Mu, Mw, Mwdot, Mq; per unit mass / inertia) and the trim
                 speed -> short-period and phugoid frequency, damping, period, time to half / double amplitude
                 (checks: the short-period and phugoid approximations)
  lateral        Yv (as Yβ/U0), Lβ, Lp, Lr, Nβ, Np, Nr -> roll, spiral and Dutch-roll modes (checks: roll ≈ Lp,
                 spiral approximation)
  modes          any state matrix A -> its modes
  handling       a mode set against MIL-F-8785C levels for the aircraft class (I-IV) and flight phase (A, B, C)
  pid_step       closed-loop step response of a PID around a plant G(s) = num/den: rise time, overshoot, settling,
                 steady-state error (check: the final-value theorem). python-control does more in run_python.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from engine.domains.engineering.aeronautics import AeroError, check
from engine.domains.engineering.mechanics.units import G0, q

LN2 = math.log(2)


def _describe(eigenvalue: complex) -> dict:
    re, im = float(eigenvalue.real), float(eigenvalue.imag)
    wn = abs(eigenvalue)
    out: dict[str, Any] = {"eigenvalue": [re, im]}
    if abs(im) > 1e-9:
        out.update({"natural_frequency_rad_s": wn, "damping_ratio": -re / wn if wn else 0.0,
                    "period_s": 2 * math.pi / abs(im)})
    else:
        out["time_constant_s"] = -1 / re if re < 0 else None
    if re < -1e-12:
        out["time_to_half_s"] = LN2 / -re
    elif re > 1e-12:
        out["time_to_double_s"] = LN2 / re
        out["unstable"] = True
    return out


def modes(matrix: Sequence[Sequence[float]]) -> dict:
    a = np.asarray(matrix, dtype=float)
    if a.ndim != 2 or a.shape[0] != a.shape[1] or a.shape[0] > 20:
        raise AeroError("a square state matrix (at most 20 x 20)")
    values = np.linalg.eigvals(a)
    seen, result = set(), []
    for value in sorted(values, key=lambda v: -abs(v)):
        key = (round(value.real, 9), round(abs(value.imag), 9))
        if key in seen:
            continue
        seen.add(key)
        result.append(_describe(complex(value.real, abs(value.imag))))
    return {"modes": result, "stable": bool(np.all(values.real < 1e-12)),
            "check": check("sum of eigenvalues = trace", float(np.sum(values.real)), float(np.trace(a)),
                           rel_tol=1e-9, abs_tol=1e-9)}


def longitudinal(U0: Any, Xu: float, Xw: float, Zu: float, Zw: float, Mu: float, Mw: float, Mq: float,
                 Mwdot: float = 0.0, theta0_deg: float = 0.0) -> dict:
    """Stability axes, per unit mass / pitch inertia (1/s, 1/(m·s)...); state [u, w, q, θ]."""
    u0 = q(U0, "velocity", "U0")
    th = math.radians(float(theta0_deg))
    a = np.array([[Xu, Xw, 0.0, -G0 * math.cos(th)],
                  [Zu, Zw, u0, -G0 * math.sin(th)],
                  [Mu + Mwdot * Zu, Mw + Mwdot * Zw, Mq + Mwdot * u0, -Mwdot * G0 * math.sin(th)],
                  [0.0, 0.0, 1.0, 0.0]], dtype=float)
    values = np.linalg.eigvals(a)
    pairs = sorted([v for v in values if v.imag > 1e-9], key=abs)
    out: dict[str, Any] = {"state_matrix": a.tolist(), "stable": bool(np.all(values.real < 1e-12))}
    reals = [v for v in values if abs(v.imag) <= 1e-9]
    if len(pairs) == 2:
        out["phugoid"] = _describe(pairs[0])
        out["short_period"] = _describe(pairs[1])
    else:
        out["modes"] = [_describe(complex(v.real, abs(v.imag))) for v in values]
        out["note"] = "the roots are not two oscillatory pairs: the classic short-period / phugoid split does not apply"
    # approximations (Nelson 4.3-4.4)
    z_alpha, m_alpha, m_alpha_dot = u0 * Zw, u0 * Mw, u0 * Mwdot
    sp2 = z_alpha * Mq / u0 - m_alpha
    phugoid2 = -Zu * G0 / u0
    approx: dict[str, Any] = {}
    if sp2 > 0:
        wsp = math.sqrt(sp2)
        approx["short_period"] = {"natural_frequency_rad_s": wsp,
                                  "damping_ratio": -(Mq + m_alpha_dot + z_alpha / u0) / (2 * wsp)}
    if phugoid2 > 0:
        wp = math.sqrt(phugoid2)
        approx["phugoid"] = {"natural_frequency_rad_s": wp, "damping_ratio": -Xu / (2 * wp),
                             "lanchester_frequency_rad_s": math.sqrt(2) * G0 / u0}
    out["approximations"] = approx
    if "short_period" in out and "short_period" in approx:
        out["check"] = check("short-period approximation (natural frequency)",
                             out["short_period"]["natural_frequency_rad_s"],
                             approx["short_period"]["natural_frequency_rad_s"], rel_tol=0.15)
    if reals:
        out["real_roots"] = [float(v.real) for v in reals]
    if not out["stable"]:
        out["warning"] = "a longitudinal mode is UNSTABLE (positive real part)"
    return out


def lateral(U0: Any, Ybeta: float, Lbeta: float, Lp: float, Lr: float, Nbeta: float, Np: float, Nr: float,
            Yp: float = 0.0, Yr: float = 0.0, theta0_deg: float = 0.0) -> dict:
    """Stability axes, dimensional (Yβ in m/s², L and N per unit roll / yaw inertia); state [β, p, r, φ]."""
    u0 = q(U0, "velocity", "U0")
    th = math.radians(float(theta0_deg))
    a = np.array([[Ybeta / u0, Yp / u0, -(1 - Yr / u0), G0 * math.cos(th) / u0],
                  [Lbeta, Lp, Lr, 0.0],
                  [Nbeta, Np, Nr, 0.0],
                  [0.0, 1.0, 0.0, 0.0]], dtype=float)
    values = np.linalg.eigvals(a)
    out: dict[str, Any] = {"state_matrix": a.tolist(), "stable": bool(np.all(values.real < 1e-12))}
    pairs = [v for v in values if v.imag > 1e-9]
    reals = sorted([float(v.real) for v in values if abs(v.imag) <= 1e-9], key=abs)
    if pairs:
        out["dutch_roll"] = _describe(pairs[0])
    if len(reals) >= 2:
        out["spiral"] = _describe(complex(reals[0], 0))
        out["roll"] = _describe(complex(reals[-1], 0))
        out["check"] = check("roll-mode approximation λ ≈ Lp", reals[-1], Lp, rel_tol=0.25)
        if Lbeta:
            out["approximations"] = {"spiral_root": (Lbeta * Nr - Lr * Nbeta) / Lbeta, "roll_root": Lp,
                                     "dutch_roll_frequency_rad_s": math.sqrt(Nbeta) if Nbeta > 0 else None}
    if "spiral" in out and out["spiral"].get("unstable"):
        out["note"] = "the spiral mode is divergent (common and acceptable if slow: see the handling-qualities limits)"
    if "dutch_roll" in out and out["dutch_roll"].get("unstable"):
        out["warning"] = "the Dutch roll is UNSTABLE"
    return out


# --------------------------------------------------------------------------- #
# MIL-F-8785C handling qualities
# --------------------------------------------------------------------------- #

SHORT_PERIOD_DAMPING = {"A": ((0.35, 1.30), (0.25, 2.00), (0.15, None)), "B": ((0.30, 2.00), (0.20, 2.00),
                                                                          (0.15, None)),
                        "C": ((0.35, 1.30), (0.25, 2.00), (0.15, None))}


def _dutch_roll_minimums(aircraft_class: str, category: str) -> list[tuple[float, float, float]]:
    """[(ζ, ζ·ωn, ωn) minimum] for levels 1, 2, 3 (MIL-F-8785C table VI)."""
    if category == "A":
        level1 = (0.19, 0.35, 1.0) if aircraft_class in ("I", "IV") else (0.19, 0.35, 0.4)
    elif category == "B":
        level1 = (0.08, 0.15, 0.4)
    else:
        level1 = (0.08, 0.15, 1.0) if aircraft_class in ("I", "IV") else (0.08, 0.15, 0.4)
    return [level1, (0.02, 0.05, 0.4), (0.0, -1e9, 0.4)]


def handling(aircraft_class: str = "I", category: str = "B", short_period_damping: float | None = None,
             phugoid_damping: float | None = None, phugoid_period_s: float | None = None,
             dutch_roll_damping: float | None = None, dutch_roll_frequency: float | None = None,
             roll_time_constant: float | None = None, spiral_time_to_double: float | None = None) -> dict:
    """Levels 1 (satisfactory) .. 3 (controllable) of MIL-F-8785C for each given mode quantity."""
    cls, cat = str(aircraft_class).upper(), str(category).upper()
    if cls not in ("I", "II", "III", "IV") or cat not in ("A", "B", "C"):
        raise AeroError("aircraft_class I | II | III | IV, category A | B | C (flight phase)")
    results: dict[str, Any] = {}

    def level(checks: list[bool]) -> int | str:
        for i, ok in enumerate(checks):
            if ok:
                return i + 1
        return "worse than level 3"

    if short_period_damping is not None:
        z = float(short_period_damping)
        limits = SHORT_PERIOD_DAMPING[cat]
        results["short_period"] = {"damping": z, "level": level([lo <= z and (hi is None or z <= hi)
                                                                 for lo, hi in limits])}
    if phugoid_damping is not None:
        z = float(phugoid_damping)
        t2 = None
        if z < 0 and phugoid_period_s:
            omega = 2 * math.pi / float(phugoid_period_s) / math.sqrt(max(1 - z * z, 1e-9))
            t2 = LN2 / (-z * omega)
        results["phugoid"] = {"damping": z, "level": level([z >= 0.04, z >= 0.0, t2 is not None and t2 >= 55])}
    if dutch_roll_damping is not None and dutch_roll_frequency is not None:
        z, w = float(dutch_roll_damping), float(dutch_roll_frequency)
        mins = _dutch_roll_minimums(cls, cat)
        results["dutch_roll"] = {"damping": z, "frequency_rad_s": w,
                                 "level": level([z >= m[0] and z * w >= m[1] and w >= m[2] for m in mins])}
    if roll_time_constant is not None:
        tr = float(roll_time_constant)
        limits = (1.0, 1.4, 10.0) if cls in ("I", "IV") and cat in ("A", "C") else (1.4, 3.0, 10.0)
        results["roll"] = {"time_constant_s": tr, "level": level([tr <= lim for lim in limits])}
    if spiral_time_to_double is not None:
        t2 = float(spiral_time_to_double)
        limits = (12.0, 12.0, 4.0) if cls in ("I", "IV") and cat == "A" else (20.0, 12.0, 4.0)
        results["spiral"] = {"time_to_double_s": t2, "level": level([t2 >= lim for lim in limits])}
    if not results:
        raise AeroError("give at least one mode quantity")
    return {"aircraft_class": cls, "category": cat, "levels": results,
            "standard": "MIL-F-8785C (1980): level 1 satisfactory, 2 acceptable with workload, 3 controllable",
            "note": "class I small light, II medium, III large heavy, IV high-manoeuvrability; category A "
                    "non-terminal demanding, B non-terminal gradual, C terminal (take-off, approach, landing)"}


# --------------------------------------------------------------------------- #
# PID
# --------------------------------------------------------------------------- #

def _state_space(num: Sequence[float], den: Sequence[float]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    num = np.trim_zeros(np.asarray(num, dtype=float), "f")
    den = np.trim_zeros(np.asarray(den, dtype=float), "f")
    if den.size == 0 or not den[0]:
        raise AeroError("the denominator needs a non-zero leading coefficient")
    if num.size >= den.size:
        raise AeroError("the plant must be strictly proper (numerator degree below the denominator's)")
    n = den.size - 1
    den_n, num_n = den / den[0], np.concatenate([np.zeros(n - (num.size - 1) - 1), num / den[0]])
    a = np.zeros((n, n))
    a[:-1, 1:] = np.eye(n - 1)
    a[-1] = -den_n[1:][::-1]
    b = np.zeros(n)
    b[-1] = 1.0
    c = num_n[::-1][:n] if num_n.size >= n else np.concatenate([num_n[::-1], np.zeros(n - num_n.size)])
    return a, b, c


def pid_step(num: Sequence[float], den: Sequence[float], Kp: float = 1.0, Ki: float = 0.0, Kd: float = 0.0,
             derivative_filter: float = 20.0, duration_s: float | None = None, setpoint: float = 1.0) -> dict:
    """Unity feedback, step of the setpoint; G(s) = num/den (coefficients, highest power first)."""
    a, b, c = _state_space(num, den)
    n = a.shape[0]
    poles = np.linalg.eigvals(a) if n else np.array([])
    slowest = min((abs(p.real) for p in poles if abs(p.real) > 1e-9), default=1.0)
    t_end = float(duration_s) if duration_s else min(max(10.0 / slowest, 5.0), 1e4)
    steps = 20000
    dt = t_end / steps
    nf = float(derivative_filter)

    def deriv(state):
        x, xi, xd = state[:n], state[n], state[n + 1]
        y = float(c @ x)
        e = setpoint - y
        u = Kp * e + Ki * xi + Kd * nf * (e - xd)
        return np.concatenate([a @ x + b * u, [e, nf * (e - xd)]]), y

    state = np.zeros(n + 2)
    state[n + 1] = setpoint                                       # derivative filter starts at the step (no kick)
    times, outputs = np.linspace(0, t_end, steps + 1), np.zeros(steps + 1)
    for i in range(steps):
        k1, y = deriv(state)
        outputs[i] = y
        k2, _ = deriv(state + dt / 2 * k1)
        k3, _ = deriv(state + dt / 2 * k2)
        k4, _ = deriv(state + dt * k3)
        state = state + dt / 6 * (k1 + 2 * k2 + 2 * k3 + k4)
        if not np.all(np.isfinite(state)) or np.max(np.abs(state)) > 1e12:
            raise AeroError("the closed loop diverges (unstable with these gains)")
    outputs[-1] = float(c @ state[:n])
    final = outputs[-1]
    out: dict[str, Any] = {"final_value": final, "steady_state_error": setpoint - final, "duration_s": t_end}
    if abs(final) > 1e-9:
        rise_lo = np.argmax(outputs >= 0.1 * final) if final > 0 else 0
        rise_hi = np.argmax(outputs >= 0.9 * final) if final > 0 else 0
        out["rise_time_s"] = float(times[rise_hi] - times[rise_lo])
        out["overshoot_percent"] = max(0.0, float((outputs.max() - final) / abs(final) * 100))
        outside = np.where(np.abs(outputs - final) > 0.02 * abs(final))[0]
        out["settling_time_2pct_s"] = float(times[outside[-1] + 1]) if outside.size and outside[-1] + 1 < len(times) \
            else 0.0
    dc = (c @ np.linalg.solve(-a, b)) if np.all(np.abs(np.linalg.eigvals(a)) > 1e-12) else None
    if Ki:
        expected = setpoint
        method = "final-value theorem: integral action removes the steady-state error"
    elif dc is not None:
        expected = setpoint * Kp * dc / (1 + Kp * dc)
        method = "final-value theorem: y∞ = Kp·G(0)/(1 + Kp·G(0))"
    else:
        expected, method = None, ""
    if expected is not None:
        out["check"] = check(method, final, expected, rel_tol=0.02, abs_tol=0.02 * abs(setpoint))
        if not out["check"]["agrees"]:
            out["note"] = "not settled within the simulated time: give a longer duration_s"
    out["_t"], out["_y"] = times[::20], outputs[::20]
    return out
