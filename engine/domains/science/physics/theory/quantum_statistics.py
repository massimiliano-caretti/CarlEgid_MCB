"""
Quantum statistics of ideal gases at a temperature, reached through phys_compute blackbody (the photon gas is the
Bose-Einstein gas with mu = 0; no new operation, so no tool schema grows):

  occupation    of a level energy_eV with chemical potential mu_eV: Fermi-Dirac 1 / (e^x + 1), Bose-Einstein
                1 / (e^x - 1) (only below the level: x > 0), Maxwell-Boltzmann e^-x, x = (E - mu) / kT; each checked
                by a second formula (FD: (1 - tanh(x / 2)) / 2; BE: the geometric series sum e^-nx, or its Laurent
                series 1/x - 1/2 + x/12 for tiny x)
  electron gas  of electron_density_m3 (free electrons, spin 1/2): Fermi energy, temperature, wave number and speed;
                mu(T) by the Sommerfeld expansion E_F (1 - pi^2/12 t^2 - pi^4/80 t^4), t = kT / E_F, checked by
                solving the particle-number integral numerically (bisection, trapezoid on E = u^2); for t >= 0.1 the
                numerical value is the answer (the expansion does not hold)
  Bose gas      of boson_density_m3 and mass_u (spin 0): the condensation temperature (2 pi hbar^2 / m k)(n /
                zeta(3/2))^(2/3), checked by n lambda_T^3 = zeta(3/2) at T_c, and the condensate fraction at T
"""

from __future__ import annotations

import math

import numpy as np

from engine.domains.science.physics.constants import value
from engine.domains.science.physics.theory.common import HBAR, H, KB, ME, PhysicsError, QE, _agree

ZETA_3_2 = 2.612375348685488
SERIES_TERMS = 2_000_000


def occupation(energy_eV: float, mu_eV: float, T: float) -> dict:
    kT = KB * T / QE
    x = (float(energy_eV) - float(mu_eV)) / kT
    fd = math.exp(-x) / (1 + math.exp(-x)) if x > 0 else 1 / (1 + math.exp(x))
    fd_check = (1 - math.tanh(x / 2)) / 2
    data = {"kT_eV": kT, "x_(E-mu)/kT": x, "fermi_dirac": fd,
            "maxwell_boltzmann": math.exp(-x) if x > -700 else None}
    check = {"fermi_dirac_tanh": fd_check, "agrees": _agree(fd, fd_check, 1e-9, 1e-300)}
    if x > 0:
        be = 1 / math.expm1(x)
        if x < 2e-5:
            be_check = 1 / x - 0.5 + x / 12
        else:
            terms = np.arange(1, min(SERIES_TERMS, math.ceil(745 / x)) + 1)
            be_check = float(np.sum(np.exp(-terms * x)[::-1]))
        data["bose_einstein"] = be
        check.update(bose_einstein_series=be_check, agrees=check["agrees"] and _agree(be, be_check, 1e-6, 1e-300))
    else:
        data["bose_einstein"] = None
        data["note"] = "no Bose-Einstein occupation: mu must lie below the level (E - mu > 0)"
    if x > 3:
        data["classical_limit"] = "x > 3: the three agree within e^-x (the gas is classical at this level)"
    data["check"] = check
    return data


def _electrons_per_fermi_volume(m: float, t: float) -> float:
    """(3/2) integral of sqrt(e) f(e) de with e = E / E_F, t = kT / E_F, mu = m E_F; 1 at the right m."""
    top = math.sqrt(max(m, 0.0) + 60 * t)
    u = np.linspace(0.0, top, max(20_001, int(top / (t / 40)) + 1) if t > 0 else 20_001)
    occupied = 0.5 * (1 - np.tanh((u * u - m) / (2 * t)))
    integrand = 3 * u * u * occupied                      # (3/2) sqrt(e) de = 3 u^2 du
    return float(np.sum((integrand[1:] + integrand[:-1]) * np.diff(u)) / 2)


def electron_gas(density_m3: float, T: float) -> dict:
    n = float(density_m3)
    if n <= 0:
        raise PhysicsError("electron_density_m3 must be positive")
    k_fermi = (3 * math.pi ** 2 * n) ** (1 / 3)
    e_fermi = HBAR ** 2 * k_fermi ** 2 / (2 * ME)
    t = KB * T / e_fermi
    sommerfeld = 1 - math.pi ** 2 / 12 * t ** 2 - math.pi ** 4 / 80 * t ** 4
    data = {"fermi_energy_eV": e_fermi / QE, "fermi_temperature_K": e_fermi / KB, "fermi_wavenumber_m": k_fermi,
            "fermi_speed_m_s": HBAR * k_fermi / ME, "kT_over_E_F": t}
    if t < 1e-4:                                           # the correction is below 1e-8: nothing to integrate
        data["chemical_potential_eV"] = e_fermi * sommerfeld / QE
        data["check"] = {"note": "kT << E_F: mu = E_F (1 - pi^2/12 (kT/E_F)^2) to better than 1e-8"}
        return data
    low, high = -60.0 * t - 1.0, 1.0 + 60.0 * t
    for _ in range(60):
        middle = (low + high) / 2
        low, high = (middle, high) if _electrons_per_fermi_volume(middle, t) < 1 else (low, middle)
    numeric = (low + high) / 2
    if t < 0.1:
        data["chemical_potential_eV"] = e_fermi * sommerfeld / QE
        data["check"] = {"numerical_mu_eV": e_fermi * numeric / QE,
                         "agrees": _agree(sommerfeld, numeric, max(1e-6, 10 * t ** 6), 1e-9)}
    else:
        data["chemical_potential_eV"] = e_fermi * numeric / QE
        recount = _midpoint_count(numeric, t)
        data["check"] = {"note": "kT/E_F >= 0.1: the Sommerfeld expansion does not hold; mu from the particle-number "
                                 "integral, recounted by a midpoint sum over E", "particles_recounted": recount,
                         "agrees": _agree(recount, 1.0, 1e-4)}
    return data


def _midpoint_count(m: float, t: float, steps: int = 400_000) -> float:
    """The same particle-number integral by a midpoint sum over e itself (an independent quadrature)."""
    top = max(m, 0.0) + 60 * t
    width = top / steps
    e = (np.arange(steps) + 0.5) * width
    return float(np.sum(1.5 * np.sqrt(e) * 0.5 * (1 - np.tanh((e - m) / (2 * t)))) * width)


def bose_gas(density_m3: float, mass_u: float, T: float) -> dict:
    n, m = float(density_m3), float(mass_u) * value("m_u")
    if n <= 0 or m <= 0:
        raise PhysicsError("boson_density_m3 and mass_u must be positive")
    t_c = 2 * math.pi * HBAR ** 2 / (m * KB) * (n / ZETA_3_2) ** (2 / 3)
    wavelength = H / math.sqrt(2 * math.pi * m * KB * t_c)
    data = {"condensation_temperature_K": t_c, "condensate_fraction": max(0.0, 1 - (T / t_c) ** 1.5),
            "thermal_wavelength_at_Tc_m": wavelength,
            "check": {"n_lambda3_at_Tc": n * wavelength ** 3, "zeta_3_2": ZETA_3_2,
                      "agrees": _agree(n * wavelength ** 3, ZETA_3_2, 1e-9)},
            "model": "ideal Bose gas, spin 0, in a box (no interactions, no trap)"}
    return data


def statistics(T: float, energy_eV=None, mu_eV: float = 0.0, electron_density_m3=None, boson_density_m3=None,
               mass_u=None) -> dict:
    data: dict = {"temperature_K": T}
    if energy_eV is not None:
        data["occupation"] = occupation(energy_eV, mu_eV, T)
    if electron_density_m3 is not None:
        data["electron_gas"] = electron_gas(electron_density_m3, T)
    if boson_density_m3 is not None:
        if mass_u is None:
            raise PhysicsError("the Bose gas needs mass_u (the boson's mass in u)")
        data["bose_gas"] = bose_gas(boson_density_m3, mass_u, T)
    return data
