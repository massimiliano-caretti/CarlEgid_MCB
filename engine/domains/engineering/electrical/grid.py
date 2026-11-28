"""
Transmission and distribution: per-unit system and change of base, overhead line parameters from the geometry
(GMR / GMD, bundles), line models (short, nominal π, long line with distributed parameters: ABCD constants, sending
end, losses, regulation), AC load flow by Newton-Raphson (polar, MATPOWER conventions for branches with taps and
phase shifters, bus shunts), symmetrical three-phase faults through the bus impedance matrix, primary frequency
control with droops, transient stability of a machine against an infinite bus (equal-area criterion and the swing
equation integrated numerically).

Bus data uses MW / Mvar and per-unit voltages; branch impedances are per unit on base_MVA. pandapower, PyPSA and
the MATPOWER .m cases of files.py cover larger studies (run_python, when the user installed them).

Checks: the propagation speed 1/√(LC) just below the speed of light; AD - BC = 1 of the line; the power mismatch at
every bus after the load flow; the fault voltages from Zbus vs a direct solution of the faulted network; the
numerical critical clearing time vs the closed form (fault with zero transfer); the droop shares adding up to the
load step.
"""

from __future__ import annotations

import cmath
import math
from typing import Any, Sequence

import numpy as np

from engine.domains.engineering.electrical import ElectricalError
from engine.domains.engineering.electrical.units import polar, q

SQRT3 = math.sqrt(3)
EPS0 = 8.8541878128e-12
C_LIGHT = 299_792_458.0


def _agree(a: float, b: float, rel: float = 1e-6, absolute: float = 1e-9) -> bool:
    return abs(a - b) <= max(absolute, rel * max(abs(a), abs(b)))


# --------------------------------------------------------------------------- #
# Per unit
# --------------------------------------------------------------------------- #

def per_unit(base_MVA: float, base_kV: float, Z: Any = None, I: Any = None, Z_pu: float | None = None,
             old_base_MVA: float | None = None, old_base_kV: float | None = None) -> dict:
    """Base impedance and current; ohms or amperes to per unit; a per-unit impedance moved to a new base."""
    s, v = float(base_MVA) * 1e6, float(base_kV) * 1e3
    if s <= 0 or v <= 0:
        raise ElectricalError("bases must be positive")
    z_base, i_base = v ** 2 / s, s / (SQRT3 * v)
    out: dict[str, Any] = {"Z_base_ohm": z_base, "I_base_A": i_base}
    if Z is not None:
        z = q(Z, "resistance", "Z")
        out["Z_pu"] = z / z_base
    if I is not None:
        out["I_pu"] = q(I, "current", "I") / i_base
    if Z_pu is not None:
        if old_base_MVA is None or old_base_kV is None:
            raise ElectricalError("give old_base_MVA and old_base_kV with Z_pu")
        new = float(Z_pu) * (float(old_base_kV) / float(base_kV)) ** 2 * (float(base_MVA) / float(old_base_MVA))
        ohms = float(Z_pu) * (float(old_base_kV) * 1e3) ** 2 / (float(old_base_MVA) * 1e6)
        out["Z_pu_new_base"] = new
        out["check"] = {"method": "through ohms", "agrees": _agree(ohms / z_base, new)}
    return out


# --------------------------------------------------------------------------- #
# Lines
# --------------------------------------------------------------------------- #

def line_parameters(conductor_diameter: Any, spacing: Any, resistance: Any = None, gmr: Any = None,
                    bundle: int = 1, bundle_spacing: Any = None, frequency: Any = "50 Hz", voltage: Any = None,
                    length: Any = None) -> dict:
    """
    Transposed three-phase overhead line: L = 2·10⁻⁷·ln(GMD/GMR) H/m, C = 2πε₀ / ln(GMD/r) F/m. spacing: one
    distance (symmetric) or [d_ab, d_bc, d_ca]; GMR default 0.7788·r (solid round conductor: give the stranded
    conductor's GMR from its datasheet); bundles of n sub-conductors on a regular polygon of side bundle_spacing.
    """
    r = q(conductor_diameter, "length", "conductor_diameter") / 2
    spacings = spacing if isinstance(spacing, (list, tuple)) else [spacing] * 3
    if len(spacings) != 3:
        raise ElectricalError("spacing: one distance or [d_ab, d_bc, d_ca]")
    d = [q(x, "length", "spacing") for x in spacings]
    gmd = (d[0] * d[1] * d[2]) ** (1 / 3)
    g = q(gmr, "length", "gmr") if gmr is not None else r * math.exp(-0.25)
    n = int(bundle)
    if n > 1:
        if bundle_spacing is None:
            raise ElectricalError("give bundle_spacing for a bundle")
        radius = q(bundle_spacing, "length", "bundle_spacing") / (2 * math.sin(math.pi / n))
        g = (n * g * radius ** (n - 1)) ** (1 / n)
        r_eq = (n * r * radius ** (n - 1)) ** (1 / n)
    else:
        r_eq = r
    if gmd <= g:
        raise ElectricalError("the phase spacing must be larger than the conductor")
    f = q(frequency, "frequency", "frequency")
    inductance = 2e-7 * math.log(gmd / g)
    capacitance = 2 * math.pi * EPS0 / math.log(gmd / r_eq)
    omega = 2 * math.pi * f
    out: dict[str, Any] = {"GMD_m": gmd, "GMR_m": g, "L_mH_per_km": inductance * 1e6, "X_ohm_per_km": omega *
                           inductance * 1e3, "C_nF_per_km": capacitance * 1e12, "B_uS_per_km": omega * capacitance * 1e9}
    r_km = None
    if resistance is not None:
        r_km = q(resistance, "resistance_per_length", "resistance") * 1e3 / n
        out["R_ohm_per_km"] = r_km
    zc = math.sqrt(inductance / capacitance)
    out["surge_impedance_ohm"] = zc
    if voltage is not None:
        v = q(voltage, "voltage", "voltage")
        out["SIL_MW"] = v ** 2 / zc / 1e6
    if length is not None:
        km = q(length, "length", "length") / 1e3
        out["per_line"] = {"X_ohm": out["X_ohm_per_km"] * km, "B_S": out["B_uS_per_km"] * km * 1e-6,
                           "R_ohm": r_km * km if r_km is not None else None}
    speed = 1 / math.sqrt(inductance * capacitance)
    out["check"] = {"method": "propagation speed 1/√(LC) just below c", "fraction_of_c": speed / C_LIGHT,
                    "agrees": 0.85 < speed / C_LIGHT <= 1.0 + 1e-9}
    return out


def line_model(length: Any, R: Any, X: Any, V_receiving: Any, P_receiving: Any, B: Any = 0, pf: float = 0.9,
               Q_receiving: Any = None, model: str = "auto", leading: bool = False, frequency: Any = "50 Hz") -> dict:
    """
    Sending-end conditions of a three-phase line: R and X per km ('0.05 ohm/km'), B the shunt susceptance as a
    number in µS/km, the receiving line-to-line voltage, P and pf (or Q).
    model: short (< 80 km), medium (nominal π, < 250 km), long (exact), auto by length.
    """
    km = q(length, "length", "length") / 1e3
    r = q(R, "resistance_per_length", "R") * 1e3
    x = q(X, "resistance_per_length", "X") * 1e3
    b = float(B) * 1e-6                                   # S/km from µS/km
    if model == "auto":
        model = "short" if km < 80 else ("medium" if km < 250 else "long")
    z = complex(r, x) * km
    y = complex(0, b) * km
    if model == "short":
        a_, b_, c_, d_ = 1, z, 0, 1
    elif model == "medium":
        a_ = 1 + z * y / 2
        a_, b_, c_, d_ = a_, z, y * (1 + z * y / 4), a_
    elif model == "long":
        if b == 0:
            raise ElectricalError("the long-line model needs B")
        gamma_l = cmath.sqrt(z * y)
        zc = cmath.sqrt(z / y)
        a_ = cmath.cosh(gamma_l)
        a_, b_, c_, d_ = a_, zc * cmath.sinh(gamma_l), cmath.sinh(gamma_l) / zc, a_
    else:
        raise ElectricalError("model: short, medium, long or auto")
    vr_line = q(V_receiving, "voltage", "V_receiving")
    vr = vr_line / SQRT3
    pr = q(P_receiving, "power", "P_receiving")
    if Q_receiving is not None:
        qr = q(Q_receiving, "reactive_power", "Q_receiving")
    else:
        qr = pr * math.tan(math.acos(float(pf))) * (-1 if leading else 1)
    ir = ((pr + 1j * qr) / (3 * vr)).conjugate()
    vs = a_ * vr + b_ * ir
    i_s = c_ * vr + d_ * ir
    ss = 3 * vs * i_s.conjugate()
    regulation = (abs(vs) / abs(a_) - vr) / vr * 100
    determinant = a_ * d_ - b_ * c_
    return {"model": model, "ABCD": {"A": polar(complex(a_)), "B_ohm": polar(complex(b_)), "C_S": polar(complex(c_)),
                                     "D": polar(complex(d_))},
            "V_sending_line_V": abs(vs) * SQRT3, "sending_angle_deg": math.degrees(cmath.phase(vs)),
            "I_sending_A": abs(i_s), "I_receiving_A": abs(ir), "P_sending_W": ss.real, "Q_sending_var": ss.imag,
            "losses_W": ss.real - pr, "efficiency": pr / ss.real if ss.real > 0 else None,
            "regulation_pct": regulation,
            "check": {"method": "AD - BC = 1 (reciprocal two-port)", "agrees": abs(determinant - 1) < 1e-9}}


# --------------------------------------------------------------------------- #
# Load flow
# --------------------------------------------------------------------------- #

def _bus_table(buses: Sequence[dict]) -> tuple[list, dict]:
    ids = []
    for bus in buses:
        if "id" not in bus:
            raise ElectricalError("every bus needs an id")
        ids.append(str(bus["id"]))
    if len(set(ids)) != len(ids):
        raise ElectricalError("duplicate bus ids")
    return ids, {name: i for i, name in enumerate(ids)}


def admittance_matrix(buses: Sequence[dict], branches: Sequence[dict], base_MVA: float,
                      extra_shunts: dict | None = None) -> tuple[np.ndarray, list, dict, list]:
    """Ybus (MATPOWER branch model: series r + jx, total charging b, tap ratio, phase shift), with bus shunts."""
    ids, index = _bus_table(buses)
    n = len(ids)
    y = np.zeros((n, n), dtype=complex)
    models = []
    for k, branch in enumerate(branches):
        if not branch.get("status", 1):
            models.append(None)
            continue
        f, t = index.get(str(branch.get("from"))), index.get(str(branch.get("to")))
        if f is None or t is None:
            raise ElectricalError(f"branch {k + 1}: unknown bus")
        r, x = float(branch.get("r", 0)), float(branch.get("x", 0))
        if r == 0 and x == 0:
            raise ElectricalError(f"branch {k + 1}: zero impedance")
        ys = 1 / complex(r, x)
        b = float(branch.get("b", 0))
        ratio = float(branch.get("ratio", 0) or 1)
        tap = ratio * cmath.exp(1j * math.radians(float(branch.get("angle", 0))))
        ytt = ys + 1j * b / 2
        yff = ytt / (tap * tap.conjugate())
        yft, ytf = -ys / tap.conjugate(), -ys / tap
        y[f, f] += yff
        y[t, t] += ytt
        y[f, t] += yft
        y[t, f] += ytf
        models.append((f, t, yff, yft, ytf, ytt))
    for i, bus in enumerate(buses):
        y[i, i] += complex(float(bus.get("Gs", 0)), float(bus.get("Bs", 0))) / base_MVA
    for i, value in (extra_shunts or {}).items():
        y[i, i] += value
    return y, ids, index, models


def load_flow(buses: Sequence[dict], branches: Sequence[dict], base_MVA: float = 100.0, tolerance: float = 1e-8,
              max_iterations: int = 30) -> dict:
    """
    Newton-Raphson AC load flow. buses [{id, type: slack | pv | pq, V (pu), angle (deg), Pd, Qd (load MW / Mvar),
    Pg (MW), Qmin / Qmax (Mvar, reported only), Gs / Bs (MW / Mvar at 1 pu), base_kV}]; branches [{from, to, r, x,
    b (pu on base_MVA), ratio, angle (deg), status}]. Q limits are not enforced (violations are reported).
    """
    base = float(base_MVA)
    y, ids, index, models = admittance_matrix(buses, branches, base)
    kinds = [str(b.get("type", "pq")).lower() for b in buses]
    if kinds.count("slack") != 1:
        raise ElectricalError("exactly one slack bus")
    if any(k not in ("slack", "pv", "pq") for k in kinds):
        raise ElectricalError("bus type: slack, pv or pq")
    vm = np.array([float(b.get("V", 1.0)) if k != "pq" else 1.0 for b, k in zip(buses, kinds)])
    va = np.array([math.radians(float(b.get("angle", 0.0))) if k == "slack" else 0.0 for b, k in zip(buses, kinds)])
    p_spec = np.array([(float(b.get("Pg", 0)) - float(b.get("Pd", 0))) / base for b in buses])
    q_spec = np.array([(float(b.get("Qg", 0)) - float(b.get("Qd", 0))) / base for b in buses])
    pvpq = [i for i, k in enumerate(kinds) if k != "slack"]
    pq = [i for i, k in enumerate(kinds) if k == "pq"]
    converged, iterations, mismatch = False, 0, float("inf")
    for iterations in range(1, int(max_iterations) + 1):
        v = vm * np.exp(1j * va)
        s = v * np.conj(y @ v)
        dp = p_spec - s.real
        dq = q_spec - s.imag
        f_vec = np.concatenate([dp[pvpq], dq[pq]])
        mismatch = float(np.max(np.abs(f_vec))) if f_vec.size else 0.0
        if mismatch < tolerance:
            converged = True
            break
        i_bus = y @ v
        dv = np.diag(v)
        ds_dva = 1j * dv @ np.conj(np.diag(i_bus) - y @ dv)
        unit = np.diag(v / np.abs(v))
        ds_dvm = dv @ np.conj(y @ unit) + np.conj(np.diag(i_bus)) @ unit
        jac = np.block([[ds_dva.real[np.ix_(pvpq, pvpq)], ds_dvm.real[np.ix_(pvpq, pq)]],
                        [ds_dva.imag[np.ix_(pq, pvpq)], ds_dvm.imag[np.ix_(pq, pq)]]])
        try:
            dx = np.linalg.solve(jac, f_vec)
        except np.linalg.LinAlgError:
            raise ElectricalError("singular Jacobian: islanded buses or no solution") from None
        va[pvpq] += dx[:len(pvpq)]
        vm[pq] += dx[len(pvpq):]
    v = vm * np.exp(1j * va)
    s = v * np.conj(y @ v) * base
    loads = np.array([complex(float(b.get("Pd", 0)), float(b.get("Qd", 0))) for b in buses])
    generation = s + loads
    out_buses = []
    warnings = []
    for i, bus in enumerate(buses):
        row = {"id": ids[i], "type": kinds[i], "V_pu": vm[i], "angle_deg": math.degrees(va[i])}
        if bus.get("base_kV"):
            row["V_kV"] = vm[i] * float(bus["base_kV"])
        if kinds[i] != "pq":
            row["Pg_MW"], row["Qg_Mvar"] = generation[i].real, generation[i].imag
            qmin, qmax = bus.get("Qmin"), bus.get("Qmax")
            if (qmin is not None and generation[i].imag < float(qmin) - 1e-6) or \
                    (qmax is not None and generation[i].imag > float(qmax) + 1e-6):
                warnings.append(f"bus {ids[i]}: Q {generation[i].imag:.2f} Mvar outside its limits")
        if not 0.9 <= vm[i] <= 1.1:
            warnings.append(f"bus {ids[i]}: voltage {vm[i]:.3f} pu outside 0.9-1.1")
        out_buses.append(row)
    flows = []
    losses = 0j
    for k, model in enumerate(models):
        if model is None:
            continue
        f, t, yff, yft, ytf, ytt = model
        sf = v[f] * np.conj(yff * v[f] + yft * v[t]) * base
        st = v[t] * np.conj(ytf * v[f] + ytt * v[t]) * base
        losses += sf + st
        row = {"from": ids[f], "to": ids[t], "P_from_MW": sf.real, "Q_from_Mvar": sf.imag, "P_to_MW": st.real,
               "Q_to_Mvar": st.imag, "loss_MW": (sf + st).real}
        rate = branches[k].get("rateA")
        if rate:
            row["loading_pct"] = max(abs(sf), abs(st)) / float(rate) * 100
            if row["loading_pct"] > 100:
                warnings.append(f"branch {ids[f]}-{ids[t]} overloaded: {row['loading_pct']:.0f} %")
        flows.append(row)
    out: dict[str, Any] = {"converged": converged, "iterations": iterations, "buses": out_buses, "branches": flows,
                           "total_generation_MW": float(generation.real.sum()), "total_load_MW": float(loads.real.sum()),
                           "losses_MW": losses.real, "losses_Mvar": losses.imag,
                           "check": {"method": "largest power mismatch at the PV / PQ buses (per unit)",
                                     "max_mismatch_pu": mismatch, "agrees": converged}}
    if not converged:
        warnings.insert(0, "the load flow did NOT converge: the results are not valid")
    if warnings:
        out["warnings"] = warnings
    return out


def fault(buses: Sequence[dict], branches: Sequence[dict], fault_bus: Any, generators: Sequence[dict],
          base_MVA: float = 100.0, Zf: Any = 0, prefault_V: float = 1.0, base_kV: float | None = None) -> dict:
    """
    Symmetrical three-phase fault (classical: loads neglected, flat pre-fault voltage): generators [{bus, x (pu
    subtransient on base_MVA), r?}]; Zf the fault impedance in pu. Fault current, bus voltages during the fault,
    branch currents, short-circuit power.
    """
    base = float(base_MVA)
    ids, index = _bus_table(buses)
    shunts: dict[int, complex] = {}
    for g in generators:
        i = index.get(str(g.get("bus")))
        if i is None:
            raise ElectricalError(f"generator at unknown bus {g.get('bus')!r}")
        shunts[i] = shunts.get(i, 0j) + 1 / complex(float(g.get("r", 0)), float(g["x"]))
    y, ids, index, models = admittance_matrix(buses, branches, base, shunts)
    k = index.get(str(fault_bus))
    if k is None:
        raise ElectricalError("unknown fault bus")
    try:
        zbus = np.linalg.inv(y)
    except np.linalg.LinAlgError:
        raise ElectricalError("singular network: give at least one generator") from None
    zf = complex(Zf) if not isinstance(Zf, str) else complex(Zf.replace(" ", ""))
    vpre = float(prefault_V)
    i_f = vpre / (zbus[k, k] + zf)
    voltages = vpre - zbus[:, k] * i_f
    # independent: solve the faulted network with the Norton sources of the generators
    y_fault = y.copy()
    if zf == 0:
        keep = [i for i in range(len(ids)) if i != k]
        sources = np.array([vpre * shunts.get(i, 0j) for i in range(len(ids))])
        direct = np.zeros(len(ids), dtype=complex)
        direct[keep] = np.linalg.solve(y_fault[np.ix_(keep, keep)], sources[keep])
    else:
        y_fault[k, k] += 1 / zf
        sources = np.array([vpre * shunts.get(i, 0j) for i in range(len(ids))])
        direct = np.linalg.solve(y_fault, sources)
    flows = []
    for model in models:
        if model is None:
            continue
        f, t, yff, yft, _ytf, _ytt = model
        current = yff * voltages[f] + yft * voltages[t]
        flows.append({"from": ids[f], "to": ids[t], "I_pu": abs(current)})
    out: dict[str, Any] = {"fault_bus": ids[k], "I_fault_pu": abs(i_f), "Z_thevenin_pu": polar(complex(zbus[k, k])),
                           "S_short_circuit_MVA": abs(i_f) * base * vpre,
                           "bus_voltages_pu": {ids[i]: abs(voltages[i]) for i in range(len(ids))},
                           "branch_currents": flows,
                           "check": {"method": "voltages from Zbus vs the faulted network solved directly",
                                     "agrees": bool(np.allclose(voltages, direct, atol=1e-9))}}
    if base_kV:
        i_base = base * 1e6 / (SQRT3 * float(base_kV) * 1e3)
        out["I_fault_kA"] = abs(i_f) * i_base / 1e3
    out["notes"] = ["classical method: loads and pre-fault currents neglected; IEC 60909 adds the voltage factor c "
                    "(prefault_V = 1.1 for the maximum current) and correction factors"]
    return out


# --------------------------------------------------------------------------- #
# Frequency, stability
# --------------------------------------------------------------------------- #

def droop(generators: Sequence[dict], load_step: Any, frequency: Any = "50 Hz", load_damping: float = 0.0) -> dict:
    """
    Primary frequency control: generators [{name, P_rated (MW), droop (%)}], a load increase (MW); the steady
    frequency deviation Δf = -ΔP / (Σ P_i / (R_i·f0) + D) and each unit's share. load_damping D in MW/Hz.
    """
    f0 = q(frequency, "frequency", "frequency")
    step = q(load_step, "power", "load_step") / 1e6 if isinstance(load_step, str) else float(load_step)
    gains = []
    for i, g in enumerate(generators):
        rated = float(g.get("P_rated", 0))
        r = float(g.get("droop", 5)) / 100
        if rated <= 0 or r <= 0:
            raise ElectricalError(f"generator {i + 1}: P_rated and droop must be positive")
        gains.append((str(g.get("name") or f"G{i + 1}"), rated / (r * f0)))
    if not gains:
        raise ElectricalError("give the generators")
    stiffness = sum(k for _, k in gains) + float(load_damping)
    df = -step / stiffness
    shares = [{"name": name, "delta_P_MW": -k * df} for name, k in gains]
    total = sum(s["delta_P_MW"] for s in shares) - float(load_damping) * df
    return {"delta_f_Hz": df, "frequency_Hz": f0 + df, "stiffness_MW_per_Hz": stiffness, "shares": shares,
            "check": {"method": "Σ ΔP of the units + load damping = load step", "agrees": _agree(total, step)}}


def stability(Pm: float, Pmax_prefault: float, H: float, Pmax_fault: float = 0.0, Pmax_postfault: float | None = None,
              frequency: Any = "50 Hz", clearing_time: Any = None) -> dict:
    """
    One machine against an infinite bus, classical model: mechanical power Pm and the transfer limits before /
    during / after the fault (pu), inertia H (s). Critical clearing angle by the equal-area criterion; critical
    clearing time by integrating the swing equation; with clearing_time, whether the machine stays in step.
    """
    f0 = q(frequency, "frequency", "frequency")
    pm, p1, p2 = float(Pm), float(Pmax_prefault), float(Pmax_fault)
    p3 = float(Pmax_postfault) if Pmax_postfault is not None else p1
    if not 0 < pm < p1 or pm >= p3:
        raise ElectricalError("need 0 < Pm < Pmax before and after the fault")
    omega_s = 2 * math.pi * f0
    d0 = math.asin(pm / p1)
    dmax = math.pi - math.asin(pm / p3)
    num = pm * (dmax - d0) + p3 * math.cos(dmax) - p2 * math.cos(d0)
    cos_cr = num / (p3 - p2)
    if not -1 <= cos_cr <= 1:
        raise ElectricalError("no critical clearing angle: the system is stable for any clearing time or never")
    dcr = math.acos(cos_cr)
    step = 1e-4

    def swing(delta, speed, pmax):
        return speed, omega_s / (2 * float(H)) * (pm - pmax * math.sin(delta))

    delta, speed, t = d0, 0.0, 0.0
    t_cr = None
    while t < 10:
        k1 = swing(delta, speed, p2)
        k2 = swing(delta + step / 2 * k1[0], speed + step / 2 * k1[1], p2)
        k3 = swing(delta + step / 2 * k2[0], speed + step / 2 * k2[1], p2)
        k4 = swing(delta + step * k3[0], speed + step * k3[1], p2)
        new = delta + step / 6 * (k1[0] + 2 * k2[0] + 2 * k3[0] + k4[0])
        speed += step / 6 * (k1[1] + 2 * k2[1] + 2 * k3[1] + k4[1])
        if new >= dcr:
            t_cr = t + step * (dcr - delta) / (new - delta)
            break
        delta, t = new, t + step
    out: dict[str, Any] = {"delta0_deg": math.degrees(d0), "delta_max_deg": math.degrees(dmax),
                           "critical_clearing_angle_deg": math.degrees(dcr), "critical_clearing_time_s": t_cr}
    if p2 == 0 and t_cr is not None:
        closed = math.sqrt(4 * float(H) * (dcr - d0) / (omega_s * pm))
        out["check"] = {"method": "closed form t = √(4H(δcr-δ0)/(ωs·Pm)) for zero transfer during the fault",
                        "critical_clearing_time_s": closed, "agrees": abs(closed - t_cr) < 1e-3}
    if clearing_time is not None and t_cr is not None:
        tc = q(clearing_time, "time", "clearing_time")
        out["clearing_time_s"] = tc
        out["stable"] = tc < t_cr
    return out


def matpower_case(case: dict) -> tuple[list, list, float]:
    """buses / branches of load_flow from a parsed MATPOWER case (files.read_matpower)."""
    base = float(case.get("baseMVA", 100))
    types = {1: "pq", 2: "pv", 3: "slack"}
    gens: dict[int, list] = {}
    for row in case.get("gen", []):
        if len(row) > 7 and not row[7]:
            continue
        gens.setdefault(int(row[0]), []).append(row)
    buses = []
    for row in case.get("bus", []):
        number, kind = int(row[0]), int(row[1])
        if kind == 4:
            continue
        on = gens.get(number, [])
        bus = {"id": str(number), "type": types.get(kind, "pq"), "Pd": row[2], "Qd": row[3], "Gs": row[4],
               "Bs": row[5], "V": row[7], "angle": row[8], "base_kV": row[9]}
        if on:
            bus["Pg"] = sum(g[1] for g in on)
            bus["Qg"] = sum(g[2] for g in on)          # fixed injection of a generator at a PQ bus (MATPOWER)
            bus["Qmax"], bus["Qmin"] = sum(g[3] for g in on), sum(g[4] for g in on)
            if kind in (2, 3):
                bus["V"] = on[0][5]
        elif kind == 2:
            bus["type"] = "pq"
        buses.append(bus)
    branches = [{"from": str(int(r[0])), "to": str(int(r[1])), "r": r[2], "x": r[3], "b": r[4], "rateA": r[5],
                 "ratio": r[8], "angle": r[9], "status": int(r[10]) if len(r) > 10 else 1}
                for r in case.get("branch", [])]
    return buses, branches, base

