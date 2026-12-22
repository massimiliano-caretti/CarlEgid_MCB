"""Ideal gas processes, Carnot and black-body radiation."""

from __future__ import annotations

import math

import numpy as np

from engine.domains.science.physics.constants import value

from engine.domains.science.physics.theory.common import B_WIEN, C, H, KB, PhysicsError, SIGMA_SB, _agree, _need, _out


# --------------------------------------------------------------------------- #
# Thermodynamics and statistical physics
# --------------------------------------------------------------------------- #

def ideal_gas_process(kind: str, moles: float, T1_K: float, V1: float, V2: float | None = None,
                      T2_K: float | None = None, gamma: float = 5 / 3) -> dict:
    """Work done BY the gas, heat in, Delta U, Delta S of a reversible ideal-gas process (volumes in any unit)."""
    R = value("R")
    n, T1, gamma = float(moles), float(T1_K), float(gamma)
    cv = R / (gamma - 1)
    kind = str(kind).lower()
    if kind == "isothermal":
        _need(V2=V2)
        T2 = T1
        work = n * R * T1 * math.log(float(V2) / float(V1))
        du = 0.0
    elif kind == "adiabatic":
        _need(V2=V2)
        T2 = T1 * (float(V1) / float(V2)) ** (gamma - 1)
        du = n * cv * (T2 - T1)
        work = -du
    elif kind == "isochoric":
        _need(T2_K=T2_K)
        T2, work = float(T2_K), 0.0
        du = n * cv * (T2 - T1)
    elif kind == "isobaric":
        if T2_K is None:
            _need(V2=V2)
            T2 = T1 * float(V2) / float(V1)
        else:
            T2 = float(T2_K)
        du = n * cv * (T2 - T1)
        work = n * R * (T2 - T1)
    else:
        raise PhysicsError("kind: isothermal, adiabatic, isochoric, isobaric")
    heat = du + work
    v2 = float(V2) if V2 is not None else (float(V1) * T2 / T1 if kind == "isobaric" else float(V1))
    entropy = n * cv * math.log(T2 / T1) + n * R * math.log(v2 / float(V1))
    return _out(kind=kind, T2_K=T2, V2=v2, work_by_gas_J=work, heat_in_J=heat, delta_U_J=du, delta_S_J_K=entropy,
                cv_J_mol_K=cv, check={"first_law_Q_minus_W": heat - work, "delta_U": du,
                                      "agrees": _agree(heat - work, du, 1e-9, 1e-9)})


def carnot(T_hot_K: float, T_cold_K: float, heat_in_J: float | None = None) -> dict:
    th, tc = float(T_hot_K), float(T_cold_K)
    if not 0 < tc < th:
        raise PhysicsError("need 0 < T_cold < T_hot (kelvin)")
    eta = 1 - tc / th
    data = {"efficiency": eta, "cop_refrigerator": tc / (th - tc), "cop_heat_pump": th / (th - tc)}
    if heat_in_J is not None:
        data.update(work_J=eta * float(heat_in_J), heat_out_J=(1 - eta) * float(heat_in_J))
    return _out(**data)


def blackbody(temperature_K: float, wavelength_nm: float | None = None, area_m2: float | None = None,
              emissivity: float = 1.0, energy_eV: float | None = None, mu_eV: float = 0.0,
              electron_density_m3: float | None = None, boson_density_m3: float | None = None,
              mass_u: float | None = None) -> dict:
    """
    Black body: Wien peak, total exitance (Stefan-Boltzmann, checked by integrating Planck's law), radiance. The
    photon gas is the Bose-Einstein gas with mu = 0: with energy_eV (+ mu_eV), electron_density_m3 or
    boson_density_m3 + mass_u the quantum statistics at temperature_K instead (quantum_statistics.py: Fermi-Dirac /
    Bose-Einstein / Boltzmann occupations, the free-electron Fermi energy and mu(T), the Bose condensation
    temperature).
    """
    T = float(temperature_K)
    if T <= 0:
        raise PhysicsError("temperature_K must be positive (kelvin)")
    if energy_eV is not None or electron_density_m3 is not None or boson_density_m3 is not None:
        from engine.domains.science.physics.theory.quantum_statistics import statistics

        return _out(**statistics(T, energy_eV, mu_eV, electron_density_m3, boson_density_m3, mass_u))
    exitance = float(emissivity) * SIGMA_SB * T ** 4
    peak = B_WIEN / T
    x = np.linspace(1e-4, 60.0, 400_001)                      # x = hc / (lambda k T)
    integrand = x ** 3 / np.expm1(x)
    integral = float(np.sum((integrand[1:] + integrand[:-1]) * np.diff(x)) / 2)
    numeric = float(emissivity) * 2 * math.pi * (KB * T) ** 4 / (H ** 3 * C ** 2) * integral
    data = {"temperature_K": T, "peak_wavelength_nm": peak * 1e9, "peak_frequency_Hz": 2.821439372122079 * KB * T / H,
            "exitance_W_m2": exitance,
            "check": {"planck_integral_W_m2": numeric, "agrees": _agree(exitance, numeric, 1e-6)}}
    if area_m2 is not None:
        data["power_W"] = exitance * float(area_m2)
    if wavelength_nm is not None:
        lam = float(wavelength_nm) * 1e-9
        data["spectral_radiance_W_m2_sr_m"] = (2 * H * C ** 2 / lam ** 5 / math.expm1(H * C / (lam * KB * T))
                                               * float(emissivity))
    return _out(**data)
