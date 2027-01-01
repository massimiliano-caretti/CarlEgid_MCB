"""
Airfoils: coordinates, files, geometry and the 2D aerodynamics that need no external program.

  naca(code)            NACA 4-digit (2412) and 5-digit standard-camber (23012) sections, cosine spacing, closed
                        trailing edge (Abbott & von Doenhoff equations, -0.1036 x^4 term)
  read_dat / write_dat  Selig (one loop from the upper trailing edge round the nose to the lower trailing edge) and
                        Lednicer (counts line, upper then lower surface from the nose) coordinate files
  geometry              thickness and camber (value and position), nose radius estimate, area
  thin_airfoil          thin-airfoil theory on the camber line: zero-lift angle, lift slope 2π, moment about the
                        quarter chord (Fourier coefficients A0, A1, A2 integrated numerically)
  panel                 Hess-Smith panel method (constant-strength sources + one uniform vortex, Kutta condition):
                        inviscid cl and the pressure distribution; check: cl from the circulation vs the integrated
                        pressures
  read_polar            an XFOIL polar file (PACC): clmax, stall angle, minimum drag, best L/D, lift slope and
                        zero-lift angle from the linear range (weighted fit of engine.domains.science.physics.experiment)
  xfoil_script          the command script XFOIL reads on its standard input to compute a viscous polar

Coordinates are (x, y) in chord units, internally in Selig order.
"""

from __future__ import annotations

import math
import re
from typing import Any, Sequence

import numpy as np

from engine.domains.engineering.aeronautics import AeroError, check

FIVE_DIGIT = {1: (0.0580, 361.4), 2: (0.1260, 51.640), 3: (0.2025, 15.957), 4: (0.2900, 6.643), 5: (0.3910, 3.230)}
MAX_POINTS = 2000


# --------------------------------------------------------------------------- #
# Coordinates
# --------------------------------------------------------------------------- #

def _camber(code: str, x: np.ndarray) -> tuple[np.ndarray, np.ndarray, float]:
    """(yc, dyc/dx, t) of a NACA designation."""
    digits = re.sub(r"\D", "", str(code))
    if len(digits) == 4:
        m, p, t = int(digits[0]) / 100, int(digits[1]) / 10, int(digits[2:]) / 100
        if m == 0 or p == 0:
            return np.zeros_like(x), np.zeros_like(x), t
        front = x < p
        yc = np.where(front, m / p ** 2 * (2 * p * x - x ** 2), m / (1 - p) ** 2 * ((1 - 2 * p) + 2 * p * x - x ** 2))
        dyc = np.where(front, 2 * m / p ** 2 * (p - x), 2 * m / (1 - p) ** 2 * (p - x))
        return yc, dyc, t
    if len(digits) == 5:
        design, position, reflex, t = int(digits[0]), int(digits[1]), int(digits[2]), int(digits[3:]) / 100
        if reflex != 0 or position not in FIVE_DIGIT:
            raise AeroError("5-digit sections: standard camber lines only (210xx .. 250xx, third digit 0)")
        r, k1 = FIVE_DIGIT[position]
        k1 *= (0.15 * design) / 0.3
        front = x < r
        yc = np.where(front, k1 / 6 * (x ** 3 - 3 * r * x ** 2 + r ** 2 * (3 - r) * x), k1 * r ** 3 / 6 * (1 - x))
        dyc = np.where(front, k1 / 6 * (3 * x ** 2 - 6 * r * x + r ** 2 * (3 - r)), -k1 * r ** 3 / 6)
        return yc, dyc, t
    raise AeroError(f"NACA {code!r}: 4 digits (e.g. 2412) or 5 digits (e.g. 23012)")


def naca_coordinates(code: str, points: int = 81) -> np.ndarray:
    n = max(20, min(int(points), MAX_POINTS // 2))
    beta = np.linspace(0, math.pi, n)
    x = 0.5 * (1 - np.cos(beta))
    yc, dyc, t = _camber(code, x)
    if not 0 < t <= 0.4:
        raise AeroError("thickness must be between 1 and 40 % of the chord")
    yt = 5 * t * (0.2969 * np.sqrt(x) - 0.1260 * x - 0.3516 * x ** 2 + 0.2843 * x ** 3 - 0.1036 * x ** 4)
    theta = np.arctan(dyc)
    xu, yu = x - yt * np.sin(theta), yc + yt * np.cos(theta)
    xl, yl = x + yt * np.sin(theta), yc - yt * np.cos(theta)
    upper = np.column_stack([xu, yu])[::-1]
    lower = np.column_stack([xl, yl])[1:]
    return np.vstack([upper, lower])


def naca(naca: str, points: int = 81) -> dict:
    coords = naca_coordinates(naca, points)
    return {"name": f"NACA {re.sub(r'\D', '', str(naca))}", "points": len(coords), **geometry(coords),
            "_coords": coords}


def read_dat(text: str) -> dict:
    """Selig or Lednicer coordinates -> {name, format, coords (Selig order)}."""
    name, rows = "", []
    for line in str(text).splitlines():
        parts = line.replace(",", " ").split()
        if not parts:
            continue
        try:
            values = [float(v) for v in parts[:2]]
        except ValueError:
            if not rows and not name:
                name = line.strip()
            continue
        if len(values) == 2:
            rows.append(values)
    if len(rows) < 6:
        raise AeroError("not an airfoil file: fewer than 6 coordinate pairs")
    if len(rows) > MAX_POINTS:
        raise AeroError(f"more than {MAX_POINTS} points")
    data = np.asarray(rows, dtype=float)
    if data[0, 0] > 1.5 and data[0, 1] > 1.5:                     # Lednicer: "n_upper. n_lower." first
        nu, nl = int(round(data[0, 0])), int(round(data[0, 1]))
        body = data[1:]
        if nu + nl != len(body):
            raise AeroError(f"Lednicer counts {nu} + {nl} do not match the {len(body)} points")
        upper, lower = body[:nu], body[nu:]
        coords = np.vstack([upper[::-1], lower[1:] if np.allclose(lower[0], upper[0]) else lower])
        kind = "Lednicer"
    else:
        coords, kind = data, "Selig"
    chord = coords[:, 0].max() - coords[:, 0].min()
    if chord <= 0:
        raise AeroError("the x coordinates have no extent")
    if not 0.9 <= chord <= 1.1:
        lead = coords[:, 0].min()
        coords = np.column_stack([(coords[:, 0] - lead) / chord, coords[:, 1] / chord])
    return {"name": name or "airfoil", "format": kind, "coords": coords}


def write_dat(name: str, coords: np.ndarray, fmt: str = "selig") -> str:
    coords = np.asarray(coords, dtype=float)
    if fmt.lower() == "lednicer":
        nose = int(np.argmin(coords[:, 0]))
        upper, lower = coords[:nose + 1][::-1], coords[nose:]
        lines = [name, f"{len(upper):d}.  {len(lower):d}.", ""]
        lines += [f"{x:.6f}  {y:.6f}" for x, y in upper] + [""] + [f"{x:.6f}  {y:.6f}" for x, y in lower]
    else:
        lines = [name] + [f"{x:.6f}  {y:.6f}" for x, y in coords]
    return "\n".join(lines) + "\n"


def _surfaces(coords: np.ndarray, samples: int = 400) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    nose = int(np.argmin(coords[:, 0]))
    upper, lower = coords[:nose + 1][::-1], coords[nose:]
    x = 0.5 * (1 - np.cos(np.linspace(0, math.pi, samples)))
    x = coords[nose, 0] + x * (coords[:, 0].max() - coords[nose, 0])
    yu = np.interp(x, upper[:, 0], upper[:, 1])
    yl = np.interp(x, lower[:, 0], lower[:, 1])
    if np.mean(yu - yl) < 0:                                       # clockwise file: swap
        yu, yl = yl, yu
    return x, yu, yl


def geometry(coords: np.ndarray) -> dict:
    x, yu, yl = _surfaces(np.asarray(coords, dtype=float))
    thickness, camber = yu - yl, (yu + yl) / 2
    it, ic = int(np.argmax(thickness)), int(np.argmax(np.abs(camber)))
    # nose radius: circle through the nose and the points at x = 0.5 % chord
    near = x <= x[0] + 0.005
    radius = float(np.max(thickness[near]) ** 2 / (8 * max(x[near][np.argmax(thickness[near])] - x[0], 1e-9)) +
                   (x[near][np.argmax(thickness[near])] - x[0]) / 2) if near.sum() > 1 else None
    return {"max_thickness": float(thickness[it]), "max_thickness_at_x": float(x[it]),
            "max_camber": float(camber[ic]), "max_camber_at_x": float(x[ic]),
            "area_per_chord2": float(np.trapezoid(thickness, x)), "nose_radius_estimate": radius,
            "trailing_edge_gap": float(abs(coords[0, 1] - coords[-1, 1]))}


def coordinates(airfoil: Any = None, naca: str | None = None, points: int = 81) -> tuple[str, np.ndarray]:
    """The airfoil of a call: {name, coords [[x, y]...]} / coordinate list / NACA code."""
    if naca:
        return f"NACA {re.sub(r'\D', '', str(naca))}", naca_coordinates(naca, points)
    if isinstance(airfoil, str):
        if re.fullmatch(r"\s*(?:naca)?\s*\d{4,5}\s*", airfoil, re.I):
            return coordinates(naca=airfoil, points=points)
        parsed = read_dat(airfoil)
        return parsed["name"], parsed["coords"]
    if isinstance(airfoil, dict):
        return str(airfoil.get("name") or "airfoil"), np.asarray(airfoil["coords"], dtype=float)
    if isinstance(airfoil, (list, tuple)) and airfoil:
        return "airfoil", np.asarray(airfoil, dtype=float)
    raise AeroError("give naca (e.g. '2412') or airfoil coordinates [[x, y], ...] in Selig order")


# --------------------------------------------------------------------------- #
# Thin-airfoil theory
# --------------------------------------------------------------------------- #

def thin_airfoil(naca: str | None = None, airfoil: Any = None, alpha_deg: float = 0.0) -> dict:
    theta = np.linspace(0, math.pi, 4001)
    x = 0.5 * (1 - np.cos(theta))
    if naca or (isinstance(airfoil, str) and re.fullmatch(r"\s*(?:naca)?\s*\d{4,5}\s*", airfoil, re.I)):
        code = naca or airfoil
        _, slope, _ = _camber(code, x)
        name = f"NACA {re.sub(r'\D', '', str(code))}"
    else:
        name, coords = coordinates(airfoil)
        xs, yu, yl = _surfaces(coords, 800)
        camber = (yu + yl) / 2
        slope = np.interp(x, xs, np.gradient(camber, xs))
    a0_int = np.trapezoid(slope * (np.cos(theta) - 1), theta)
    alpha_l0 = -a0_int / math.pi
    a1 = 2 / math.pi * np.trapezoid(slope * np.cos(theta), theta)
    a2 = 2 / math.pi * np.trapezoid(slope * np.cos(2 * theta), theta)
    alpha = math.radians(float(alpha_deg))
    a0 = alpha - np.trapezoid(slope, theta) / math.pi
    cl = 2 * math.pi * (alpha - alpha_l0)
    return {"airfoil": name, "alpha_deg": float(alpha_deg), "cl": cl, "lift_slope_per_rad": 2 * math.pi,
            "lift_slope_per_deg": 2 * math.pi * math.pi / 180, "alpha_zero_lift_deg": math.degrees(alpha_l0),
            "cm_quarter_chord": math.pi / 4 * (a2 - a1), "aerodynamic_centre_x": 0.25,
            "fourier": {"A0": a0, "A1": a1, "A2": a2},
            "check": check("cl = π(2A0 + A1)", cl, math.pi * (2 * a0 + a1), rel_tol=1e-6, abs_tol=1e-9),
            "assumptions": "thin airfoil, small angles, inviscid, incompressible: no stall, no thickness effect"}


# --------------------------------------------------------------------------- #
# Hess-Smith panel method
# --------------------------------------------------------------------------- #

def _panel_solve(coords: np.ndarray, alpha: float) -> dict:
    nodes = coords[::-1]                                          # clockwise: lower TE -> nose -> upper TE
    x, y = nodes[:, 0], nodes[:, 1]
    n = len(nodes) - 1
    xm, ym = (x[:-1] + x[1:]) / 2, (y[:-1] + y[1:]) / 2
    dx, dy = np.diff(x), np.diff(y)
    length = np.hypot(dx, dy)
    if np.any(length <= 0):
        raise AeroError("repeated points in the coordinates")
    th = np.arctan2(dy, dx)
    rx0, ry0 = xm[:, None] - x[None, :-1], ym[:, None] - y[None, :-1]
    rx1, ry1 = xm[:, None] - x[None, 1:], ym[:, None] - y[None, 1:]
    r0, r1 = np.hypot(rx0, ry0), np.hypot(rx1, ry1)
    beta = np.arctan2(ry1 * rx0 - rx1 * ry0, rx1 * rx0 + ry1 * ry0)
    log = np.log(r1 / r0)
    np.fill_diagonal(beta, math.pi)
    np.fill_diagonal(log, 0.0)
    d = th[:, None] - th[None, :]
    sin, cos = np.sin(d), np.cos(d)
    an_src = (sin * log + cos * beta) / (2 * math.pi)
    an_vor = (cos * log - sin * beta) / (2 * math.pi)
    at_src = (sin * beta - cos * log) / (2 * math.pi)
    at_vor = (sin * log + cos * beta) / (2 * math.pi)
    matrix = np.zeros((n + 1, n + 1))
    rhs = np.zeros(n + 1)
    matrix[:n, :n] = an_src
    matrix[:n, n] = an_vor.sum(axis=1)
    rhs[:n] = -np.sin(alpha - th)
    # Kutta condition: equal and opposite tangential velocities on the two trailing-edge panels
    matrix[n, :n] = at_src[0] + at_src[-1]
    matrix[n, n] = at_vor[0].sum() + at_vor[-1].sum()
    rhs[n] = -np.cos(alpha - th[0]) - np.cos(alpha - th[-1])
    solution = np.linalg.solve(matrix, rhs)
    q, gamma = solution[:n], solution[n]
    vt = at_src @ q + gamma * at_vor.sum(axis=1) + np.cos(alpha - th)
    cp = 1 - vt ** 2
    chord = x.max() - x.min()
    cl_circulation = 2 * gamma * length.sum() / chord
    # pressure integration: force on each panel = -cp * outward normal * length (clockwise: normal (-sinθ, cosθ))
    fx = np.sum(-cp * -np.sin(th) * length) / chord
    fy = np.sum(-cp * np.cos(th) * length) / chord
    cl_pressure = fy * math.cos(alpha) - fx * math.sin(alpha)
    xr = 0.25 * chord + x.min()
    cm = np.sum(cp * length * (np.cos(th) * (xm - xr) + np.sin(th) * ym)) / chord ** 2
    return {"xm": xm, "ym": ym, "cp": cp, "cl": cl_circulation, "cl_pressure": cl_pressure, "cm": cm,
            "cd_pressure": fx * math.cos(alpha) + fy * math.sin(alpha)}


def panel(naca: str | None = None, airfoil: Any = None, alpha_deg: float = 0.0, points: int = 101) -> dict:
    name, coords = coordinates(airfoil, naca, points)
    if len(coords) > 801:
        raise AeroError("at most 800 panels")
    solved = _panel_solve(coords, math.radians(float(alpha_deg)))
    cp = solved["cp"]
    i_min = int(np.argmin(cp))
    out = {"airfoil": name, "alpha_deg": float(alpha_deg), "panels": len(coords) - 1, "cl": solved["cl"],
           "cm_quarter_chord": solved["cm"], "cp_min": float(cp[i_min]), "cp_min_at_x": float(solved["xm"][i_min]),
           "cp_max": float(cp.max()),
           "check": check("cl from the integrated surface pressures", solved["cl"], solved["cl_pressure"],
                          rel_tol=0.02, abs_tol=0.01),
           "pressure_drag_cd": solved["cd_pressure"],
           "assumptions": "inviscid, incompressible potential flow: no boundary layer, no stall, no viscous drag "
                          "(use XFOIL for viscous polars)",
           "_x": solved["xm"], "_y": solved["ym"], "_cp": cp}
    if abs(solved["cd_pressure"]) > 0.01:
        out["warning"] = "pressure drag far from zero (d'Alembert): the paneling is too coarse"
    if solved["cl"] > 2.0:
        out["warning"] = "cl above 2: a real airfoil stalls well before; inviscid result only"
    return out


# --------------------------------------------------------------------------- #
# XFOIL
# --------------------------------------------------------------------------- #

def read_polar(text: str, linear_range_deg: Sequence[float] = (-4.0, 6.0)) -> dict:
    """An XFOIL polar file (PACC output) -> header, rows and their summary."""
    header: dict[str, Any] = {}
    lines = str(text).splitlines()
    match = re.search(r"Re\s*=\s*([\d.]+)\s*e\s*([-+]?\d+)", text)
    if match:
        header["reynolds"] = float(match.group(1)) * 10 ** int(match.group(2))
    for key, pattern in (("mach", r"Mach\s*=\s*([\d.]+)"), ("ncrit", r"Ncrit\s*=\s*([\d.]+)")):
        found = re.search(pattern, text)
        if found:
            header[key] = float(found.group(1))
    name = re.search(r"Calculated polar for:\s*(.+)", text)
    if name:
        header["airfoil"] = name.group(1).strip()
    columns, rows = [], []
    for i, line in enumerate(lines):
        if re.match(r"\s*alpha\s+CL\s+CD", line):
            columns = line.split()
            for row in lines[i + 1:]:
                parts = row.split()
                if not parts or set(row.strip()) <= {"-", " "}:
                    continue
                try:
                    rows.append([float(v) for v in parts[:len(columns)]])
                except ValueError:
                    break
            break
    if not columns or not rows:
        raise AeroError("not an XFOIL polar: no 'alpha CL CD ...' table")
    data = np.asarray(rows, dtype=float)
    col = {name: data[:, i] for i, name in enumerate(columns) if i < data.shape[1]}
    return {**header, "columns": columns, "rows": len(rows), "summary": polar_summary(
        col["alpha"], col["CL"], col.get("CD"), col.get("CM"), linear_range_deg), "_columns": col}


def polar_summary(alpha, cl, cd=None, cm=None, linear_range_deg: Sequence[float] = (-4.0, 6.0)) -> dict:
    """clmax, stall angle, lift slope and zero-lift angle (fit on the linear range), drag bucket, best L/D."""
    from engine.domains.engineering.aeronautics import linear_fit

    alpha, cl = np.asarray(alpha, dtype=float), np.asarray(cl, dtype=float)
    order = np.argsort(alpha)
    alpha, cl = alpha[order], cl[order]
    out: dict[str, Any] = {"cl_max": float(cl.max()), "alpha_cl_max_deg": float(alpha[np.argmax(cl)]),
                           "cl_min": float(cl.min()), "alpha_range_deg": [float(alpha[0]), float(alpha[-1])]}
    low, high = (float(v) for v in linear_range_deg)
    linear = (alpha >= low) & (alpha <= high)
    if linear.sum() >= 3:
        line = linear_fit(alpha[linear], cl[linear])
        slope, intercept, slope_u = line["slope"], line["intercept"], line["slope_uncertainty"]
        out.update({"lift_slope_per_deg": slope, "lift_slope_uncertainty": slope_u,
                    "lift_slope_per_rad": slope * 180 / math.pi, "alpha_zero_lift_deg": -intercept / slope,
                    "linear_range_deg": [low, high], "fit_points": int(linear.sum())})
    if cd is not None:
        cd = np.asarray(cd, dtype=float)[order]
        ld = np.where(cd > 0, cl / np.where(cd > 0, cd, 1), np.nan)
        best = int(np.nanargmax(ld))
        imin = int(np.argmin(cd))
        out.update({"cd_min": float(cd[imin]), "cl_at_cd_min": float(cl[imin]), "best_L_D": float(ld[best]),
                    "alpha_best_L_D_deg": float(alpha[best]), "cl_best_L_D": float(cl[best])})
        endurance = np.where(cd > 0, np.clip(cl, 0, None) ** 1.5 / np.where(cd > 0, cd, 1), np.nan)
        out["best_cl32_cd"] = float(np.nanmax(endurance))
    if cm is not None:
        cm = np.asarray(cm, dtype=float)[order]
        out["cm_at_zero_alpha"] = float(np.interp(0.0, alpha, cm))
    return out


def xfoil_script(airfoil_file: str | None, naca_code: str | None, reynolds: float, mach: float = 0.0,
                 alpha_start: float = -4.0, alpha_end: float = 14.0, alpha_step: float = 0.5, ncrit: float = 9.0,
                 iterations: int = 200, polar_file: str = "polar.txt") -> str:
    """Standard input of an XFOIL run (graphics off) writing a viscous polar file."""
    if reynolds <= 0 or not 0 <= mach < 0.8:
        raise AeroError("XFOIL: Reynolds > 0 and Mach 0 .. 0.8")
    if alpha_step <= 0 or alpha_end <= alpha_start or (alpha_end - alpha_start) / alpha_step > 400:
        raise AeroError("XFOIL: alpha_start < alpha_end, a positive step, at most 400 angles")
    load = f"NACA {re.sub(r'\D', '', str(naca_code))}" if naca_code else f"LOAD {airfoil_file}"
    if not naca_code and not airfoil_file:
        raise AeroError("XFOIL: an airfoil file or a NACA code")
    lines = ["PLOP", "G F", "", load, "PANE", "OPER", f"VISC {reynolds:.6g}", f"MACH {mach:g}",
             f"ITER {int(iterations)}", "VPAR", f"N {ncrit:g}", "", "PACC", polar_file, "",
             f"ASEQ {alpha_start:g} {alpha_end:g} {alpha_step:g}", "PACC", "", "QUIT"]
    return "\n".join(lines) + "\n"
