"""Kepler orbits, magnitudes and cosmological distances."""

from __future__ import annotations

import math

import numpy as np


from engine.domains.science.physics.theory.common import (
    AU,
    C,
    G,
    GM_SUN,
    PC,
    PLANCK18,
    PhysicsError,
    _agree,
    _need,
    _out,
)


# --------------------------------------------------------------------------- #
# Gravitation, astrophysics, cosmology
# --------------------------------------------------------------------------- #

# Standish (JPL) mean orbital elements J2000 of the planets, valid 1800-2050: a (AU), e
PLANET_ORBITS = {"mercury": (0.38709927, 0.20563593), "venus": (0.72333566, 0.00677672),
                 "earth": (1.00000261, 0.01671123), "mars": (1.52371034, 0.09339410),
                 "jupiter": (5.20288700, 0.04838624), "saturn": (9.53667594, 0.05386179),
                 "uranus": (19.18916464, 0.04725744), "neptune": (30.06992276, 0.00859048)}
PLANET_NAMES_IT = {"mercurio": "mercury", "venere": "venus", "terra": "earth", "marte": "mars", "giove": "jupiter",
                   "saturno": "saturn", "urano": "uranus", "nettuno": "neptune"}


def kepler_orbit(central_mass_kg: float | None = None, central_mass_solar: float | None = None,
                 semi_major_axis_m: float | None = None, period_s: float | None = None,
                 radius_m: float | None = None, eccentricity: float = 0.0, planet: str | None = None) -> dict:
    """
    Kepler's third law (a <-> P), vis-viva speed at a radius, peri / apoapsis, circular and escape speeds. `planet`
    takes a planet's mean elements around the Sun (CarlEgid's one Kepler computation: Astronomy hands it here).
    """
    if planet:
        key = str(planet).strip().lower()
        key = PLANET_NAMES_IT.get(key, key)
        if key not in PLANET_ORBITS:
            raise PhysicsError(f"no mean elements for {planet!r}: one of {', '.join(PLANET_ORBITS)}")
        a_au, eccentricity = PLANET_ORBITS[key]
        central_mass_solar, semi_major_axis_m = 1.0, a_au * AU
    if central_mass_solar is not None:
        gm = GM_SUN * float(central_mass_solar)
    else:
        _need(central_mass_kg=central_mass_kg)
        gm = G * float(central_mass_kg)
    if semi_major_axis_m is None:
        _need(semi_major_axis_m_or_period_s=period_s)
        semi_major_axis_m = (gm * (float(period_s) / (2 * math.pi)) ** 2) ** (1 / 3)
    a = float(semi_major_axis_m)
    period = 2 * math.pi * math.sqrt(a ** 3 / gm)
    e = float(eccentricity)
    data = {"semi_major_axis_m": a, "semi_major_axis_au": a / AU, "period_s": period,
            "period_days": period / 86400, "periapsis_m": a * (1 - e), "apoapsis_m": a * (1 + e),
            "mean_orbital_speed_m_s": 2 * math.pi * a / period, "GM_m3_s2": gm,
            "check": {"a_from_period_m": (gm * (period / (2 * math.pi)) ** 2) ** (1 / 3),
                      "agrees": _agree((gm * (period / (2 * math.pi)) ** 2) ** (1 / 3), a, 1e-10)}}
    r = float(radius_m) if radius_m is not None else a
    data.update(radius_m=r, vis_viva_speed_m_s=math.sqrt(gm * (2 / r - 1 / a)),
                circular_speed_m_s=math.sqrt(gm / r), escape_speed_m_s=math.sqrt(2 * gm / r))
    if central_mass_solar is not None:
        data["note"] = "GM_sun = 1.3271244e20 m^3 s^-2 (IAU 2015 nominal)" + (
            f"; {planet}: Standish mean elements J2000 (a, e)" if planet else "")
    return _out(**data)


def magnitudes(apparent: float | None = None, absolute: float | None = None, distance_pc: float | None = None,
               parallax_mas: float | None = None, extinction: float = 0.0,
               flux_ratio: float | None = None, magnitude_difference: float | None = None) -> dict:
    """Distance modulus m - M = 5 log10(d / 10 pc) + A, parallax distance, magnitude <-> flux ratio (Pogson)."""
    data: dict = {}
    if parallax_mas is not None:
        distance_pc = 1000 / float(parallax_mas)
        data["distance_from_parallax_pc"] = distance_pc
    if flux_ratio is not None:
        data["magnitude_difference"] = -2.5 * math.log10(float(flux_ratio))
    if magnitude_difference is not None:
        data["flux_ratio"] = 10 ** (-0.4 * float(magnitude_difference))
    A = float(extinction)
    if apparent is not None and absolute is not None and distance_pc is None:
        distance_pc = 10 ** ((float(apparent) - float(absolute) - A + 5) / 5)
        data["distance_pc"] = distance_pc
    elif distance_pc is not None:
        modulus = 5 * math.log10(float(distance_pc) / 10) + A
        data.update(distance_pc=float(distance_pc), distance_modulus=modulus, distance_ly=float(distance_pc) * PC /
                    (C * 365.25 * 86400))
        if apparent is not None:
            data["absolute_magnitude"] = float(apparent) - modulus
        if absolute is not None:
            data["apparent_magnitude"] = float(absolute) + modulus
    if not data:
        raise PhysicsError("give two of apparent / absolute / distance_pc (or parallax_mas), or a flux ratio")
    return _out(**data)


def _cosmology_integrals(z: float, om: float, ol: float, ok: float, gauss: bool) -> tuple[float, float, float]:
    """(int_0^z dz/E, int_z^inf dz/((1+z)E), int_0^z dz/((1+z)E)) with E = sqrt(Om (1+z)^3 + Ok (1+z)^2 + OL)."""
    def e(zz):
        return np.sqrt(om * (1 + zz) ** 3 + ok * (1 + zz) ** 2 + ol)

    if gauss:
        nodes, weights = np.polynomial.legendre.leggauss(400)

        def integral(f, a, b):
            x = (b - a) / 2 * nodes + (a + b) / 2
            return float((b - a) / 2 * np.sum(weights * f(x)))

        comoving = integral(lambda zz: 1 / e(zz), 0.0, z)
        # age: substitute a = 1/(1+z): int_0^{a} da / (a E(a))
        age = integral(lambda a: 1 / (a * e(1 / a - 1)), 1e-12, 1 / (1 + z))
        lookback = integral(lambda zz: 1 / ((1 + zz) * e(zz)), 0.0, z)
        return comoving, age, lookback
    grid = np.linspace(0.0, z, 200_001)
    comoving = float(np.trapezoid(1 / e(grid), grid))
    a = np.linspace(1e-9, 1 / (1 + z), 400_001)
    age = float(np.trapezoid(1 / (a * e(1 / a - 1)), a))
    lookback = float(np.trapezoid(1 / ((1 + grid) * e(grid)), grid))
    return comoving, age, lookback


def cosmology(z: float, H0: float | None = None, Om0: float | None = None, Ode0: float | None = None) -> dict:
    """
    Lambda-CDM distances and times at redshift z (matter + curvature + Lambda; radiation neglected, < 0.1 % below
    z ~ 10): comoving, luminosity and angular-diameter distances, lookback time, age at z and today. Default
    parameters: Planck 2018. Two independent quadratures (Gauss-Legendre and trapezoid) must agree.
    """
    h0 = float(H0 if H0 is not None else PLANCK18["H0"])
    om = float(Om0 if Om0 is not None else PLANCK18["Om0"])
    ol = float(Ode0) if Ode0 is not None else 1 - om
    ok = 1 - om - ol
    z = float(z)
    if z < 0:
        raise PhysicsError("z must be >= 0")
    hubble_distance = C / 1e3 / h0                                   # Mpc
    hubble_time = 977.792221 / h0                                    # Gyr (1/H0 with H0 in km/s/Mpc)
    comoving, age, lookback = _cosmology_integrals(z, om, ol, ok, gauss=True)
    comoving2, age2, lookback2 = _cosmology_integrals(z, om, ol, ok, gauss=False)
    dc = hubble_distance * comoving
    if ok > 1e-12:
        dm = hubble_distance / math.sqrt(ok) * math.sinh(math.sqrt(ok) * comoving)
    elif ok < -1e-12:
        dm = hubble_distance / math.sqrt(-ok) * math.sin(math.sqrt(-ok) * comoving)
    else:
        dm = dc
    age_now = hubble_time * _cosmology_integrals(0.0, om, ol, ok, gauss=True)[1]
    return _out(z=z, parameters={"H0_km_s_Mpc": h0, "Om0": om, "Ode0": ol, "Ok0": ok,
                                 "source": PLANCK18["source"] if H0 is None and Om0 is None else "given"},
                comoving_distance_Mpc=dc, transverse_comoving_distance_Mpc=dm, luminosity_distance_Mpc=dm * (1 + z),
                angular_diameter_distance_Mpc=dm / (1 + z), distance_modulus=5 * math.log10(dm * (1 + z) * 1e5)
                if dm > 0 else None, lookback_time_Gyr=hubble_time * lookback, age_at_z_Gyr=hubble_time * age,
                age_now_Gyr=age_now, scale_factor=1 / (1 + z),
                note="radiation neglected (vs astropy Planck18: distances ~0.1 %, ages ~0.2 % apart); for full models "
                     "use astropy.cosmology in run_python",
                check={"comoving_trapezoid_Mpc": hubble_distance * comoving2,
                       "lookback_trapezoid_Gyr": hubble_time * lookback2, "age_trapezoid_Gyr": hubble_time * age2,
                       "agrees": _agree(comoving, comoving2, 1e-6, 1e-12) and _agree(lookback, lookback2, 1e-6, 1e-12)
                       and _agree(age, age2, 1e-4)})
