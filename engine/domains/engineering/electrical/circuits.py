"""
AC (and DC) circuit theory: impedances of series / parallel elements, complex power (P, Q, S, power factor),
power-factor correction with capacitors, balanced three-phase systems (line / phase quantities in star and delta),
star-delta conversion, unbalanced star loads with or without neutral (Millman), nodal analysis of a linear network
with voltage and current sources (modified nodal analysis, AC at one frequency or DC), harmonics and THD.

Each result carries a "check" computed another way where one exists: S² = P² + Q², the power factor recomputed
after the correction, the delta of a star converted back, Kirchhoff's current law at the star point, Tellegen's
theorem (the complex powers of all the branches of a network add up to zero), the THD from the samples vs from the
harmonic list. Symbolic circuit analysis (lcapy, SymPy) and SPICE simulation run through run_python.
"""

from __future__ import annotations

import cmath
import math
from typing import Any, Sequence

import numpy as np

from engine.domains.engineering.electrical import ElectricalError
from engine.domains.engineering.electrical.units import angle, impedance as read_impedance, phasor, polar, q, q_opt

SQRT3 = math.sqrt(3)
A = cmath.rect(1, 2 * math.pi / 3)          # the 120° operator


def _agree(a: float, b: float, rel: float = 1e-6, absolute: float = 1e-9) -> bool:
    return abs(a - b) <= max(absolute, rel * max(abs(a), abs(b)))


def _frequency(frequency: Any) -> float:
    return q(frequency, "frequency", "frequency")


# --------------------------------------------------------------------------- #
# Impedances
# --------------------------------------------------------------------------- #

def impedance(elements: Sequence[Any], connection: str = "series", frequency: Any = "50 Hz") -> dict:
    """Equivalent impedance of elements ({R, L, C} in series each, {R, X}, '3+4j ohm') in series or parallel."""
    f = _frequency(frequency)
    if not elements:
        raise ElectricalError("give the elements: [{R, L, C} | {R, X} | '3+4j ohm', ...]")
    values = [read_impedance(e, f, f"Z{i + 1}") for i, e in enumerate(elements)]
    if connection == "series":
        total = sum(values, 0j)
        check = {"method": "sum of resistances and of reactances", "agrees":
                 _agree(total.real, sum(v.real for v in values)) and _agree(total.imag, sum(v.imag for v in values))}
    elif connection == "parallel":
        if any(v == 0 for v in values):
            total = 0j
            check = {"method": "a zero impedance shorts the group", "agrees": True}
        else:
            total = 1 / sum(1 / v for v in values)
            pairwise = values[0]
            for v in values[1:]:
                pairwise = pairwise * v / (pairwise + v) if pairwise + v != 0 else complex("inf")
            check = {"method": "product over sum, pair by pair", "agrees": cmath.isclose(total, pairwise,
                                                                                         rel_tol=1e-9)}
    else:
        raise ElectricalError("connection: series or parallel")
    out = {"Z_ohm": polar(total), "R_ohm": total.real, "X_ohm": total.imag,
           "nature": "inductive" if total.imag > 0 else ("capacitive" if total.imag < 0 else "resistive"),
           "elements_ohm": [polar(v) for v in values], "frequency_Hz": f, "check": check}
    if total != 0:
        admittance = 1 / total
        out["Y_S"] = polar(admittance)
        out["power_factor"] = abs(total.real) / abs(total)
    return out


# --------------------------------------------------------------------------- #
# Power
# --------------------------------------------------------------------------- #

def _pf_angle(pf: float | None, phi: Any, leading: bool) -> float | None:
    if phi is not None:
        return angle(phi, "phi")
    if pf is None:
        return None
    pf = float(pf)
    if not 0 < pf <= 1:
        raise ElectricalError("power factor between 0 and 1 (say leading: true for a capacitive load)")
    return -math.acos(pf) if leading else math.acos(pf)


def ac_power(V: Any = None, I: Any = None, P: Any = None, Q: Any = None, S: Any = None, pf: float | None = None,
             phi: Any = None, Z: Any = None, phases: int = 1, leading: bool = False, frequency: Any = "50 Hz") -> dict:
    """
    Complex power of a single-phase (V, I phase values) or balanced three-phase load (V LINE-to-line, I line):
    give any consistent pair (V and I with pf / phi, P with pf, P and Q, S with pf, V and Z...).
    """
    if phases not in (1, 3):
        raise ElectricalError("phases: 1 or 3")
    k = SQRT3 if phases == 3 else 1.0
    v = q_opt(V, "voltage", "V")
    i = q_opt(I, "current", "I")
    p = q_opt(P, "power", "P")
    qq = q_opt(Q, "reactive_power", "Q")
    s = q_opt(S, "apparent_power", "S")
    ph = _pf_angle(pf, phi, leading)
    if Z is not None:
        z = read_impedance(Z, _frequency(frequency), "Z")
        if v is None:
            raise ElectricalError("with Z give V")
        i = (v / k) / abs(z)
        ph = cmath.phase(z)
    if s is None and v is not None and i is not None:
        s = k * v * i
    if s is None and p is not None and qq is not None:
        s = math.hypot(p, qq)
        ph = math.atan2(qq, p)
    if s is None and p is not None and ph is not None:
        s = abs(p / math.cos(ph))
    if s is None:
        raise ElectricalError("give V and I, or P and Q, or P with pf, or S with pf, or V with Z")
    if ph is None:
        if p is not None:
            if abs(p) > s * (1 + 1e-9):
                raise ElectricalError("P is larger than S = V·I: check the values")
            ph = math.acos(min(1.0, abs(p) / s)) * (-1 if leading else 1)
        elif qq is not None:
            ph = math.asin(max(-1.0, min(1.0, qq / s)))
        else:
            raise ElectricalError("give the power factor (pf), phi, P or Q")
    p_out, q_out = s * math.cos(ph), s * math.sin(ph)
    out = {"P_W": p_out, "Q_var": q_out, "S_VA": s, "power_factor": abs(math.cos(ph)), "phi_deg": math.degrees(ph),
           "nature": "inductive (lagging)" if q_out > 1e-12 else ("capacitive (leading)" if q_out < -1e-12 else
                                                                   "resistive"),
           "phases": phases}
    if v is not None:
        out["I_A"] = s / (k * v)
        out["V_V"] = v
        if phases == 3:
            out["V_phase_V"] = v / SQRT3
    out["check"] = {"method": "S² = P² + Q²", "S_from_P_Q": math.hypot(p_out, q_out),
                    "agrees": _agree(math.hypot(p_out, q_out), s)}
    return out


def pf_correction(P: Any, pf_from: float, pf_to: float = 0.95, V: Any = None, phases: int = 3,
                  connection: str = "delta", frequency: Any = "50 Hz") -> dict:
    """Capacitor bank that raises the power factor: Qc = P (tan φ1 - tan φ2), capacitance per phase."""
    p = q(P, "power", "P")
    f = _frequency(frequency)
    if not (0 < float(pf_from) <= 1 and 0 < float(pf_to) <= 1):
        raise ElectricalError("power factors between 0 and 1")
    if pf_to < pf_from:
        raise ElectricalError("pf_to must be higher than pf_from")
    t1, t2 = math.tan(math.acos(pf_from)), math.tan(math.acos(pf_to))
    qc = p * (t1 - t2)
    out: dict[str, Any] = {"Qc_var": qc, "Q_before_var": p * t1, "Q_after_var": p * t2,
                           "S_before_VA": p / pf_from, "S_after_VA": p / pf_to}
    new_pf = p / math.hypot(p, p * t1 - qc)
    out["check"] = {"method": "power factor recomputed from P and Q - Qc", "power_factor": new_pf,
                    "agrees": _agree(new_pf, pf_to)}
    if V is not None:
        v = q(V, "voltage", "V")
        omega = 2 * math.pi * f
        if phases == 1:
            out["C_uF"] = qc / (omega * v ** 2) * 1e6
            out["I_before_A"], out["I_after_A"] = p / (pf_from * v), p / (pf_to * v)
        elif phases == 3:
            if connection == "delta":
                out["C_per_phase_uF"] = qc / (3 * omega * v ** 2) * 1e6
            elif connection == "star":
                out["C_per_phase_uF"] = qc / (omega * v ** 2) * 1e6
            else:
                raise ElectricalError("connection: delta or star")
            out["connection"] = connection
            out["I_before_A"], out["I_after_A"] = p / (SQRT3 * v * pf_from), p / (SQRT3 * v * pf_to)
        else:
            raise ElectricalError("phases: 1 or 3")
        out["line_current_reduction_pct"] = (1 - out["I_after_A"] / out["I_before_A"]) * 100
        out["loss_reduction_pct"] = (1 - (pf_from / pf_to) ** 2) * 100
    out["notes"] = ["harmonics can resonate with capacitor banks: check the network's harmonic content before "
                    "installing (detuned banks with reactors where needed)"]
    return out


# --------------------------------------------------------------------------- #
# Three-phase
# --------------------------------------------------------------------------- #

def three_phase(V_line: Any, connection: str = "star", Z_phase: Any = None, P: Any = None, pf: float | None = None,
                leading: bool = False, frequency: Any = "50 Hz") -> dict:
    """Balanced three-phase load: phase / line voltages and currents and the powers, from Z per phase or P and pf."""
    v_line = q(V_line, "voltage", "V_line")
    if connection not in ("star", "delta"):
        raise ElectricalError("connection: star or delta")
    v_phase = v_line / SQRT3 if connection == "star" else v_line
    if Z_phase is not None:
        z = read_impedance(Z_phase, _frequency(frequency), "Z_phase")
        i_phase = v_phase / abs(z)
        ph = cmath.phase(z)
    elif P is not None and pf is not None:
        p = q(P, "power", "P")
        ph = _pf_angle(pf, None, leading) or 0.0
        i_line_from_p = p / (SQRT3 * v_line * math.cos(ph))
        i_phase = i_line_from_p if connection == "star" else i_line_from_p / SQRT3
    else:
        raise ElectricalError("give Z_phase, or P and pf")
    i_line = i_phase if connection == "star" else i_phase * SQRT3
    s = 3 * v_phase * i_phase
    p_total, q_total = s * math.cos(ph), s * math.sin(ph)
    check = SQRT3 * v_line * i_line
    return {"connection": connection, "V_line_V": v_line, "V_phase_V": v_phase, "I_phase_A": i_phase,
            "I_line_A": i_line, "P_W": p_total, "Q_var": q_total, "S_VA": s, "power_factor": abs(math.cos(ph)),
            "check": {"method": "S = √3 · V_line · I_line", "S_VA": check, "agrees": _agree(check, s)}}


def star_delta(Z_star: Sequence[Any] | None = None, Z_delta: Sequence[Any] | None = None,
               frequency: Any = "50 Hz") -> dict:
    """Star (Za, Zb, Zc to the star point) <-> delta (Zab, Zbc, Zca) of any three impedances."""
    f = _frequency(frequency)

    def to_delta(za, zb, zc):
        num = za * zb + zb * zc + zc * za
        return num / zc, num / za, num / zb                     # Zab, Zbc, Zca

    def to_star(zab, zbc, zca):
        den = zab + zbc + zca
        return zab * zca / den, zab * zbc / den, zbc * zca / den  # Za, Zb, Zc

    if Z_star is not None and len(Z_star) == 3:
        star = [read_impedance(z, f, f"Z{n}") for z, n in zip(Z_star, "abc")]
        delta = to_delta(*star)
        back = to_star(*delta)
        return {"Z_delta_ohm": {"ab": polar(delta[0]), "bc": polar(delta[1]), "ca": polar(delta[2])},
                "check": {"method": "delta converted back to star", "agrees":
                          all(cmath.isclose(a, b, rel_tol=1e-9) for a, b in zip(star, back))}}
    if Z_delta is not None and len(Z_delta) == 3:
        delta = [read_impedance(z, f, f"Z{n}") for z, n in zip(Z_delta, ("ab", "bc", "ca"))]
        if sum(delta, 0j) == 0:
            raise ElectricalError("the three delta impedances add up to zero")
        star = to_star(*delta)
        back = to_delta(*star)
        return {"Z_star_ohm": {"a": polar(star[0]), "b": polar(star[1]), "c": polar(star[2])},
                "check": {"method": "star converted back to delta", "agrees":
                          all(cmath.isclose(a, b, rel_tol=1e-9) for a, b in zip(delta, back))}}
    raise ElectricalError("give Z_star [Za, Zb, Zc] or Z_delta [Zab, Zbc, Zca]")


def unbalanced_star(V_line: Any, Z: Sequence[Any], neutral: bool = True, Z_neutral: Any = 0,
                    frequency: Any = "50 Hz") -> dict:
    """
    Unbalanced star load on a symmetric supply (phase sequence a-b-c): phase currents, neutral current and,
    without neutral (or with its impedance), the star point displacement voltage by Millman's theorem.
    """
    f = _frequency(frequency)
    if len(Z) != 3:
        raise ElectricalError("give Z as [Za, Zb, Zc]")
    za, zb, zc = (read_impedance(z, f, f"Z{n}") for z, n in zip(Z, "abc"))
    if 0 in (za, zb, zc):
        raise ElectricalError("a zero phase impedance is a short circuit")
    v_phase = q(V_line, "voltage", "V_line") / SQRT3
    sources = [v_phase, v_phase * A ** -1, v_phase * A]    # a at 0°, b at -120°, c at +120°
    admittances = [1 / za, 1 / zb, 1 / zc]
    yn = 0.0
    if neutral:
        zn = read_impedance(Z_neutral, f, "Z_neutral")
        yn = complex("inf") if zn == 0 else 1 / zn
    if yn == complex("inf"):
        v_shift = 0j
    else:
        v_shift = sum(e * y for e, y in zip(sources, admittances)) / (sum(admittances) + yn)
    currents = [(e - v_shift) * y for e, y in zip(sources, admittances)]
    i_neutral = sum(currents, 0j)
    powers = [(e - v_shift) * i.conjugate() for e, i in zip(sources, currents)]
    total = sum(powers, 0j)
    kcl = i_neutral if neutral else 0j
    names = "abc"
    out = {"V_phase_supply_V": v_phase, "star_point_shift_V": polar(v_shift),
           "phases": {n: {"V_load_V": polar(e - v_shift), "I_A": polar(i), "P_W": s.real, "Q_var": s.imag}
                      for n, e, i, s in zip(names, sources, currents, powers)},
           "I_neutral_A": polar(i_neutral) if neutral else None, "P_total_W": total.real, "Q_total_var": total.imag,
           "check": {"method": "Kirchhoff at the star point (sum of phase currents = neutral current)",
                     "agrees": abs(sum(currents, 0j) - kcl) <= 1e-9 * max(1.0, max(abs(i) for i in currents))}}
    if not neutral:
        out["notes"] = ["without neutral the phase voltages of the load are unbalanced: see V_load_V"]
    return out


# --------------------------------------------------------------------------- #
# Networks (modified nodal analysis)
# --------------------------------------------------------------------------- #

def network(branches: Sequence[dict], frequency: Any = "50 Hz", ground: Any = 0) -> dict:
    """
    Linear network solved by modified nodal analysis. branches: [{from, to, R | L | C | Z | {R, L, C}} passive,
    {from, to, V} voltage source (+ at 'from'), {from, to, I} current source (flowing from 'from' through the source
    to 'to')]. Node names are free; `ground` is the reference. frequency 0 = DC (L = short, C = open).
    Phasors are RMS. Check: Tellegen's theorem — the complex powers of all the branches add up to zero.
    """
    f = _frequency(frequency)
    if not branches:
        raise ElectricalError("give the branches")
    nodes: list[str] = []
    for branch in branches:
        for key in ("from", "to"):
            name = str(branch.get(key, ""))
            if name == "":
                raise ElectricalError(f"branch {branch}: give from and to")
            if name != str(ground) and name not in nodes:
                nodes.append(name)
    index = {name: i for i, name in enumerate(nodes)}
    kinds = []
    for number, branch in enumerate(branches):
        label = str(branch.get("name") or f"b{number + 1}")
        if "V" in branch:
            kinds.append(("V", label, phasor(branch["V"], "voltage", f"{label}.V")))
        elif "I" in branch:
            kinds.append(("I", label, phasor(branch["I"], "current", f"{label}.I")))
        else:
            values = {k: branch[k] for k in ("R", "X", "L", "C", "Z") if k in branch}
            if not values:
                raise ElectricalError(f"branch {label}: give R, L, C, Z, V or I")
            if f == 0 and "C" in values:
                kinds.append(("open", label, None))               # a capacitor blocks DC
                continue
            if f == 0:
                if "Z" in values or "X" in values:
                    raise ElectricalError(f"branch {label}: in DC give R (and L, which is a short), not Z / X")
                z = complex(q(values.get("R", 0), "resistance", f"{label}.R"), 0)
            else:
                z = read_impedance(values, f, label)
            kinds.append(("V", label, 0j) if z == 0 else ("Z", label, z))   # a zero impedance is a short
    n = len(nodes)
    sources = [i for i, k in enumerate(kinds) if k[0] == "V"]
    size = n + len(sources)
    matrix = np.zeros((size, size), dtype=complex)
    rhs = np.zeros(size, dtype=complex)

    def node(branch, key):
        name = str(branch[key])
        return None if name == str(ground) else index[name]

    for i, (kind, label, value) in enumerate(kinds):
        a, b = node(branches[i], "from"), node(branches[i], "to")
        if kind == "Z":
            y = 1 / value
            for p_, q_, sign in ((a, a, 1), (b, b, 1), (a, b, -1), (b, a, -1)):
                if p_ is not None and q_ is not None:
                    matrix[p_, q_] += sign * y
        elif kind == "I":
            if a is not None:
                rhs[a] -= value
            if b is not None:
                rhs[b] += value
        elif kind == "V":
            row = n + sources.index(i)
            if a is not None:
                matrix[row, a] += 1
                matrix[a, row] += 1
            if b is not None:
                matrix[row, b] -= 1
                matrix[b, row] -= 1
            rhs[row] = value
    try:
        solution = np.linalg.solve(matrix, rhs)
    except np.linalg.LinAlgError:
        raise ElectricalError("the network has no unique solution (a floating node, a loop of voltage sources or "
                              "a cut-set of current sources)") from None
    voltages = {name: complex(solution[index[name]]) for name in nodes}
    voltages[str(ground)] = 0j
    results = []
    total = 0j
    for i, (kind, label, value) in enumerate(kinds):
        va, vb = voltages[str(branches[i]["from"])], voltages[str(branches[i]["to"])]
        u = va - vb
        if kind == "Z":
            current = u / value                       # from -> to through the element
        elif kind == "I":
            # the source's current flows from 'from' through it to 'to': the same from -> to direction as the
            # elements, so u · conj(I) is the power it absorbs (negative when it delivers power)
            current = value
        elif kind == "V":
            current = complex(solution[n + sources.index(i)])
        else:
            current = 0j
        power = u * current.conjugate()               # absorbed (passive sign convention)
        total += power
        results.append({"branch": label, "kind": {"Z": "element", "I": "current source", "V": "voltage source",
                                                  "open": "open (capacitor in DC)"}[kind],
                        "V_V": polar(u), "I_A": polar(current), "P_absorbed_W": power.real,
                        "Q_absorbed_var": power.imag})
    scale = max(1.0, max(abs(r["P_absorbed_W"]) + abs(r["Q_absorbed_var"]) for r in results))
    return {"frequency_Hz": f, "node_voltages_V": {k: polar(v) for k, v in voltages.items()}, "branches": results,
            "check": {"method": "Tellegen: sum of the complex powers of all branches = 0",
                      "sum_VA": abs(total), "agrees": abs(total) <= 1e-9 * scale}}


# --------------------------------------------------------------------------- #
# Harmonics
# --------------------------------------------------------------------------- #

def harmonics(fundamental: Any = None, harmonics: Sequence[Sequence[float]] | None = None,
              samples: Sequence[float] | None = None, sample_rate: Any = None, frequency: Any = "50 Hz",
              kind: str = "current") -> dict:
    """
    THD from a harmonic list [[order, rms value or % of the fundamental], ...] with the fundamental, or from samples
    of one or more whole periods (FFT). THD_F (on the fundamental, IEC 61000) and THD_R (on the RMS).
    """
    unit = {"current": "A", "voltage": "V"}.get(kind, "")
    if samples is not None:
        if sample_rate is None:
            raise ElectricalError("give sample_rate with the samples")
        fs = _frequency(sample_rate)
        f0 = _frequency(frequency)
        data = np.asarray(samples, dtype=float)
        periods = int(len(data) * f0 / fs)
        if periods < 1:
            raise ElectricalError("give at least one whole period of samples")
        count = int(round(periods * fs / f0))
        data = data[:count]
        spectrum = np.fft.rfft(data) / count
        amplitudes = np.abs(spectrum) * 2 / math.sqrt(2)
        amplitudes[0] = abs(spectrum[0])
        orders = {h: float(amplitudes[h * periods]) for h in range(1, (count // 2) // periods + 1)
                  if h * periods < amplitudes.size}
        fundamental_value = orders.get(1, 0.0)
        if fundamental_value <= 0:
            raise ElectricalError("no fundamental found in the samples")
        rms_samples = float(np.sqrt(np.mean(data ** 2)))
        listed = {h: v for h, v in orders.items() if h > 1 and v > fundamental_value * 1e-4}
        dc = float(amplitudes[0])
    else:
        fundamental_value = q(fundamental, kind if kind in ("current", "voltage") else "dimensionless", "fundamental")
        listed = {}
        for row in harmonics or []:
            order, value = int(row[0]), row[1]
            if order < 2:
                raise ElectricalError("harmonic orders start at 2")
            if isinstance(value, str) and value.strip().endswith("%"):
                listed[order] = fundamental_value * float(value.strip()[:-1].replace(",", ".")) / 100
            else:
                listed[order] = float(q(value, kind, f"h{order}")) if isinstance(value, str) else float(value)
        rms_samples, dc = None, 0.0
    distortion = math.sqrt(sum(v ** 2 for v in listed.values()))
    rms = math.sqrt(fundamental_value ** 2 + distortion ** 2 + dc ** 2)
    out = {"fundamental_rms": fundamental_value, "unit": unit, "rms_total": rms,
           "THD_F_pct": distortion / fundamental_value * 100, "THD_R_pct": distortion / rms * 100 if rms else 0.0,
           "harmonics_pct": {str(h): v / fundamental_value * 100 for h, v in sorted(listed.items())}}
    if rms_samples is not None:
        out["check"] = {"method": "RMS of the samples vs RMS from the spectrum", "rms_samples": rms_samples,
                        "agrees": _agree(rms_samples, rms, rel=1e-3)}
    triplen = {h: v for h, v in listed.items() if h % 3 == 0}
    if triplen and kind == "current":
        out["neutral_triplen_A_if_balanced"] = 3 * math.sqrt(sum(v ** 2 for v in triplen.values()))
        out["notes"] = ["in a balanced 3-phase 4-wire system the triplen harmonics (3rd, 9th...) add up in the "
                        "neutral: 3 × the phase value"]
    return out
