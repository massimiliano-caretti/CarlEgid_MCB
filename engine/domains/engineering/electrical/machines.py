"""
Electrical machines and power electronics: transformers from their test data (equivalent circuit, efficiency,
voltage regulation per IEC 60076-1), three-phase induction motors from the per-phase equivalent circuit (currents,
torque, efficiency, maximum and starting torque), motor nameplates (rated current, torque, slip, star-delta start),
separately excited DC motors, cylindrical-rotor synchronous generators, line-commutated rectifiers and ideal DC-DC
converters in continuous conduction.

Checks: the exact regulation from the per-unit circuit vs the IEC formula; the power balance of the induction motor
(input = copper + iron losses + air-gap power); P·ω = T for the DC motor; P = 3EV·sinδ/Xs for the generator; the
rectifier's average voltage integrated numerically vs the closed form; the converter's volt-second balance.
"""

from __future__ import annotations

import cmath
import math
from typing import Any

import numpy as np

from engine.domains.engineering.electrical import ElectricalError
from engine.domains.engineering.electrical.units import polar, q, q_opt

SQRT3 = math.sqrt(3)


def _agree(a: float, b: float, rel: float = 1e-6, absolute: float = 1e-9) -> bool:
    return abs(a - b) <= max(absolute, rel * max(abs(a), abs(b)))


def _phases(phases: int) -> int:
    if phases not in (1, 3):
        raise ElectricalError("phases: 1 or 3")
    return phases


# --------------------------------------------------------------------------- #
# Transformers
# --------------------------------------------------------------------------- #

def transformer(S: Any, V1: Any, V2: Any, P0: Any, Pk: Any, uk: Any, i0: Any = None, phases: int = 3,
                load: float = 1.0, pf: float = 0.8, leading: bool = False) -> dict:
    """
    Transformer from its nameplate / test data: S rated, V1 / V2 rated (line-to-line if three-phase), no-load loss
    P0 and current i0 (% of rated), load loss Pk and short-circuit voltage uk (%) at rated current. Equivalent
    circuit referred to the primary (per phase, star equivalent), efficiency and regulation at `load` (fraction of
    S) and pf, the load of maximum efficiency, the secondary short-circuit current.
    """
    _phases(phases)
    s, v1, v2 = q(S, "apparent_power", "S"), q(V1, "voltage", "V1"), q(V2, "voltage", "V2")
    p0, pk = q(P0, "power", "P0"), q(Pk, "power", "Pk")
    u_k = q(uk, "dimensionless", "uk") * (100 if isinstance(uk, str) and uk.strip().endswith("%") else 1)
    if not 0 < u_k < 100:
        raise ElectricalError("uk in % (e.g. 6 or '6 %')")
    k = SQRT3 if phases == 3 else 1.0
    i1n, i2n = s / (k * v1), s / (k * v2)
    z_base = v1 ** 2 / s
    r_eq = pk * v1 ** 2 / s ** 2
    z_eq = u_k / 100 * z_base
    if r_eq > z_eq:
        raise ElectricalError("Pk is too high for uk: the load loss gives a resistance above the short-circuit "
                              "impedance")
    x_eq = math.sqrt(z_eq ** 2 - r_eq ** 2)
    ur, ux = r_eq / z_base * 100, x_eq / z_base * 100
    out: dict[str, Any] = {"I1_rated_A": i1n, "I2_rated_A": i2n, "ratio": v1 / v2,
                           "equivalent_circuit_primary_ohm": {"R_eq": r_eq, "X_eq": x_eq, "Z_eq": z_eq,
                                                              "R_fe": v1 ** 2 / p0 if p0 > 0 else None},
                           "uR_pct": ur, "uX_pct": ux,
                           "I_short_circuit_secondary_A": i2n * 100 / u_k,
                           "S_short_circuit_VA_infinite_network": s * 100 / u_k}
    if i0 is not None:
        i_0 = q(i0, "dimensionless", "i0") * (100 if isinstance(i0, str) and i0.strip().endswith("%") else 1)
        y0 = i_0 / 100 / z_base
        g0 = p0 / v1 ** 2
        if g0 > y0:
            raise ElectricalError("P0 is too high for i0")
        out["equivalent_circuit_primary_ohm"]["X_m"] = 1 / math.sqrt(y0 ** 2 - g0 ** 2)
    beta, phi = float(load), math.acos(float(pf)) * (-1 if leading else 1)
    if beta < 0:
        raise ElectricalError("load is a fraction of the rated power (0..)")
    p_out = beta * s * float(pf)
    losses = p0 + beta ** 2 * pk
    out["at_load"] = {"load_fraction": beta, "pf": float(pf), "P_out_W": p_out, "losses_W": losses,
                      "efficiency": p_out / (p_out + losses) if p_out + losses else 0.0}
    a = beta * (ur * math.cos(phi) + ux * math.sin(phi)) / 100
    b = beta * (ux * math.cos(phi) - ur * math.sin(phi)) / 100
    if b ** 2 >= 1:
        raise ElectricalError("the load is far beyond the transformer's capability")
    exact = 1 - (math.sqrt(1 - b ** 2) - a)                  # per unit, primary at rated voltage
    iec = (a + b ** 2 / 2)                                     # IEC 60076-1 approximation (a% + b%²/200)
    out["at_load"]["regulation_pct"] = exact * 100
    out["at_load"]["V2_at_load_V"] = v2 * (1 - exact)
    out["check"] = {"method": "regulation: exact per-unit circuit vs IEC 60076-1 formula",
                    "iec_formula_pct": iec * 100, "agrees": abs(exact - iec) * 100 < 0.05}
    if pk > 0 and p0 > 0:
        best = math.sqrt(p0 / pk)
        out["max_efficiency_load_fraction"] = best
        p_best = best * s * float(pf)
        out["max_efficiency"] = p_best / (p_best + 2 * p0)
    return out


# --------------------------------------------------------------------------- #
# Induction motor
# --------------------------------------------------------------------------- #

def induction_motor(V: Any, R1: Any, X1: Any, R2: Any, X2: Any, Xm: Any, poles: int = 4, frequency: Any = "50 Hz",
                    slip: float | None = None, speed: Any = None, Rfe: Any = None, connection: str = "star",
                    mechanical_losses: Any = 0) -> dict:
    """
    Three-phase induction motor from the per-phase equivalent circuit (IEEE 112: R1 + jX1, then jXm (∥ Rfe) and
    R2/s + jX2 referred to the stator). V line-to-line; connection of the stator (star or delta). Give slip or speed.
    """
    v_line = q(V, "voltage", "V")
    v = v_line / SQRT3 if connection == "star" else v_line
    if connection not in ("star", "delta"):
        raise ElectricalError("connection: star or delta")
    f = q(frequency, "frequency", "frequency")
    r1, x1 = q(R1, "resistance", "R1"), q(X1, "resistance", "X1")
    r2, x2 = q(R2, "resistance", "R2"), q(X2, "resistance", "X2")
    xm = q(Xm, "resistance", "Xm")
    rfe = q_opt(Rfe, "resistance", "Rfe")
    if int(poles) < 2 or int(poles) % 2:
        raise ElectricalError("poles: an even number (2, 4, 6...)")
    n_sync = 120 * f / int(poles)
    omega_s = 2 * math.pi * n_sync / 60
    if slip is None:
        if speed is None:
            raise ElectricalError("give slip or speed")
        n = q(speed, "angular_velocity", "speed") * 60 / (2 * math.pi)
        slip = (n_sync - n) / n_sync
    s = float(slip)
    if s == 0 or not -1 < s <= 1:
        raise ElectricalError("slip between 0 (excluded) and 1 (standstill); negative = generator")
    z1 = complex(r1, x1)
    zm = complex(0, xm) if rfe is None else 1 / (1 / complex(0, xm) + 1 / rfe)

    def solve(s_value: float) -> dict:
        z2 = complex(r2 / s_value, x2)
        z_total = z1 + zm * z2 / (zm + z2)
        i1 = v / z_total
        e = v - i1 * z1
        i2 = e / z2
        p_in = 3 * (v * i1.conjugate()).real
        p_cu1 = 3 * abs(i1) ** 2 * r1
        p_fe = 3 * abs(e) ** 2 / rfe if rfe else 0.0
        p_ag = 3 * abs(i2) ** 2 * r2 / s_value
        return {"i1": i1, "p_in": p_in, "p_cu1": p_cu1, "p_fe": p_fe, "p_ag": p_ag, "z": z_total}

    point = solve(s)
    p_mech = (1 - s) * point["p_ag"]
    p_out = p_mech - q(mechanical_losses, "power", "mechanical_losses")
    torque = point["p_ag"] / omega_s
    z_th = z1 * zm / (z1 + zm)
    v_th = v * abs(zm / (z1 + zm))
    root = math.sqrt(z_th.real ** 2 + (z_th.imag + x2) ** 2)
    s_max = r2 / root
    t_max = 3 * v_th ** 2 / (2 * omega_s * (z_th.real + root))
    start = solve(1.0)
    i_line = abs(point["i1"]) * (SQRT3 if connection == "delta" else 1)
    balance = point["p_cu1"] + point["p_fe"] + point["p_ag"]
    return {"synchronous_speed_rpm": n_sync, "slip": s, "speed_rpm": n_sync * (1 - s),
            "I_line_A": i_line, "power_factor": math.cos(cmath.phase(point["z"])), "P_in_W": point["p_in"],
            "losses_W": {"stator_copper": point["p_cu1"], "iron": point["p_fe"], "rotor_copper": s * point["p_ag"],
                         "mechanical": p_mech - p_out},
            "P_airgap_W": point["p_ag"], "P_mech_W": p_mech, "P_out_W": p_out, "torque_Nm": torque,
            "efficiency": p_out / point["p_in"] if point["p_in"] > 0 else None,
            "max_torque_Nm": t_max, "slip_at_max_torque": s_max,
            "starting": {"I_line_A": abs(start["i1"]) * (SQRT3 if connection == "delta" else 1),
                         "torque_Nm": start["p_ag"] / omega_s},
            "check": {"method": "power balance: P_in = stator copper + iron + air-gap power",
                      "P_in_from_losses_W": balance, "agrees": _agree(balance, point["p_in"])},
            "notes": ["Thevenin equivalent for the maximum torque; parameters at rated temperature and frequency"]}


def motor_nameplate(P: Any, V: Any, efficiency: float, pf: float, poles: int | None = None, speed: Any = None,
                    frequency: Any = "50 Hz", phases: int = 3, starting_current_ratio: float | None = None) -> dict:
    """Rated current, input power, losses, torque, slip and star-delta starting from a motor nameplate."""
    _phases(phases)
    p, v = q(P, "power", "P"), q(V, "voltage", "V")
    eta, cos_phi = float(efficiency), float(pf)
    if not (0 < eta <= 1 and 0 < cos_phi <= 1):
        raise ElectricalError("efficiency and pf between 0 and 1 (e.g. 0.9)")
    k = SQRT3 if phases == 3 else 1.0
    p_in = p / eta
    current = p_in / (k * v * cos_phi)
    out: dict[str, Any] = {"I_rated_A": current, "P_in_W": p_in, "losses_W": p_in - p, "S_VA": p_in / cos_phi,
                           "Q_var": p_in * math.tan(math.acos(cos_phi))}
    f = q(frequency, "frequency", "frequency")
    if poles:
        out["synchronous_speed_rpm"] = 120 * f / int(poles)
    if speed is not None:
        n = q(speed, "angular_velocity", "speed") * 60 / (2 * math.pi)
        out["torque_rated_Nm"] = p / (2 * math.pi * n / 60)
        if poles:
            out["slip"] = (out["synchronous_speed_rpm"] - n) / out["synchronous_speed_rpm"]
    if starting_current_ratio:
        direct = current * float(starting_current_ratio)
        out["starting_current_A"] = {"direct_on_line": direct, "star_delta": direct / 3}
        out["notes"] = ["star-delta start: line current and torque about 1/3 of direct-on-line (the motor must be "
                        "rated for delta at the supply voltage)"]
    out["check"] = {"method": "I = S / (k·V) with S = P / (η·pf)", "agrees": _agree(out["S_VA"] / (k * v), current)}
    return out


# --------------------------------------------------------------------------- #
# DC motor, synchronous generator
# --------------------------------------------------------------------------- #

def dc_motor(V: Any, Ra: Any, k: float | None = None, I: Any = None, torque: Any = None, E: Any = None,
             speed: Any = None, rotational_losses: Any = 0) -> dict:
    """
    Separately excited (or permanent-magnet) DC motor: V = E + Ra·I, E = k·ω, T = k·I. Give k (V·s/rad = N·m/A) or a
    known (E, speed) pair to find it; then the current I or the torque.
    """
    v, ra = q(V, "voltage", "V"), q(Ra, "resistance", "Ra")
    if k is None:
        if E is None or speed is None:
            raise ElectricalError("give k, or E with the speed at which it was measured")
        k = q(E, "voltage", "E") / q(speed, "angular_velocity", "speed")
    k = float(k)
    if k <= 0:
        raise ElectricalError("k must be positive")
    if I is not None:
        current = q(I, "current", "I")
    elif torque is not None:
        current = q(torque, "torque", "torque") / k
    else:
        raise ElectricalError("give I or torque")
    e = v - ra * current
    omega = e / k
    t = k * current
    p_dev = e * current
    p_out = p_dev - q(rotational_losses, "power", "rotational_losses")
    p_in = v * current
    return {"k": k, "I_A": current, "E_V": e, "speed_rpm": omega * 60 / (2 * math.pi), "torque_Nm": t,
            "P_developed_W": p_dev, "P_out_W": p_out, "P_in_W": p_in,
            "efficiency": p_out / p_in if p_in > 0 else None, "no_load_speed_rpm": v / k * 60 / (2 * math.pi),
            "starting_current_A": v / ra if ra > 0 else None,
            "check": {"method": "P_developed = T·ω", "agrees": _agree(t * omega, p_dev)}}


def synchronous_generator(V: Any, Xs: Any, P: Any, pf: float | None = None, Q: Any = None, Ra: Any = 0,
                          leading: bool = False) -> dict:
    """
    Cylindrical-rotor synchronous generator, star connected: V line-to-line at the terminals, Xs per phase, P and
    pf (or Q) delivered. EMF E, load angle δ, maximum power (Ra neglected for the limit).
    """
    v = q(V, "voltage", "V") / SQRT3
    xs, ra = q(Xs, "resistance", "Xs"), q(Ra, "resistance", "Ra")
    p = q(P, "power", "P")
    if Q is not None:
        qq = q(Q, "reactive_power", "Q")
    elif pf is not None:
        qq = p * math.tan(math.acos(float(pf))) * (-1 if leading else 1)
    else:
        raise ElectricalError("give pf or Q")
    current = ((p + 1j * qq) / (3 * v)).conjugate()
    e = v + current * complex(ra, xs)
    delta = cmath.phase(e)
    out = {"E_phase_V": abs(e), "E_line_V": abs(e) * SQRT3, "load_angle_deg": math.degrees(delta),
           "I_A": polar(current), "P_max_W": 3 * abs(e) * v / xs if xs else None}
    if ra == 0:
        from_angle = 3 * abs(e) * v * math.sin(delta) / xs
        out["check"] = {"method": "P = 3·E·V·sin δ / Xs", "P_W": from_angle, "agrees": _agree(from_angle, p)}
    out["excitation"] = "over-excited (delivers reactive power)" if qq > 0 else (
        "under-excited (absorbs reactive power)" if qq < 0 else "unity power factor")
    return out


# --------------------------------------------------------------------------- #
# Power electronics
# --------------------------------------------------------------------------- #

RECTIFIERS = {
    # kind: (pulses, peak of the segment voltage from the given rms, description)
    "single_half": (1, "single-phase half-wave, resistive load"),
    "single_bridge": (2, "single-phase full bridge (fully controlled, continuous current)"),
    "three_half": (3, "three-phase half-wave (midpoint), continuous current; V = phase voltage"),
    "three_bridge": (6, "three-phase six-pulse bridge, continuous current; V = line-to-line voltage"),
}


def rectifier(kind: str, V: Any, alpha: float = 0.0, frequency: Any = "50 Hz", R_load: Any = None) -> dict:
    """Average DC voltage of an ideal line-commutated rectifier (diodes: alpha = 0; thyristors: firing angle)."""
    if kind not in RECTIFIERS:
        raise ElectricalError(f"kind: one of {', '.join(RECTIFIERS)}")
    pulses, description = RECTIFIERS[kind]
    v = q(V, "voltage", "V")
    a = math.radians(float(alpha))
    f = q(frequency, "frequency", "frequency")
    peak = math.sqrt(2) * v
    if kind == "single_half":
        if not 0 <= a <= math.pi:
            raise ElectricalError("alpha between 0 and 180 deg")
        vdc = peak / (2 * math.pi) * (1 + math.cos(a))
        theta = np.linspace(a, math.pi, 20001)
        numeric = float(np.trapezoid(peak * np.sin(theta), theta) / (2 * math.pi))
        piv = peak
    else:
        if not 0 <= a <= math.pi:
            raise ElectricalError("alpha between 0 and 180 deg (above 90 deg: inverter operation)")
        segment_peak = peak                     # the peak of the voltage of each conducting segment (see V)
        width = math.pi / pulses if pulses > 1 else math.pi
        vdc = segment_peak * pulses / math.pi * math.sin(width) * math.cos(a)
        theta = np.linspace(-width + a, width + a, 20001)
        numeric = float(np.trapezoid(segment_peak * np.cos(theta), theta) / (2 * width))
        piv = peak * (SQRT3 if kind == "three_half" else 1)
    out = {"kind": description, "V_dc_average_V": vdc, "ripple_frequency_Hz": pulses * f, "peak_inverse_V": piv,
           "check": {"method": "numerical average of the output waveform", "V_dc_V": numeric,
                     "agrees": _agree(numeric, vdc, rel=1e-5, absolute=1e-6)}}
    if R_load is not None:
        r = q(R_load, "resistance", "R_load")
        out["I_dc_A"] = vdc / r
        out["P_dc_W"] = vdc ** 2 / r
    if a > math.pi / 2 and kind != "single_half":
        out["notes"] = ["negative average voltage: inverter operation (needs a DC source on the DC side)"]
    return out


def dc_dc(kind: str, Vin: Any, frequency: Any, Vout: Any = None, duty: float | None = None, L: Any = None,
          C: Any = None, Iout: Any = None) -> dict:
    """Ideal buck / boost / buck_boost (inverting) converter in continuous conduction: duty, ripples, boundary."""
    if kind not in ("buck", "boost", "buck_boost"):
        raise ElectricalError("kind: buck, boost or buck_boost")
    vin = q(Vin, "voltage", "Vin")
    fs = q(frequency, "frequency", "frequency")
    if duty is None:
        if Vout is None:
            raise ElectricalError("give Vout or duty")
        vout = abs(q(Vout, "voltage", "Vout"))
        duty = {"buck": vout / vin, "boost": 1 - vin / vout, "buck_boost": vout / (vin + vout)}[kind]
    d = float(duty)
    if not 0 < d < 1:
        raise ElectricalError(f"duty {d:.3g} out of (0, 1): the {kind} cannot give that output voltage")
    vout = {"buck": vin * d, "boost": vin / (1 - d), "buck_boost": vin * d / (1 - d)}[kind]
    out: dict[str, Any] = {"duty": d, "Vout_V": vout if kind != "buck_boost" else -vout}
    if kind == "buck":
        balance = (vin - vout) * d - vout * (1 - d)
    else:
        balance = vin * d - (vout - vin if kind == "boost" else vout) * (1 - d)
    out["check"] = {"method": "inductor volt-second balance", "residual_V": balance,
                    "agrees": abs(balance) < 1e-9 * max(vin, vout)}
    io = q_opt(Iout, "current", "Iout")
    if L is not None:
        inductance = q(L, "inductance", "L")
        ripple = ((vin - vout) * d if kind == "buck" else vin * d) / (inductance * fs)
        out["inductor_ripple_A"] = ripple
        if io is not None:
            il = io if kind == "buck" else io / (1 - d)
            out["inductor_current_avg_A"] = il
            out["inductor_peak_A"] = il + ripple / 2
            out["continuous_conduction"] = il > ripple / 2
            if not out["continuous_conduction"]:
                out["warnings"] = ["discontinuous conduction: the CCM formulas do not hold (raise L or the load)"]
    if C is not None and io is not None:
        capacitance = q(C, "capacitance", "C")
        if kind == "buck":
            if "inductor_ripple_A" in out:
                out["output_ripple_V"] = out["inductor_ripple_A"] / (8 * fs * capacitance)
        else:
            out["output_ripple_V"] = io * d / (fs * capacitance)
    out["notes"] = ["ideal switches and components (no ESR, no diode drop): real converters need a few % more duty"]
    return out
