"""Point charges, circuits, magnetic fields, capacitors and cyclotrons."""

from __future__ import annotations

import math
from typing import Sequence

import numpy as np


from engine.domains.science.physics.theory.common import C, EPS0, ME, MEV, MU0, PhysicsError, QE, _agree, _need, _out


# --------------------------------------------------------------------------- #
# Electromagnetism
# --------------------------------------------------------------------------- #

def point_charges(charges: Sequence[dict], point: Sequence[float]) -> dict:
    """Electric field and potential of point charges {q (C), x, y, z (m)} at a point; checked as -grad V."""
    k = 1 / (4 * math.pi * EPS0)
    r0 = np.array([float(v) for v in (list(point) + [0, 0, 0])[:3]])
    sources = [(float(c["q"]), np.array([float(c.get(a, 0.0)) for a in ("x", "y", "z")])) for c in charges]
    if not sources:
        raise PhysicsError("give charges [{q, x, y, z}]")

    def potential(p: np.ndarray) -> float:
        return sum(k * q / float(np.linalg.norm(p - s)) for q, s in sources)

    field = np.zeros(3)
    for q, s in sources:
        d = r0 - s
        dist = float(np.linalg.norm(d))
        if dist == 0:
            raise PhysicsError("the point coincides with a charge")
        field += k * q * d / dist ** 3
    step = 1e-6 * max(1e-6, min(float(np.linalg.norm(r0 - s)) for _, s in sources))
    grad = np.array([(potential(r0 + step * e) - potential(r0 - step * e)) / (2 * step) for e in np.eye(3)])
    return _out(field_V_m=field.tolist(), field_magnitude_V_m=float(np.linalg.norm(field)),
                potential_V=potential(r0),
                check={"minus_grad_V": (-grad).tolist(),
                       "agrees": bool(np.allclose(-grad, field, rtol=1e-5, atol=1e-9 * max(1.0, float(
                           np.linalg.norm(field)))))})


def circuit(kind: str, R_ohm: float | None = None, L_H: float | None = None, C_F: float | None = None,
            frequency_Hz: float | None = None) -> dict:
    """RC / RL / series RLC: time constants, resonance, Q, damping, bandwidth, impedance at a frequency."""
    kind = str(kind).lower()
    data: dict = {"kind": kind}
    w = 2 * math.pi * float(frequency_Hz) if frequency_Hz is not None else None
    if kind == "rc":
        _need(R_ohm=R_ohm, C_F=C_F)
        tau = float(R_ohm) * float(C_F)
        data.update(tau_s=tau, cutoff_Hz=1 / (2 * math.pi * tau), half_time_s=tau * math.log(2))
        z = complex(float(R_ohm), -1 / (w * float(C_F))) if w else None
    elif kind == "rl":
        _need(R_ohm=R_ohm, L_H=L_H)
        tau = float(L_H) / float(R_ohm)
        data.update(tau_s=tau, cutoff_Hz=1 / (2 * math.pi * tau))
        z = complex(float(R_ohm), w * float(L_H)) if w else None
    elif kind == "rlc":
        _need(R_ohm=R_ohm, L_H=L_H, C_F=C_F)
        R, L, Cc = float(R_ohm), float(L_H), float(C_F)
        w0 = 1 / math.sqrt(L * Cc)
        alpha = R / (2 * L)
        q = w0 * L / R if R else math.inf
        regime = "underdamped" if alpha < w0 else "critically damped" if alpha == w0 else "overdamped"
        data.update(resonance_Hz=w0 / (2 * math.pi), omega0_rad_s=w0, damping_alpha_s=alpha, quality_factor=q,
                    bandwidth_Hz=R / (2 * math.pi * L), regime=regime,
                    damped_frequency_Hz=math.sqrt(max(w0 ** 2 - alpha ** 2, 0)) / (2 * math.pi),
                    check={"Q_from_sqrt_L_C_over_R": math.sqrt(L / Cc) / R if R else math.inf,
                           "agrees": not R or _agree(q, math.sqrt(L / Cc) / R, 1e-9)})
        z = complex(R, w * L - 1 / (w * Cc)) if w else None
    else:
        raise PhysicsError("kind: rc, rl, rlc")
    if z is not None:
        data.update(impedance_ohm=abs(z), phase_deg=math.degrees(math.atan2(z.imag, z.real)),
                    impedance_complex=[z.real, z.imag])
    return _out(**data)


def magnetic_field(kind: str, current_A: float, distance_m: float | None = None, turns_per_m: float | None = None,
                   radius_m: float | None = None, mu_r: float = 1.0) -> dict:
    """B of a long straight wire (distance), a long solenoid (turns per metre), the centre of a loop (radius)."""
    kind, current, mu = str(kind).lower(), float(current_A), MU0 * float(mu_r)
    if kind == "wire":
        _need(distance_m=distance_m)
        b = mu * current / (2 * math.pi * float(distance_m))
    elif kind == "solenoid":
        _need(turns_per_m=turns_per_m)
        b = mu * float(turns_per_m) * current
    elif kind == "loop":
        _need(radius_m=radius_m)
        b = mu * current / (2 * float(radius_m))
    else:
        raise PhysicsError("kind: wire, solenoid, loop")
    return _out(kind=kind, field_T=b, field_gauss=b * 1e4)


def capacitor(area_m2: float, gap_m: float, eps_r: float = 1.0, voltage_V: float | None = None) -> dict:
    cap = EPS0 * float(eps_r) * float(area_m2) / float(gap_m)
    data = {"capacitance_F": cap}
    if voltage_V is not None:
        v = float(voltage_V)
        data.update(charge_C=cap * v, energy_J=cap * v ** 2 / 2, field_V_m=v / float(gap_m))
    return _out(**data, note="parallel plates, fringe fields neglected")


def cyclotron(field_T: float, charge_e: float = 1.0, mass_kg: float | None = None, mass_MeV: float | None = None,
              speed_m_s: float | None = None, kinetic_eV: float | None = None) -> dict:
    """Charged particle in a uniform B: cyclotron frequency and (relativistic) radius of the circle."""
    q = float(charge_e) * QE
    m = float(mass_kg) if mass_kg is not None else float(mass_MeV) * MEV / C ** 2 if mass_MeV is not None else ME
    if kinetic_eV is not None:
        rest = m * C ** 2
        total = rest + float(kinetic_eV) * QE
        p = math.sqrt(total ** 2 - rest ** 2) / C
        gamma = total / rest
    elif speed_m_s is not None:
        gamma = 1 / math.sqrt(1 - (float(speed_m_s) / C) ** 2)
        p = gamma * m * float(speed_m_s)
    else:
        raise PhysicsError("give speed_m_s or kinetic_eV")
    b = float(field_T)
    return _out(radius_m=p / (abs(q) * b), angular_frequency_rad_s=abs(q) * b / (gamma * m),
                frequency_Hz=abs(q) * b / (gamma * m) / (2 * math.pi), gamma=gamma, momentum_kg_m_s=p,
                magnetic_rigidity_T_m=p / abs(q))
