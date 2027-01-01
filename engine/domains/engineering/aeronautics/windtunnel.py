"""
Wind-tunnel tests: the test-section conditions, the classic wall corrections and the comparison with theory
(Barlow, Rae & Pope, "Low-Speed Wind Tunnel Testing", 3rd ed., ch. 9-10).

  test_section     air density (ideal gas) from pressure and temperature, speed from the dynamic pressure or a
                   manometer reading, Reynolds and Mach numbers (Sutherland viscosity)
  corrections_2d   an airfoil spanning a closed test section: solid blockage (ε_sb = Λ·σ, Λ the body shape factor
                   of the airfoil, given), wake blockage (ε_wb = (c/4h)·cd_u), streamline curvature
                   (σ = π²/48·(c/h)²): corrected α, cl, cd, cm1/4, q and Re
  corrections_3d   a wing in a closed jet: the boundary correction Δα = δ·(S/C)·CL, ΔCD = δ·(S/C)·CL², with an
                   optional total blockage factor on q
  analyse_polar    measured α / CL / CD / Cm: lift slope with its uncertainty (fit of engine.domains.science.physics.experiment),
                   zero-lift angle, CLmax and stall, drag polar fit CD = CD0 + k·CL², best L/D; theory vs data with
                   the compatibility test (2π per rad in 2D, Helmbold for a finite wing, thin-airfoil zero-lift
                   angle of a NACA section)
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from engine.domains.engineering.aeronautics import AeroError, check, linear_fit
from engine.domains.engineering.aeronautics.atmosphere import GAMMA, R_AIR, viscosity
from engine.domains.engineering.mechanics.units import G0, q, q_opt


def test_section(pressure: Any = "101325 Pa", temperature: Any = "20 °C", dynamic_pressure: Any = None,
                 manometer_height: Any = None, manometer_density: Any = "1000 kg/m3", manometer_angle_deg: float = 90.0,
                 speed: Any = None, chord: Any = None) -> dict:
    p = q(pressure, "stress", "pressure")
    t = q(temperature, "temperature", "temperature")
    rho = p / (R_AIR * t)
    if dynamic_pressure is not None:
        qq = q(dynamic_pressure, "stress", "dynamic_pressure")
    elif manometer_height is not None:
        qq = q(manometer_density, "density", "manometer_density") * G0 * q(manometer_height, "length",
                                                                            "manometer_height") \
            * math.sin(math.radians(float(manometer_angle_deg)))
    elif speed is not None:
        v = q(speed, "velocity", "speed")
        qq = 0.5 * rho * v * v
    else:
        raise AeroError("give dynamic_pressure, a manometer_height or the speed")
    v = math.sqrt(2 * qq / rho)
    mu = viscosity(t)
    out: dict[str, Any] = {"density_kg_m3": rho, "dynamic_pressure_Pa": qq, "speed_m_s": v,
                           "mach": v / math.sqrt(GAMMA * R_AIR * t), "dynamic_viscosity_Pa_s": mu,
                           "check": check("q = ½ρV²", qq, 0.5 * rho * v * v, rel_tol=1e-9)}
    if chord is not None:
        c = q(chord, "length", "chord")
        out["reynolds"] = rho * v * c / mu
    if out["mach"] > 0.3:
        out["note"] = "Mach above 0.3: the incompressible q = ½ρV² is no longer accurate"
    return out


def corrections_2d(chord: Any, height: Any, alpha_deg: Sequence[float] | float, cl: Sequence[float] | float,
                   cd: Sequence[float] | float | None = None, cm_quarter: Sequence[float] | float | None = None,
                   shape_factor: float | None = None) -> dict:
    c, h = q(chord, "length", "chord"), q(height, "length", "height")
    if c <= 0 or h <= c:
        raise AeroError("the test section height must exceed the chord")
    alpha = np.atleast_1d(np.asarray(alpha_deg, dtype=float))
    clu = np.atleast_1d(np.asarray(cl, dtype=float))
    cdu = np.atleast_1d(np.asarray(cd, dtype=float)) if cd is not None else np.zeros_like(clu)
    cmu = np.atleast_1d(np.asarray(cm_quarter, dtype=float)) if cm_quarter is not None else np.zeros_like(clu)
    if not (alpha.shape == clu.shape == cdu.shape == cmu.shape):
        raise AeroError("alpha, cl, cd and cm need the same length")
    sigma = math.pi ** 2 / 48 * (c / h) ** 2
    eps_sb = float(shape_factor) * sigma if shape_factor is not None else 0.0
    eps_wb = c / (4 * h) * cdu
    eps = eps_sb + eps_wb
    alpha_c = alpha + 57.3 * sigma / (2 * math.pi) * (clu + 4 * cmu)
    cl_c = clu * (1 - sigma - 2 * eps)
    cm_c = cmu * (1 - 2 * eps) + sigma * cl_c / 4
    cd_c = cdu * (1 - 3 * eps_sb - 2 * eps_wb)
    out: dict[str, Any] = {"sigma": sigma, "solid_blockage": eps_sb, "wake_blockage": eps_wb.tolist(),
                           "rows": [{"alpha_deg": float(a), "cl": float(l), "cd": float(d), "cm_quarter": float(m),
                                     "q_factor": float(1 + 2 * e), "reynolds_factor": float(1 + e)}
                                    for a, l, d, m, e in zip(alpha_c, cl_c, cd_c, cm_c, eps)],
                           "method": "Barlow, Rae & Pope (3rd ed.) 2D corrections: σ = π²/48 (c/h)², ε = ε_sb + "
                                     "ε_wb; α += 57.3σ/2π (cl + 4cm), cl ×(1 - σ - 2ε), cd ×(1 - 3ε_sb - 2ε_wb)"}
    if shape_factor is None:
        out["note"] = "solid blockage not applied: give the airfoil's body shape factor Λ (Barlow, Rae & Pope ch. 9)"
    if c / h > 0.35:
        out["warning"] = "chord above 35 % of the section height: the corrections become unreliable"
    return out


def corrections_3d(wing_area: Any, section_area: Any, alpha_deg: Sequence[float] | float,
                   CL: Sequence[float] | float, CD: Sequence[float] | float | None = None, delta: float = 0.125,
                   blockage: float = 0.0) -> dict:
    s, c = q(wing_area, "area", "wing_area"), q(section_area, "area", "section_area")
    alpha = np.atleast_1d(np.asarray(alpha_deg, dtype=float))
    clu = np.atleast_1d(np.asarray(CL, dtype=float))
    cdu = np.atleast_1d(np.asarray(CD, dtype=float)) if CD is not None else np.zeros_like(clu)
    factor = 1 + 2 * float(blockage)
    cl_q = clu / factor
    d_alpha = float(delta) * s / c * cl_q * 57.3
    d_cd = float(delta) * s / c * cl_q ** 2
    out = {"delta": delta, "S_over_C": s / c,
           "rows": [{"alpha_deg": float(a + da), "CL": float(cl), "CD": float(cd / factor + dc)}
                    for a, da, cl, cd, dc in zip(alpha, d_alpha, cl_q, cdu, d_cd)],
           "method": "boundary correction (Glauert / Barlow, Rae & Pope ch. 10): Δα = δ(S/C)CL·57.3, "
                     "ΔCD = δ(S/C)CL²; q multiplied by 1 + 2ε_total",
           "note": "δ = 0.125 is the closed circular jet value for a small wing; take δ for your section shape, "
                   "span ratio and load distribution from Barlow, Rae & Pope ch. 10"}
    if s / c > 0.15:
        out["warning"] = "wing area above 15 % of the section: large corrections, results less reliable"
    return out


def analyse_polar(alpha_deg: Sequence[float], CL: Sequence[float], CD: Sequence[float] | None = None,
                  Cm: Sequence[float] | None = None, aspect_ratio: float | None = None, naca: str | None = None,
                  linear_range_deg: Sequence[float] = (-4.0, 6.0), sweep_half_chord_deg: float = 0.0,
                  mach: float = 0.0) -> dict:
    from engine.domains.engineering.aeronautics.airfoils import polar_summary, thin_airfoil
    from engine.domains.engineering.aeronautics.wings import helmbold_slope
    from engine.domains.science.physics.experiment import compatibility

    alpha = np.asarray(alpha_deg, dtype=float)
    cl = np.asarray(CL, dtype=float)
    if alpha.shape != cl.shape or alpha.size < 4:
        raise AeroError("alpha_deg and CL: the same length, at least 4 points")
    summary = polar_summary(alpha, cl, CD, Cm, linear_range_deg)
    out: dict[str, Any] = {"summary": summary}
    if "lift_slope_per_deg" in summary:
        slope_rad = summary["lift_slope_per_rad"]
        slope_u_rad = summary["lift_slope_uncertainty"] * 180 / math.pi
        if aspect_ratio:
            theory = helmbold_slope(float(aspect_ratio), float(sweep_half_chord_deg), float(mach))
            label = "Helmbold / DATCOM finite-wing lift slope"
        else:
            theory = 2 * math.pi / math.sqrt(1 - float(mach) ** 2)
            label = "thin-airfoil lift slope 2π/√(1-M²) per rad"
        comparison = {"theory": label, "theory_per_rad": theory, "measured_per_rad": slope_rad,
                      "measured_uncertainty_per_rad": slope_u_rad, "ratio": slope_rad / theory}
        if slope_u_rad > 0:
            comparison["compatibility"] = compatibility(slope_rad, slope_u_rad, theory)
        out["lift_slope_vs_theory"] = comparison
        if naca:
            thin = thin_airfoil(naca)
            out["zero_lift_vs_thin_airfoil"] = {"measured_deg": summary["alpha_zero_lift_deg"],
                                                "thin_airfoil_deg": thin["alpha_zero_lift_deg"]}
    if CD is not None:
        cd = np.asarray(CD, dtype=float)
        low, high = (float(v) for v in linear_range_deg)
        mask = (alpha >= low) & (alpha <= high)
        if mask.sum() >= 3:
            line = linear_fit(cl[mask] ** 2, cd[mask])
            out["drag_polar_fit"] = {"CD0": line["intercept"], "CD0_uncertainty": line["intercept_uncertainty"],
                                     "k": line["slope"], "k_uncertainty": line["slope_uncertainty"],
                                     "model": "CD = CD0 + k·CL² on the linear range"}
            if aspect_ratio and line["slope"] > 0:
                out["drag_polar_fit"]["oswald_e"] = 1 / (math.pi * float(aspect_ratio) * line["slope"])
    out["note"] = "the uncertainties come from the scatter of the points (no error bars given)"
    return out


def reynolds(speed: Any, length: Any, altitude: Any = 0, temperature: Any = None) -> dict:
    from engine.domains.engineering.aeronautics.atmosphere import state

    v, length_m = q(speed, "velocity", "speed"), q(length, "length", "length")
    s = state(q(altitude, "length", "altitude"))
    t = q_opt(temperature, "temperature", "temperature")
    rho, mu = (s["p"] / (R_AIR * t), viscosity(t)) if t is not None else (s["rho"], s["mu"])
    re = rho * v * length_m / mu
    regime = ("laminar flow likely over much of the surface (low Reynolds: model aircraft, small drones)"
              if re < 5e5 else "transition likely on the surface" if re < 3e6 else "mostly turbulent boundary layer")
    return {"reynolds": re, "density_kg_m3": rho, "dynamic_viscosity_Pa_s": mu, "regime": regime}
