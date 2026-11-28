"""
The ISA / US 1976 standard atmosphere and the airspeeds that depend on it.

  isa(altitude, delta_T)     temperature, pressure, density, speed of sound, viscosity at a GEOMETRIC altitude
                             (converted to geopotential, r0 = 6,356,766 m) from -2 to 86 km; delta_T shifts the
                             temperature (an "ISA + 15" day) at the same pressure, as performance charts do
  altitudes(...)             pressure altitude from QNH or a pressure, density altitude from the outside temperature
  airspeed(...)              one of CAS / EAS / TAS / Mach -> all of them (subsonic, compressible pitot relations)

Layers (geopotential base in m, lapse rate in K/m): 0 -0.0065, 11000 0, 20000 +0.001, 32000 +0.0028, 47000 0,
51000 -0.0028, 71000 -0.002, up to 84852. Sea level: 288.15 K, 101325 Pa, 1.225 kg/m3. Viscosity: Sutherland's law
(1.458e-6, 110.4 K). The troposphere is checked against the Geography agent's own formula (engine.domains.humanities.geography.meteo).
"""

from __future__ import annotations

import math
from typing import Any

from engine.domains.engineering.aeronautics import AeroError, check
from engine.domains.engineering.mechanics.units import G0, q, q_opt

R_AIR = 287.05287                   # J/(kg K)
GAMMA = 1.4
T0, P0 = 288.15, 101325.0
RHO0 = P0 / (R_AIR * T0)            # 1.225 kg/m3
A0 = math.sqrt(GAMMA * R_AIR * T0)  # 340.29 m/s
R_EARTH = 6_356_766.0               # m, the US 1976 effective radius
FT = 0.3048
LAYERS = ((0.0, -0.0065), (11_000.0, 0.0), (20_000.0, 0.001), (32_000.0, 0.0028), (47_000.0, 0.0),
          (51_000.0, -0.0028), (71_000.0, -0.002), (84_852.0, 0.0))


def _bases() -> list[tuple[float, float, float, float]]:
    """(base geopotential height, lapse, base temperature, base pressure) of every layer."""
    rows = []
    t, p = T0, P0
    for i, (h, lapse) in enumerate(LAYERS[:-1]):
        rows.append((h, lapse, t, p))
        top = LAYERS[i + 1][0]
        dh = top - h
        if lapse == 0:
            p = p * math.exp(-G0 * dh / (R_AIR * t))
        else:
            t_top = t + lapse * dh
            p = p * (t_top / t) ** (-G0 / (lapse * R_AIR))
            t = t_top
    return rows


BASES = _bases()
TOP = R_EARTH * LAYERS[-1][0] / (R_EARTH - LAYERS[-1][0])      # 86 km geometric


def geopotential(h_geometric: float) -> float:
    return R_EARTH * h_geometric / (R_EARTH + h_geometric)


def geometric(h_geopotential: float) -> float:
    return R_EARTH * h_geopotential / (R_EARTH - h_geopotential)


def standard(h_geometric: float) -> tuple[float, float]:
    """(temperature K, pressure Pa) of the standard day at a geometric altitude in m."""
    hp = geopotential(h_geometric)
    if not -2001 <= hp <= LAYERS[-1][0] + 1.0:
        raise AeroError("the standard atmosphere is defined from -2 km to 86 km")
    base = next(row for row in reversed(BASES) if hp >= row[0] or row is BASES[0])
    h_b, lapse, t_b, p_b = base
    dh = hp - h_b
    if lapse == 0:
        return t_b, p_b * math.exp(-G0 * dh / (R_AIR * t_b))
    t = t_b + lapse * dh
    return t, p_b * (t / t_b) ** (-G0 / (lapse * R_AIR))


def viscosity(temperature_k: float) -> float:
    return 1.458e-6 * temperature_k ** 1.5 / (temperature_k + 110.4)


def state(h_geometric: float, delta_t: float = 0.0) -> dict:
    """Plain floats in SI (the internal form used by the other modules)."""
    t_std, p = standard(h_geometric)
    t = t_std + delta_t
    if t <= 0:
        raise AeroError("the temperature deviation gives an absolute temperature below zero")
    rho = p / (R_AIR * t)
    mu = viscosity(t)
    return {"T": t, "p": p, "rho": rho, "a": math.sqrt(GAMMA * R_AIR * t), "mu": mu, "nu": mu / rho}


def density(altitude: Any = 0, delta_T: Any = None, rho: Any = None) -> float:
    """Air density for the other modules: given directly, or the ISA value at an altitude (+ deviation)."""
    if rho is not None:
        return q(rho, "density", "rho")
    return state(q(altitude, "length", "altitude"), q_opt(delta_T, "temperature_difference", "delta_T") or 0.0)["rho"]


def isa(altitude: Any = 0, delta_T: Any = None) -> dict:
    h = q(altitude, "length", "altitude")
    dt = q_opt(delta_T, "temperature_difference", "delta_T") or 0.0
    s = state(h, dt)
    out = {"altitude_m": h, "altitude_ft": h / FT, "geopotential_altitude_m": geopotential(h),
           "temperature_K": s["T"], "temperature_C": s["T"] - 273.15, "pressure_Pa": s["p"],
           "pressure_hPa": s["p"] / 100, "density_kg_m3": s["rho"], "speed_of_sound_m_s": s["a"],
           "speed_of_sound_kt": s["a"] * 3600 / 1852, "dynamic_viscosity_Pa_s": s["mu"],
           "kinematic_viscosity_m2_s": s["nu"], "theta": s["T"] / T0, "delta": s["p"] / P0,
           "sigma": s["rho"] / RHO0, "model": "ISA / US Standard Atmosphere 1976 (geometric altitude)"}
    if dt:
        out["note"] = f"ISA {dt:+g} K: same pressure as the standard day, temperature and density shifted"
    if -500 <= h <= 11_000 and not dt:
        from engine.domains.humanities.geography.meteo import standard_atmosphere

        geo = standard_atmosphere(geopotential(h))
        out["check"] = check("Geography agent's troposphere formula at the geopotential altitude (pressure, hPa)",
                             round(s["p"] / 100, 2), geo["pressure_hpa"], rel_tol=2e-3)
    return out


def _pressure_altitude_from_pressure(p: float) -> float:
    """ISA (geopotential) altitude of the standard day where the pressure is p: flight levels and altimeters use
    it (the geometric one put FL350's pressure at 35 053 ft)."""
    low, high = -2000.0, TOP
    if not standard(high)[1] <= p <= standard(low)[1]:
        raise AeroError("pressure outside the standard atmosphere (-2 .. 86 km)")
    for _ in range(100):
        mid = (low + high) / 2
        if standard(mid)[1] > p:
            low = mid
        else:
            high = mid
    return geopotential((low + high) / 2)


def _altitude_for_density(rho: float) -> float:
    low, high = -2000.0, TOP
    for _ in range(100):
        mid = (low + high) / 2
        t, p = standard(mid)
        if p / (R_AIR * t) > rho:
            low = mid
        else:
            high = mid
    return geopotential((low + high) / 2)                  # ISA altitude, as the pressure altitude


def altitudes(elevation: Any = 0, qnh: Any = None, pressure: Any = None, oat: Any = None) -> dict:
    """
    Pressure altitude (from the station pressure, or from QNH and the field elevation) and density altitude (with the
    outside air temperature). Rule-of-thumb check: DA ~ PA + 120 ft per °C above the ISA temperature.
    """
    elev = q(elevation, "length", "elevation")
    if pressure is not None:
        p = q(pressure, "stress", "pressure")
    elif qnh is not None:
        qnh_pa = q(qnh, "stress", "QNH")
        # QNH is the station pressure reduced to sea level along the standard atmosphere
        p = qnh_pa * (1 - 0.0065 * geopotential(elev) / T0) ** 5.25588
    else:
        p = standard(elev)[1]
    pa = _pressure_altitude_from_pressure(p)
    out = {"station_pressure_hPa": p / 100, "pressure_altitude_m": pa, "pressure_altitude_ft": pa / FT}
    if oat is not None:
        t = q(oat, "temperature", "OAT")
        rho = p / (R_AIR * t)
        da = _altitude_for_density(rho)
        isa_t = standard(pa)[0]
        out.update({"density_kg_m3": rho, "density_altitude_m": da, "density_altitude_ft": da / FT,
                    "isa_temperature_at_PA_C": isa_t - 273.15, "isa_deviation_K": t - isa_t,
                    "sigma": rho / RHO0})
        thumb_ft = pa / FT + 120 * (t - isa_t)
        out["check"] = check("rule of thumb DA = PA + 120 ft/°C (approximate)", round(da / FT), round(thumb_ft),
                             rel_tol=0.08, abs_tol=300)
        if da > 2500 and da - elev > 1500:
            out["warning"] = ("high density altitude: longer take-off roll, lower climb rate; use the aircraft's "
                              "flight manual charts")
    return out


def _cas_to_mach(cas: float, p: float) -> float:
    qc = P0 * ((1 + 0.2 * (cas / A0) ** 2) ** 3.5 - 1)
    return math.sqrt(5 * ((qc / p + 1) ** (2 / 7) - 1))


def _mach_to_cas(mach: float, p: float) -> float:
    qc = p * ((1 + 0.2 * mach ** 2) ** 3.5 - 1)
    return A0 * math.sqrt(5 * ((qc / P0 + 1) ** (2 / 7) - 1))


def airspeed(altitude: Any = 0, delta_T: Any = None, cas: Any = None, eas: Any = None, tas: Any = None,
             mach: float | None = None) -> dict:
    """One airspeed -> CAS, EAS, TAS, Mach and dynamic pressures (subsonic: compressible pitot, no position error)."""
    h = q(altitude, "length", "altitude")
    dt = q_opt(delta_T, "temperature_difference", "delta_T") or 0.0
    s = state(h, dt)
    given = [name for name, value in (("cas", cas), ("eas", eas), ("tas", tas), ("mach", mach)) if value is not None]
    if len(given) != 1:
        raise AeroError("give exactly one of cas, eas, tas, mach")
    if mach is not None:
        m = float(mach)
    elif tas is not None:
        m = q(tas, "velocity", "TAS") / s["a"]
    elif eas is not None:
        m = q(eas, "velocity", "EAS") * math.sqrt(RHO0 / s["rho"]) / s["a"]
    else:
        m = _cas_to_mach(q(cas, "velocity", "CAS"), s["p"])
    if not 0 <= m < 1:
        raise AeroError(f"Mach {m:.3g}: only subsonic speeds (M < 1) are handled here")
    v = m * s["a"]
    e = v * math.sqrt(s["rho"] / RHO0)
    c = _mach_to_cas(m, s["p"])
    kt = 3600 / 1852
    out = {"mach": m, "TAS_m_s": v, "TAS_kt": v * kt, "EAS_m_s": e, "EAS_kt": e * kt, "CAS_m_s": c, "CAS_kt": c * kt,
           "dynamic_pressure_Pa": 0.5 * s["rho"] * v ** 2,
           "impact_pressure_Pa": s["p"] * ((1 + 0.2 * m ** 2) ** 3.5 - 1),
           "density_kg_m3": s["rho"], "speed_of_sound_m_s": s["a"],
           "note": "no instrument / position error: IAS = CAS assumed"}
    if m <= 0.85:
        # independent check: the compressibility-correction series EAS = CAS (1 - (1-δ)M²/8 - 3(1-10δ+9δ²)M⁴/640)
        d = s["p"] / P0
        series = c * (1 - (1 - d) * m ** 2 / 8 - 3 * (1 - 10 * d + 9 * d * d) * m ** 4 / 640)
        out["check"] = check("compressibility-correction series (EAS from CAS, M <= 0.85)", e, series, rel_tol=0.01)
    if m > 0.3:
        out["note"] += "; above Mach 0.3 compressibility matters: CAS and EAS differ"
    return out
