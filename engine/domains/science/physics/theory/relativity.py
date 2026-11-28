"""Special relativity and particle kinematics."""

from __future__ import annotations

import math
from typing import Sequence

import numpy as np


from engine.domains.science.physics.theory.common import C, G, M_SUN, PhysicsError, _agree, _need, _out


# --------------------------------------------------------------------------- #
# Special relativity and particles (energies in MeV, c = 1 inside)
# --------------------------------------------------------------------------- #

def lorentz(beta: float | None = None, velocity_m_s: float | None = None, gamma: float | None = None) -> dict:
    """Lorentz factor from beta, a velocity or gamma; time dilation and length contraction factors."""
    if velocity_m_s is not None:
        beta = float(velocity_m_s) / C
    if beta is None and gamma is not None:
        if gamma < 1:
            raise PhysicsError("gamma must be >= 1")
        beta = math.sqrt(1 - 1 / gamma ** 2)
    _need(beta=beta)
    if not 0 <= abs(beta) < 1:
        raise PhysicsError("|beta| must be < 1")
    g = 1 / math.sqrt(1 - beta ** 2)
    rapidity = math.atanh(beta)
    return _out(beta=beta, velocity_m_s=beta * C, gamma=g, time_dilation=g, length_contraction=1 / g,
                rapidity=rapidity, check={"gamma_from_rapidity": math.cosh(rapidity),
                                          "agrees": _agree(g, math.cosh(rapidity))})


def relativistic_particle(mass_MeV: float, momentum_MeV: float | None = None, kinetic_MeV: float | None = None,
                          total_MeV: float | None = None, beta: float | None = None) -> dict:
    """E, p, T, beta, gamma of a particle of mass m (MeV/c^2) from one of p, T, E or beta."""
    m = float(mass_MeV)
    if m < 0:
        raise PhysicsError("mass must be >= 0")
    if total_MeV is not None:
        energy = float(total_MeV)
    elif kinetic_MeV is not None:
        energy = m + float(kinetic_MeV)
    elif momentum_MeV is not None:
        energy = math.hypot(float(momentum_MeV), m)
    elif beta is not None:
        if m == 0:
            raise PhysicsError("a massless particle has beta = 1: give its energy or momentum")
        energy = m / math.sqrt(1 - float(beta) ** 2)
    else:
        raise PhysicsError("give one of momentum_MeV, kinetic_MeV, total_MeV, beta")
    if energy < m:
        raise PhysicsError("the total energy is below the rest energy")
    p = math.sqrt(max(energy ** 2 - m ** 2, 0.0))
    b = p / energy if energy else 0.0
    gamma = energy / m if m else math.inf
    return _out(mass_MeV=m, total_energy_MeV=energy, kinetic_energy_MeV=energy - m, momentum_MeV_c=p, beta=b,
                gamma=gamma, velocity_m_s=b * C,
                check={"E2_minus_p2": energy ** 2 - p ** 2, "m2": m ** 2,
                       "agrees": _agree(energy ** 2 - p ** 2, m ** 2, 1e-9, 1e-9)})


def two_body_decay(parent_MeV: float, daughter1_MeV: float, daughter2_MeV: float) -> dict:
    """Decay at rest M -> m1 + m2: momentum and energies of the daughters (Källén function)."""
    M, m1, m2 = float(parent_MeV), float(daughter1_MeV), float(daughter2_MeV)
    if M < m1 + m2:
        raise PhysicsError("forbidden: the parent is lighter than the daughters")
    lam = (M ** 2 - (m1 + m2) ** 2) * (M ** 2 - (m1 - m2) ** 2)
    p = math.sqrt(lam) / (2 * M)
    e1 = (M ** 2 + m1 ** 2 - m2 ** 2) / (2 * M)
    e2 = (M ** 2 + m2 ** 2 - m1 ** 2) / (2 * M)
    return _out(momentum_MeV_c=p, energy1_MeV=e1, energy2_MeV=e2, kinetic1_MeV=e1 - m1, kinetic2_MeV=e2 - m2,
                q_value_MeV=M - m1 - m2,
                check={"energy_sum": e1 + e2, "parent": M, "p_from_E1": math.sqrt(max(e1 ** 2 - m1 ** 2, 0)),
                       "agrees": _agree(e1 + e2, M) and _agree(math.sqrt(max(e1 ** 2 - m1 ** 2, 0)), p, 1e-7)})


def invariant_mass(particles: Sequence[dict]) -> dict:
    """Invariant mass of particles given as {E, px, py, pz} (MeV) or {mass, px, py, pz}."""
    total = np.zeros(4)
    for item in particles:
        p = np.array([float(item.get(k, 0.0)) for k in ("px", "py", "pz")])
        energy = float(item["E"]) if "E" in item else math.sqrt(float(item.get("mass", 0.0)) ** 2 + p @ p)
        total += np.array([energy, *p])
    m2 = total[0] ** 2 - total[1:] @ total[1:]
    return _out(invariant_mass_MeV=math.sqrt(max(m2, 0.0)), total_energy_MeV=float(total[0]),
                total_momentum_MeV_c=float(np.linalg.norm(total[1:])), m2=float(m2))


def doppler_relativistic(beta: float | None = None, redshift: float | None = None,
                         angle_deg: float = 0.0) -> dict:
    """Relativistic Doppler: frequency ratio for a source receding (beta > 0) at an angle; or beta from a redshift."""
    if redshift is not None:
        ratio = (1 + float(redshift)) ** 2
        beta = (ratio - 1) / (ratio + 1)                     # radial motion
    _need(beta=beta)
    gamma = 1 / math.sqrt(1 - beta ** 2)
    factor = 1 / (gamma * (1 + beta * math.cos(math.radians(angle_deg))))
    z = 1 / factor - 1
    return _out(beta=beta, velocity_m_s=beta * C, f_observed_over_f_emitted=factor, redshift_z=z,
                note="beta > 0 = receding; angle 0 = along the line of sight; cosmological redshifts are not "
                     "velocities (use cosmology)",
                check={"z_radial_formula": math.sqrt((1 + beta) / (1 - beta)) - 1 if angle_deg == 0 else None,
                       "agrees": angle_deg != 0 or _agree(z, math.sqrt((1 + beta) / (1 - beta)) - 1)})


def schwarzschild(mass_kg: float | None = None, mass_solar: float | None = None, radius_m: float | None = None) -> dict:
    """Schwarzschild radius; at radius r: gravitational time dilation and redshift of a static clock."""
    mass = float(mass_kg) if mass_kg is not None else float(mass_solar) * M_SUN if mass_solar is not None else None
    _need(mass=mass)
    rs = 2 * G * mass / C ** 2
    data = {"mass_kg": mass, "schwarzschild_radius_m": rs, "photon_sphere_m": 1.5 * rs, "isco_m": 3 * rs}
    if radius_m is not None:
        r = float(radius_m)
        if r <= rs:
            raise PhysicsError("the radius is inside the horizon")
        factor = math.sqrt(1 - rs / r)
        data.update(clock_rate_vs_infinity=factor, gravitational_redshift_z=1 / factor - 1,
                    weak_field_z=G * mass / (r * C ** 2))
    return _out(**data)
