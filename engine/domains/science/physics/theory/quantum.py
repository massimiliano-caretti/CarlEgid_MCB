"""Photons, decays, binding energies and textbook quantum systems."""

from __future__ import annotations

import math


from engine.domains.science.physics.constants import value

from engine.domains.science.physics.theory.common import (
    C,
    H,
    HBAR,
    HC_EV_NM,
    ME,
    M_H1_U,
    M_N_U,
    NA,
    PhysicsError,
    QE,
    RY_EV,
    U_MEV,
    _agree,
    _need,
    _out,
)


# --------------------------------------------------------------------------- #
# Photons, nuclear physics, radioactivity
# --------------------------------------------------------------------------- #

def photon(energy_eV: float | None = None, wavelength_nm: float | None = None,
           frequency_Hz: float | None = None) -> dict:
    """A photon from its energy, wavelength or frequency: the other two, momentum, wavenumber."""
    if energy_eV is not None:
        energy = float(energy_eV)
    elif wavelength_nm is not None:
        energy = HC_EV_NM / float(wavelength_nm)
    elif frequency_Hz is not None:
        energy = H * float(frequency_Hz) / QE
    else:
        raise PhysicsError("give energy_eV, wavelength_nm or frequency_Hz")
    wavelength = HC_EV_NM / energy
    frequency = energy * QE / H
    return _out(energy_eV=energy, energy_J=energy * QE, wavelength_nm=wavelength, frequency_Hz=frequency,
                wavenumber_cm1=1e7 / wavelength, momentum_kg_m_s=energy * QE / C,
                check={"c_from_lambda_f": wavelength * 1e-9 * frequency, "agrees": _agree(wavelength * 1e-9 *
                                                                                          frequency, C)})


def compton(angle_deg: float, wavelength_pm: float | None = None, energy_keV: float | None = None) -> dict:
    """Compton scattering off a free electron at rest: shifted wavelength and energies."""
    lambda_c = value("lambda_C") * 1e12                    # pm
    if wavelength_pm is None:
        _need(wavelength_pm_or_energy_keV=energy_keV)
        wavelength_pm = HC_EV_NM * 1e3 / (float(energy_keV) * 1e3)
    shift = lambda_c * (1 - math.cos(math.radians(angle_deg)))
    after = float(wavelength_pm) + shift
    e0, e1 = HC_EV_NM * 1e3 / float(wavelength_pm) / 1e3, HC_EV_NM * 1e3 / after / 1e3
    me_kev = value("m_e_c2") * 1e3
    e1_check = e0 / (1 + e0 / me_kev * (1 - math.cos(math.radians(angle_deg))))
    return _out(wavelength_in_pm=float(wavelength_pm), shift_pm=shift, wavelength_out_pm=after, energy_in_keV=e0,
                energy_out_keV=e1, electron_kinetic_keV=e0 - e1,
                check={"energy_formula_keV": e1_check, "agrees": _agree(e1, e1_check, 1e-8)})


def decay(time: float = 0.0, half_life: float | None = None, mean_life: float | None = None,
          decay_constant: float | None = None, n0: float | None = None, activity0_Bq: float | None = None,
          mass_g: float | None = None, molar_mass_g_mol: float | None = None, time_unit: str = "s",
          gamma_constant_uSv_m2_MBq_h: float | None = None, distance_m: float | None = None,
          shield_mm: float = 0.0, hvl_mm: float | None = None) -> dict:
    """
    Radioactive decay: N(t), A(t), remaining fraction, specific activity; times all in `time_unit`. With the
    nuclide's dose-rate constant (gamma_constant_uSv_m2_MBq_h, from its data sheet) and a distance: the dose rate of
    a point source (inverse square) at the start and at `time`, and the dose received from 0 to `time` (the integral
    of the decaying activity), reduced by a shield of shield_mm with half-value layer hvl_mm.
    """
    seconds = {"s": 1.0, "min": 60.0, "h": 3600.0, "d": 86400.0, "yr": 365.25 * 86400.0}.get(time_unit)
    if seconds is None:
        raise PhysicsError("time_unit: s, min, h, d or yr")
    if half_life is not None:
        lam = math.log(2) / float(half_life)
    elif mean_life is not None:
        lam = 1 / float(mean_life)
    elif decay_constant is not None:
        lam = float(decay_constant)
    else:
        raise PhysicsError("give half_life, mean_life or decay_constant")
    lam_s = lam / seconds
    if n0 is None and mass_g is not None and molar_mass_g_mol is not None:
        n0 = float(mass_g) / float(molar_mass_g_mol) * NA
    if n0 is None and activity0_Bq is not None:
        n0 = float(activity0_Bq) / lam_s
    fraction = math.exp(-lam * float(time))
    data = {"decay_constant_per_" + time_unit: lam, "decay_constant_per_s": lam_s,
            "half_life_" + time_unit: math.log(2) / lam, "mean_life_" + time_unit: 1 / lam,
            "remaining_fraction": fraction, "time_" + time_unit: float(time)}
    if n0 is not None:
        n = float(n0) * fraction
        data.update(n0=float(n0), n=n, activity0_Bq=lam_s * float(n0), activity_Bq=lam_s * n,
                    activity_Ci=lam_s * n / 3.7e10,
                    check={"half_lives_elapsed": float(time) * lam / math.log(2),
                           "n_from_halvings": float(n0) * 0.5 ** (float(time) * lam / math.log(2)),
                           "agrees": _agree(n, float(n0) * 0.5 ** (float(time) * lam / math.log(2)), 1e-9)})
        if molar_mass_g_mol is not None:
            data["specific_activity_Bq_per_g"] = lam_s * NA / float(molar_mass_g_mol)
    if gamma_constant_uSv_m2_MBq_h is not None:
        data["dose"] = _point_source_dose(float(gamma_constant_uSv_m2_MBq_h), distance_m, shield_mm, hvl_mm,
                                          None if n0 is None else lam_s * float(n0), lam_s, float(time) * seconds)
    return _out(**data)


def _point_source_dose(gamma: float, distance_m, shield_mm: float, hvl_mm, activity0_Bq, lam_s: float,
                       seconds: float) -> dict:
    """Dose rate and integrated dose of a decaying point source (no build-up, no scatter: a first estimate)."""
    if activity0_Bq is None:
        raise PhysicsError("the dose needs the activity: give activity0_Bq, n0 or mass_g + molar_mass_g_mol")
    if distance_m is None or float(distance_m) <= 0:
        raise PhysicsError("the dose needs distance_m > 0 from the source")
    if gamma <= 0:
        raise PhysicsError("gamma_constant_uSv_m2_MBq_h must be positive")
    shield = 1.0
    if float(shield_mm or 0) > 0:
        if not hvl_mm or float(hvl_mm) <= 0:
            raise PhysicsError("a shield needs its half-value layer hvl_mm for this energy and material")
        shield = 0.5 ** (float(shield_mm) / float(hvl_mm))
    per_bq = gamma * 1e-6 / float(distance_m) ** 2 * shield          # µSv/h per Bq at that distance
    integral_bq_h = activity0_Bq * -math.expm1(-lam_s * seconds) / lam_s / 3600.0
    steps = 2000                                                      # independent route: midpoint sum
    width = seconds / steps
    midpoint = sum(activity0_Bq * math.exp(-lam_s * (i + 0.5) * width) for i in range(steps)) * width / 3600.0
    dose = per_bq * integral_bq_h
    return {"rate_start_uSv_h": per_bq * activity0_Bq, "rate_end_uSv_h": per_bq * activity0_Bq
            * math.exp(-lam_s * seconds), "dose_uSv": dose, "transmission": shield, "distance_m": float(distance_m),
            "model": "point source, inverse square, half-value-layer shield (no build-up, no scatter, no "
                     "self-absorption): a first estimate, never a radiation-protection assessment",
            "check": {"dose_midpoint_sum_uSv": per_bq * midpoint,
                      "agrees": _agree(dose, per_bq * midpoint, 1e-5, 1e-30)}}


def binding_energy(Z: int, A: int, atomic_mass_u: float | None = None) -> dict:
    """Nuclear binding energy from the measured atomic mass (AME), compared with the semi-empirical formula."""
    Z, A = int(Z), int(A)
    N = A - Z
    if Z < 1 or N < 0:
        raise PhysicsError("need Z >= 1 and A >= Z")
    # semi-empirical mass formula (coefficients of Rohlf, Modern Physics, MeV)
    av, as_, ac, aa, ap = 15.75, 17.8, 0.711, 23.7, 11.18
    pairing = 0.0 if A % 2 else (ap / math.sqrt(A) if Z % 2 == 0 else -ap / math.sqrt(A))
    semf = av * A - as_ * A ** (2 / 3) - ac * Z * (Z - 1) / A ** (1 / 3) - aa * (A - 2 * Z) ** 2 / A + pairing
    data = {"Z": Z, "N": N, "A": A, "semi_empirical_MeV": semf, "semi_empirical_per_nucleon_MeV": semf / A,
            "masses": "1H atomic mass and neutron mass (AME2020 / CODATA 2022)"}
    if atomic_mass_u is not None:
        defect_u = Z * M_H1_U + N * M_N_U - float(atomic_mass_u)
        b = defect_u * U_MEV
        data.update(mass_defect_u=defect_u, binding_energy_MeV=b, per_nucleon_MeV=b / A,
                    check={"semi_empirical_MeV": semf, "difference_percent": 100 * (b - semf) / b if b else None,
                           "note": "the semi-empirical formula is a model: a few % off for light nuclei is normal"})
    return _out(**data)


# --------------------------------------------------------------------------- #
# Quantum mechanics
# --------------------------------------------------------------------------- #

def infinite_well(width_nm: float, mass_me: float = 1.0, levels: int = 5) -> dict:
    """Energies of a particle in a 1D infinite square well: E_n = n^2 h^2 / (8 m L^2)."""
    m, L = float(mass_me) * ME, float(width_nm) * 1e-9
    energies = [(n ** 2) * H ** 2 / (8 * m * L ** 2) / QE for n in range(1, int(levels) + 1)]
    return _out(levels_eV=energies, ground_state_eV=energies[0],
                transitions_eV={f"{n + 1}->{n}": energies[n] - energies[n - 1] for n in range(1, len(energies))})


def harmonic_oscillator(omega_rad_s: float | None = None, spring_N_m: float | None = None, mass_kg: float | None = None,
                        levels: int = 5) -> dict:
    """Quantum harmonic oscillator: E_n = hbar omega (n + 1/2), zero-point energy, classical turning amplitude."""
    if omega_rad_s is None:
        _need(spring_N_m=spring_N_m, mass_kg=mass_kg)
        omega_rad_s = math.sqrt(float(spring_N_m) / float(mass_kg))
    w = float(omega_rad_s)
    energies = [HBAR * w * (n + 0.5) / QE for n in range(int(levels))]
    data = {"omega_rad_s": w, "levels_eV": energies, "spacing_eV": HBAR * w / QE}
    if mass_kg is not None:
        data["ground_state_length_m"] = math.sqrt(HBAR / (float(mass_kg) * w))
    return _out(**data)


def hydrogen_like(Z: int = 1, n_upper: int = 2, n_lower: int = 1, reduced_mass: bool = True,
                  nucleus_mass_u: float | None = None) -> dict:
    """Bohr levels of a hydrogen-like ion and the transition n_upper -> n_lower (wavelength in vacuum)."""
    Z, nu, nl = int(Z), int(n_upper), int(n_lower)
    if nu <= nl or nl < 1:
        raise PhysicsError("need n_upper > n_lower >= 1")
    nucleus = (float(nucleus_mass_u) * value("m_u") if nucleus_mass_u is not None else value("m_p"))
    factor = 1 / (1 + ME / nucleus) if reduced_mass else 1.0
    level = (lambda n: -RY_EV * factor * Z ** 2 / n ** 2)
    energy = level(nu) - level(nl)
    rydberg = value("R_inf") * factor
    wavenumber = rydberg * Z ** 2 * (1 / nl ** 2 - 1 / nu ** 2)
    extra = {}
    if reduced_mass and Z > 1 and nucleus_mass_u is None:
        # the nucleus of an ion is not a proton: with the proton mass the wavelengths are off by up to about 4e-4
        # (He+); the nucleus mass makes them exact within the Bohr model
        extra["warning"] = "reduced mass computed with the PROTON mass: give nucleus_mass_u for Z > 1"
    return _out(level_upper_eV=level(nu), level_lower_eV=level(nl), photon_energy_eV=energy,
                wavelength_vacuum_nm=HC_EV_NM / energy, ionisation_from_lower_eV=-level(nl),
                reduced_mass_factor=factor, **extra,
                check={"wavelength_from_rydberg_nm": 1e9 / wavenumber,
                       "agrees": _agree(HC_EV_NM / energy, 1e9 / wavenumber, 1e-8)})


def de_broglie(mass_kg: float | None = None, mass_me: float | None = None, velocity_m_s: float | None = None,
               kinetic_eV: float | None = None) -> dict:
    """de Broglie wavelength (relativistic momentum) of a massive particle."""
    m = float(mass_kg) if mass_kg is not None else float(mass_me if mass_me is not None else 1.0) * ME
    if kinetic_eV is not None:
        rest = m * C ** 2
        total = rest + float(kinetic_eV) * QE
        p = math.sqrt(total ** 2 - rest ** 2) / C
    elif velocity_m_s is not None:
        v = float(velocity_m_s)
        p = m * v / math.sqrt(1 - (v / C) ** 2)
    else:
        raise PhysicsError("give velocity_m_s or kinetic_eV")
    lam = H / p
    data = {"momentum_kg_m_s": p, "wavelength_m": lam, "wavelength_nm": lam * 1e9}
    if kinetic_eV is not None:
        data["non_relativistic_nm"] = H / math.sqrt(2 * m * float(kinetic_eV) * QE) * 1e9
    return _out(**data)


def tunnelling(energy_eV: float, barrier_eV: float, width_nm: float, mass_me: float = 1.0) -> dict:
    """Exact transmission through a rectangular barrier (E < V0 and E > V0), with the WKB-like estimate."""
    E, V, a, m = float(energy_eV) * QE, float(barrier_eV) * QE, float(width_nm) * 1e-9, float(mass_me) * ME
    if E <= 0 or V <= 0:
        raise PhysicsError("energy and barrier must be > 0")
    if E < V:
        kappa = math.sqrt(2 * m * (V - E)) / HBAR
        t = 1 / (1 + V ** 2 * math.sinh(kappa * a) ** 2 / (4 * E * (V - E)))
        estimate = 16 * E / V * (1 - E / V) * math.exp(-2 * kappa * a)
    elif E > V:
        k2 = math.sqrt(2 * m * (E - V)) / HBAR
        t = 1 / (1 + V ** 2 * math.sin(k2 * a) ** 2 / (4 * E * (E - V)))
        estimate = None
    else:
        t = 1 / (1 + m * a ** 2 * V / (2 * HBAR ** 2))
        estimate = None
    return _out(transmission=t, reflection=1 - t, thick_barrier_estimate=estimate)


def spin_precession(field_T: float, g_factor: float | None = None, particle: str = "electron") -> dict:
    """Larmor precession of a spin 1/2 in a magnetic field: angular frequency, frequency, Zeeman splitting."""
    particle = str(particle).lower()
    if particle == "electron":
        g, magneton = abs(g_factor if g_factor is not None else value("g_e")), value("mu_B")
    elif particle == "proton":
        g, magneton = (g_factor if g_factor is not None else 5.5856946893), value("mu_N")
    else:
        _need(g_factor=g_factor)
        g, magneton = float(g_factor), value("mu_N")
    splitting = g * magneton * float(field_T)
    return _out(zeeman_splitting_eV=splitting / QE, larmor_frequency_Hz=splitting / H,
                angular_frequency_rad_s=splitting / HBAR, g_factor=g)
