"""Lenses, refraction, beams, interference and polarisation."""

from __future__ import annotations

import math



from engine.domains.science.physics.theory.common import PhysicsError, _agree, _need, _out


# --------------------------------------------------------------------------- #
# Optics
# --------------------------------------------------------------------------- #

def thin_lens(focal_length: float, object_distance: float | None = None,
              image_distance: float | None = None) -> dict:
    """1/f = 1/d_o + 1/d_i (real-is-positive), magnification; any length unit, the same for all."""
    f = float(focal_length)
    if object_distance is not None:
        do = float(object_distance)
        di = math.inf if do == f else 1 / (1 / f - 1 / do)
    elif image_distance is not None:
        di = float(image_distance)
        do = math.inf if di == f else 1 / (1 / f - 1 / di)
    else:
        raise PhysicsError("give object_distance or image_distance")
    m = -di / do if math.isfinite(di) and math.isfinite(do) else math.inf
    return _out(focal_length=f, object_distance=do, image_distance=di, magnification=m,
                image="at infinity" if not math.isfinite(di) else ("real, inverted" if di > 0 else "virtual, upright"),
                power_dioptres_if_metres=1 / f, convention="real is positive; a mirror: f = R/2",
                check={"newton_xo_xi": (do - f) * (di - f) if math.isfinite(di) else None, "f2": f * f,
                       "agrees": (not math.isfinite(di)) or _agree((do - f) * (di - f), f * f, 1e-9)})


def lensmaker(n: float, r1: float, r2: float, thickness: float = 0.0, n_medium: float = 1.0) -> dict:
    """Lensmaker's equation (thick lens when thickness > 0); radii with the sign convention R > 0 centre to the right."""
    rel = float(n) / float(n_medium) - 1
    inv_r1 = 0.0 if not r1 else 1 / float(r1)
    inv_r2 = 0.0 if not r2 else 1 / float(r2)
    power = rel * (inv_r1 - inv_r2 + rel * float(thickness) * inv_r1 * inv_r2 / (float(n) / float(n_medium)))
    if power == 0:
        raise PhysicsError("zero power: no focusing")
    return _out(focal_length=1 / power, power=power, note="same length unit as the radii")


def refraction(n1: float, n2: float, angle_deg: float) -> dict:
    """Snell, total internal reflection, Brewster angle and Fresnel coefficients (s and p) at an interface."""
    n1, n2, ti = float(n1), float(n2), math.radians(float(angle_deg))
    critical = math.degrees(math.asin(n2 / n1)) if n2 < n1 else None
    s = n1 / n2 * math.sin(ti)
    brewster = math.degrees(math.atan(n2 / n1))
    if abs(s) > 1:
        return _out(total_internal_reflection=True, critical_angle_deg=critical, brewster_angle_deg=brewster,
                    R_s=1.0, R_p=1.0)
    tt = math.asin(s)
    ci, ct = math.cos(ti), math.cos(tt)
    rs = (n1 * ci - n2 * ct) / (n1 * ci + n2 * ct)
    rp = (n2 * ci - n1 * ct) / (n2 * ci + n1 * ct)
    ts = 2 * n1 * ci / (n1 * ci + n2 * ct)
    tp = 2 * n1 * ci / (n2 * ci + n1 * ct)
    big_ts, big_tp = (n2 * ct) / (n1 * ci) * ts ** 2, (n2 * ct) / (n1 * ci) * tp ** 2
    return _out(refraction_angle_deg=math.degrees(tt), total_internal_reflection=False, critical_angle_deg=critical,
                brewster_angle_deg=brewster, R_s=rs ** 2, R_p=rp ** 2, T_s=big_ts, T_p=big_tp,
                R_unpolarised=(rs ** 2 + rp ** 2) / 2,
                check={"R_plus_T_s": rs ** 2 + big_ts, "R_plus_T_p": rp ** 2 + big_tp,
                       "agrees": _agree(rs ** 2 + big_ts, 1.0, 1e-9) and _agree(rp ** 2 + big_tp, 1.0, 1e-9)})


def gaussian_beam(wavelength_nm: float, waist_mm: float, z_mm: float = 0.0, n: float = 1.0,
                  m2: float = 1.0) -> dict:
    """Gaussian beam (TEM00, or M^2 > 1): Rayleigh range, radius w(z), wavefront curvature R(z), Gouy phase."""
    lam = float(wavelength_nm) * 1e-6 / float(n) * float(m2)        # mm in the medium, embedded M^2
    w0, z = float(waist_mm), float(z_mm)
    zr = math.pi * w0 ** 2 / lam
    w = w0 * math.sqrt(1 + (z / zr) ** 2)
    radius = math.inf if z == 0 else z * (1 + (zr / z) ** 2)
    q = complex(z, zr)
    w_from_q = math.sqrt(-lam / (math.pi * (1 / q).imag))
    return _out(rayleigh_range_mm=zr, beam_radius_mm=w, curvature_radius_mm=radius,
                gouy_phase_rad=math.atan(z / zr), half_angle_divergence_mrad=1e3 * lam / (math.pi * w0),
                confocal_parameter_mm=2 * zr,
                check={"w_from_complex_q_mm": w_from_q, "agrees": _agree(w, w_from_q, 1e-9)})


def interference(kind: str, wavelength_nm: float, screen_m: float | None = None, slit_spacing_mm: float | None = None,
                 slit_width_mm: float | None = None, lines_per_mm: float | None = None, orders: int = 3,
                 thickness_nm: float | None = None, n_film: float | None = None) -> dict:
    """double_slit / single_slit / grating / thin_film: fringe positions, angles, minima, the film's reflections."""
    lam = float(wavelength_nm) * 1e-9
    kind = str(kind).lower()
    rows = []
    if kind == "double_slit":
        _need(slit_spacing_mm=slit_spacing_mm)
        d = float(slit_spacing_mm) * 1e-3
        for m in range(0, int(orders) + 1):
            s = m * lam / d
            if abs(s) > 1:
                break
            theta = math.asin(s)
            rows.append({"order": m, "angle_deg": math.degrees(theta),
                         "position_mm": 1e3 * float(screen_m) * math.tan(theta) if screen_m else None})
        data = {"bright_fringes": rows}
        if screen_m:
            data["fringe_spacing_small_angle_mm"] = 1e3 * lam * float(screen_m) / d
    elif kind == "single_slit":
        _need(slit_width_mm=slit_width_mm)
        a = float(slit_width_mm) * 1e-3
        for m in range(1, int(orders) + 1):
            s = m * lam / a
            if s > 1:
                break
            theta = math.asin(s)
            rows.append({"order": m, "angle_deg": math.degrees(theta),
                         "position_mm": 1e3 * float(screen_m) * math.tan(theta) if screen_m else None})
        data = {"dark_minima": rows}
        if screen_m:
            data["central_maximum_width_mm"] = 2e3 * float(screen_m) * math.tan(math.asin(min(lam / a, 1)))
    elif kind == "grating":
        _need(lines_per_mm=lines_per_mm)
        d = 1e-3 / float(lines_per_mm)
        for m in range(1, int(orders) + 1):
            s = m * lam / d
            if s > 1:
                break
            theta = math.asin(s)
            rows.append({"order": m, "angle_deg": math.degrees(theta),
                         "position_mm": 1e3 * float(screen_m) * math.tan(theta) if screen_m else None})
        data = {"maxima": rows, "max_order": int(d / lam)}
    elif kind == "thin_film":
        _need(thickness_nm=thickness_nm, n_film=n_film)
        path = 2 * float(n_film) * float(thickness_nm)
        data = {"optical_path_difference_nm": path,
                "note": "one phase flip at the top surface (film in air): reflection maximum when 2 n t = (m + 1/2) "
                        "lambda",
                "reflection_maxima_nm": [path / (m + 0.5) for m in range(0, 6) if 380 <= path / (m + 0.5) <= 780],
                "reflection_minima_nm": [path / m for m in range(1, 7) if 380 <= path / m <= 780]}
    else:
        raise PhysicsError("kind: double_slit, single_slit, grating, thin_film")
    return _out(kind=kind, wavelength_nm=float(wavelength_nm), **data)


def malus(intensity0: float, angle_deg: float, unpolarised: bool = False) -> dict:
    i1 = float(intensity0) / 2 if unpolarised else float(intensity0)
    return _out(transmitted=i1 * math.cos(math.radians(float(angle_deg))) ** 2,
                note="I = I0 cos^2(theta)" + ("; the first polariser halves unpolarised light" if unpolarised else ""))
