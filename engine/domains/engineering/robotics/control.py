"""
Control of robot joints, wheels, thrusters and drones (numpy only: the engine has no SciPy).

  pid_step   closed-loop step response of a PID (derivative filter, output limits, anti-windup by clamping) on a
             plant: first order (+ dead time), second order, mass-spring-damper, a DC motor, or a state-space model;
             rise time, overshoot, settling time, steady-state error, peak effort. Checked against the closed-loop
             final value theorem.
  pid_tune   gains from Ziegler-Nichols (ultimate gain / period, or the reaction curve) or SIMC (Skogestad) on a
             first-order-plus-dead-time model
  lqr        continuous LQR gain K for x' = A x + B u, cost Q, R: the Riccati equation solved through the stable
             invariant subspace of the Hamiltonian matrix; checked by the Riccati residual and the closed-loop poles
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from engine.core.checks import unverified_check
from engine.domains.engineering.mechanics.units import q
from engine.domains.engineering.robotics import RoboticsError

MAX_STEPS = 200_000


def _plant(plant: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray, float, float]:
    """(A, B, C, dead time, DC gain) of the plant description."""
    kind = str(plant.get("type") or "").lower()
    if kind == "first_order":
        gain, tau = float(plant["K"]), q(plant["tau"], "time", "tau")
        a, b, c = np.array([[-1 / tau]]), np.array([[gain / tau]]), np.array([[1.0]])
    elif kind == "second_order":
        gain, wn, zeta = float(plant["K"]), q(plant["wn"], "angular_velocity", "wn"), float(plant["zeta"])
        a = np.array([[0, 1], [-wn * wn, -2 * zeta * wn]])
        b, c = np.array([[0], [gain * wn * wn]]), np.array([[1.0, 0]])
    elif kind == "mass_spring_damper":
        m = q(plant["m"], "mass", "m")
        k = q(plant.get("k", 0), "stiffness", "k")
        damping = q(plant.get("c", 0), "damping", "c")
        a, b, c = np.array([[0, 1], [-k / m, -damping / m]]), np.array([[0], [1 / m]]), np.array([[1.0, 0]])
    elif kind == "dc_motor":
        # speed of a DC motor driven by voltage: J w' = Kt i - b w ; L i' = V - R i - Ke w
        inertia, friction = float(plant["J"]), float(plant.get("b", 0))
        kt, resistance, inductance = float(plant["Kt"]), float(plant["R"]), float(plant.get("L", 1e-3))
        ke = float(plant.get("Ke", kt))
        a = np.array([[-friction / inertia, kt / inertia], [-ke / inductance, -resistance / inductance]])
        b, c = np.array([[0], [1 / inductance]]), np.array([[1.0, 0]])
    elif kind == "state_space":
        a, b, c = (np.atleast_2d(np.asarray(plant[key], dtype=float)) for key in ("A", "B", "C"))
        if b.shape[0] != a.shape[0]:
            b = b.T
    else:
        raise RoboticsError("plant type: first_order {K, tau, delay?} | second_order {K, wn, zeta} | "
                            "mass_spring_damper {m, c, k} | dc_motor {J, b, Kt, Ke, R, L} | state_space {A, B, C}")
    delay = q(plant.get("delay", 0), "time", "delay")
    try:
        dc = float((-c @ np.linalg.solve(a, b))[0, 0])
    except np.linalg.LinAlgError:
        dc = math.inf                                    # integrating plant (a free mass)
    return a, b, c, delay, dc


def pid_step(plant: dict, Kp: float, Ki: float = 0.0, Kd: float = 0.0, setpoint: float = 1.0, duration: Any = None,
             dt: Any = None, u_min: float | None = None, u_max: float | None = None, derivative_filter: float = 10.0
             ) -> dict:
    """Step response of the PID loop (setpoint step at t = 0, derivative on the measurement)."""
    a, b, c, delay, dc = _plant(plant)
    poles = np.linalg.eigvals(a)
    slowest = max(1e-6, min(abs(p.real) for p in poles if abs(p.real) > 1e-12) if any(abs(p.real) > 1e-12 for p in
                                                                                    poles) else 1.0)
    fastest = max(abs(p) for p in poles) if len(poles) else 1.0
    t_end = q(duration, "time", "duration") if duration is not None else max(10 / slowest, 5 * delay, 1e-3)
    step = q(dt, "time", "dt") if dt is not None else min(t_end / 4000, 0.05 / max(fastest, 1e-9))
    count = int(t_end / step)
    if count > MAX_STEPS:
        raise RoboticsError(f"{count} steps: give a longer dt or a shorter duration (at most {MAX_STEPS})")
    lag = int(round(delay / step))
    buffer = [0.0] * (lag + 1)
    x = np.zeros((a.shape[0], 1))
    integral, filtered, previous_y = 0.0, 0.0, 0.0
    tf = Kd / (Kp * derivative_filter) if Kd and Kp else 0.0       # derivative filter time constant
    ts, ys, us = [], [], []
    for k in range(count + 1):
        y = float((c @ x)[0, 0])
        error = setpoint - y
        if Kd:
            raw = -(y - previous_y) / step if k else 0.0
            filtered = raw if tf <= 0 else filtered + step / (tf + step) * (raw - filtered)
        u_unclamped = Kp * error + Ki * integral + Kd * filtered
        u = u_unclamped
        if u_max is not None:
            u = min(u, float(u_max))
        if u_min is not None:
            u = max(u, float(u_min))
        if u == u_unclamped or (error * (u_unclamped - u)) < 0:        # clamping anti-windup
            integral += error * step
        previous_y = y
        ts.append(k * step)
        ys.append(y)
        us.append(u)
        buffer.append(u)
        applied = buffer.pop(0)

        def f(state):
            return a @ state + b * applied
        k1 = f(x)
        k2 = f(x + step / 2 * k1)
        k3 = f(x + step / 2 * k2)
        k4 = f(x + step * k3)
        x = x + step / 6 * (k1 + 2 * k2 + 2 * k3 + k4)
        if not np.all(np.isfinite(x)) or np.max(np.abs(x)) > 1e12:
            return {"stable": False, "warning": "the loop diverges with these gains (unstable)",
                    "diverged_at_s": k * step}
    t, y_arr, u_arr = np.array(ts), np.array(ys), np.array(us)
    final = float(np.mean(y_arr[-max(5, len(y_arr) // 50):]))
    result: dict[str, Any] = {"final_value": final, "steady_state_error": setpoint - final,
                              "peak_effort": float(np.max(np.abs(u_arr))), "duration_s": t_end, "dt_s": step}
    span = final - y_arr[0]
    if abs(span) > 1e-12:
        normalised = (y_arr - y_arr[0]) / span
        r10 = np.argmax(normalised >= 0.1)
        r90 = np.argmax(normalised >= 0.9)
        result["rise_time_s"] = float(t[r90] - t[r10]) if normalised.max() >= 0.9 else "not reached"
        result["overshoot_percent"] = max(0.0, float((normalised.max() - 1) * 100))
        outside = np.nonzero(np.abs(normalised - 1) > 0.02)[0]
        result["settling_time_2pct_s"] = float(t[outside[-1] + 1]) if len(outside) and outside[-1] + 1 < len(t) \
            else (0.0 if not len(outside) else "not settled")
    tail = y_arr[-len(y_arr) // 10:]
    result["settled"] = bool(np.ptp(tail) <= 0.01 * max(abs(setpoint), 1e-9))
    if u_max is not None or u_min is not None:
        result["saturated_fraction"] = float(np.mean((u_arr == u_max) | (u_arr == u_min)))
    if Ki:
        expected = float(setpoint)
    elif math.isinf(dc):
        expected = float(setpoint)
    else:
        expected = float(setpoint) * Kp * dc / (1 + Kp * dc)
    saturated = result.get("saturated_fraction", 0) > 0.5
    result["check"] = {"method": "final value theorem of the closed loop (integral action -> zero error)",
                       "expected_final": expected,
                       "agrees": saturated or not result["settled"] or abs(final - expected) <= 0.02 * max(
                           abs(setpoint), 1e-9)}
    if not result["settled"]:
        result["warning"] = "still moving at the end: oscillating, too slow, or unstable (lengthen the duration)"
    result["_t"], result["_y"], result["_u"] = t, y_arr, u_arr
    return result


def pid_tune(method: str, Ku: float | None = None, Tu: Any = None, K: float | None = None, T: Any = None,
             L: Any = None, tau_c: Any = None, controller: str = "PID") -> dict:
    """PID gains: ziegler_nichols {Ku, Tu} | reaction_curve {K, T, L} | simc {K, T, L, tau_c?} (parallel form)."""
    kind = method.lower()
    ctrl = controller.upper()
    if kind == "ziegler_nichols":
        ku, tu = float(Ku), q(Tu, "time", "Tu")
        table = {"P": (0.5, None, None), "PI": (0.45, tu / 1.2, None), "PID": (0.6, tu / 2, tu / 8)}
        kp, ti, td = table[ctrl]
        kp *= ku
        source = "Ziegler-Nichols closed loop (ultimate gain and period)"
    elif kind in ("reaction_curve", "simc"):
        gain, t_const, dead = float(K), q(T, "time", "T"), q(L, "time", "L")
        if dead <= 0 and kind == "reaction_curve":
            raise RoboticsError("the reaction curve method needs a dead time L > 0")
        if kind == "reaction_curve":
            table = {"P": (t_const / (gain * dead), None, None), "PI": (0.9 * t_const / (gain * dead), dead / 0.3, None),
                     "PID": (1.2 * t_const / (gain * dead), 2 * dead, 0.5 * dead)}
            kp, ti, td = table[ctrl]
            source = "Ziegler-Nichols open loop (reaction curve)"
        else:
            closed = q(tau_c, "time", "tau_c") if tau_c is not None else max(dead, t_const / 10)
            kp = t_const / (gain * (closed + dead))
            ti = min(t_const, 4 * (closed + dead))
            td = None
            source = "SIMC (Skogestad 2003), PI on a first-order-plus-dead-time model"
            if ctrl == "PID":
                source += " (SIMC gives a PI for a first-order plant: no derivative)"
    else:
        raise RoboticsError("method: ziegler_nichols, reaction_curve, simc")
    ki = kp / ti if ti else 0.0
    kd = kp * td if td else 0.0
    return {"Kp": kp, "Ki": ki, "Kd": kd, "Ti_s": ti, "Td_s": td, "method": source,
            "note": "a starting point: verify with pid_step (overshoot, effort, saturation) before the real robot",
            # Ki·Ti = Kp holds by the definition Ki = Kp / Ti: the tuning is checked by simulating it (pid_step)
            "check": unverified_check("tuning rule; simulate it with pid_step to check the response")}


def lqr(A: Sequence[Sequence[float]], B: Sequence[Sequence[float]], Q: Sequence[Sequence[float]],
        R: Sequence[Sequence[float]] | float) -> dict:
    """Continuous-time LQR: K minimising the integral of x'Qx + u'Ru, u = -K x."""
    a = np.atleast_2d(np.asarray(A, dtype=float))
    b = np.atleast_2d(np.asarray(B, dtype=float))
    if b.shape[0] != a.shape[0]:
        b = b.T
    qm = np.atleast_2d(np.asarray(Q, dtype=float))
    r = np.atleast_2d(np.asarray(R, dtype=float))
    n = a.shape[0]
    if a.shape != (n, n) or qm.shape != (n, n) or r.shape != (b.shape[1], b.shape[1]):
        raise RoboticsError("A n x n, B n x m, Q n x n, R m x m")
    r_inv = np.linalg.inv(r)
    hamiltonian = np.block([[a, -b @ r_inv @ b.T], [-qm, -a.T]])
    values, vectors = np.linalg.eig(hamiltonian)
    stable = vectors[:, values.real < 0]
    if stable.shape[1] != n:
        raise RoboticsError("no stabilising solution: the system is not stabilisable / detectable with this Q")
    try:
        p = np.real(stable[n:] @ np.linalg.inv(stable[:n]))
    except np.linalg.LinAlgError:
        raise RoboticsError("no stabilising solution: the system is not stabilisable / detectable with this Q") \
            from None
    p = (p + p.T) / 2
    k = r_inv @ b.T @ p
    closed = np.linalg.eigvals(a - b @ k)
    residual = a.T @ p + p @ a - p @ b @ r_inv @ b.T @ p + qm
    scale = max(1.0, float(np.max(np.abs(qm))))
    controllable = np.linalg.matrix_rank(np.hstack([np.linalg.matrix_power(a, i) @ b for i in range(n)]))
    return {"K": k.tolist(), "P": p.tolist(), "closed_loop_poles": [[float(v.real), float(v.imag)] for v in closed],
            "controllability_rank": int(controllable), "states": n,
            "check": {"method": "Riccati residual ~ 0 and every closed-loop pole in the left half-plane",
                      "riccati_residual": float(np.max(np.abs(residual))),
                      "agrees": bool(np.max(np.abs(residual)) < 1e-6 * scale and np.all(closed.real < 0))}}
