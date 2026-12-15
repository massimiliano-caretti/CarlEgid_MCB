"""
Machine elements: shaft diameter (static von Mises and fatigue DE-Goodman), rolling bearing life (ISO 281 basic
rating life with the reliability factor a1), spur / helical gear geometry (ISO 21771 / ISO 53 basic rack), Lewis
bending and Hertz contact stress, gear trains and planetary sets (Willis), ISO metric bolts (ISO 898-1 property
classes, tightening torque, joint load factor), helical compression springs (Wahl), parallel keys, belts (capstan),
roller chains, disc clutches / brakes, fillet welds (EN 1993-1-8 directional / simplified methods) and weld groups.

Methods: Shigley's Mechanical Engineering Design (shafts, springs, Lewis form factors, bolted joints), ISO 281:2007
(bearings), EN 1993-1-8 (welds). Inputs through units.q; outputs with the unit in the key.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from engine.core.checks import unverified_check
from engine.domains.engineering.mechanics.units import q


class ElementError(ValueError):
    pass


def _mpa(value: Any, name: str) -> float:
    return q(value, "stress", name) / 1e6


# --------------------------------------------------------------------------- #
# Shafts
# --------------------------------------------------------------------------- #

def shaft_diameter(safety_factor: float, M: Any = 0, T: Any = 0, Ma: Any = None, Mm: Any = 0, Ta: Any = 0,
                   Tm: Any = None, yield_strength: Any = None, Se: Any = None, uts: Any = None, Kf: float = 1.0,
                   Kfs: float = 1.0) -> dict:
    """
    Static: d = (32 n/(π Sy) · √(M² + 3/4 T²))^(1/3) (von Mises). Fatigue (DE-Goodman, Shigley eq. 7-8): rotating
    shaft with alternating bending Ma (default M) and steady torque Tm (default T).
    """
    n = float(safety_factor)
    out: dict[str, Any] = {}
    m_static, t_static = q(M, "torque", "M"), q(T, "torque", "T")
    if yield_strength is not None:
        sy = q(yield_strength, "stress", "yield_strength")
        d = (32 * n / (math.pi * sy) * math.sqrt(m_static ** 2 + 0.75 * t_static ** 2)) ** (1 / 3)
        out["static_d_mm"] = d * 1e3
        sigma, tau = 32 * m_static / (math.pi * d ** 3), 16 * t_static / (math.pi * d ** 3)
        # The safety factor recomputed at that diameter only inverts the same formula: not a verification
        out["static_check"] = {**unverified_check("von Mises closed form solved for d; no second method"),
                               "n": sy / math.sqrt(sigma ** 2 + 3 * tau ** 2)}
    if Se is not None and uts is not None:
        se, sut = q(Se, "stress", "Se"), q(uts, "stress", "uts")
        ma = q(Ma, "torque", "Ma") if Ma is not None else m_static
        mm_ = q(Mm, "torque", "Mm")
        ta = q(Ta, "torque", "Ta")
        tm = q(Tm, "torque", "Tm") if Tm is not None else t_static
        a_term = math.sqrt(4 * (Kf * ma) ** 2 + 3 * (Kfs * ta) ** 2)
        b_term = math.sqrt(4 * (Kf * mm_) ** 2 + 3 * (Kfs * tm) ** 2)
        d = (16 * n / math.pi * (a_term / se + b_term / sut)) ** (1 / 3)
        out["fatigue_d_mm"] = d * 1e3
        back = 1 / (16 / (math.pi * d ** 3) * (a_term / se + b_term / sut))
        out["fatigue_check"] = {**unverified_check("DE-Goodman closed form solved for d; no second method"),
                                "n": back}
        out["note"] = ("Kf / Kfs at the critical section (shoulder, keyway, groove) must come from the real "
                       "geometry; check the first-cycle yield and the deflections / critical speed too")
    if not out:
        raise ElementError("give yield_strength (static) and/or Se + uts (fatigue)")
    return out


# --------------------------------------------------------------------------- #
# Rolling bearings (ISO 281)
# --------------------------------------------------------------------------- #

A1 = {90: 1.0, 95: 0.64, 96: 0.55, 97: 0.47, 98: 0.37, 99: 0.25, 99.2: 0.22, 99.4: 0.19, 99.6: 0.16, 99.8: 0.12,
      99.9: 0.093, 99.92: 0.077, 99.94: 0.063, 99.95: 0.057}


def bearing_life(C: Any, P: Any = None, speed: Any = None, kind: str = "ball", reliability: float = 90,
                 Fr: Any = None, Fa: Any = None, X: float = 1.0, Y: float = 0.0, aiso: float = 1.0,
                 required_hours: float | None = None) -> dict:
    """L10 = (C/P)^p million revolutions (p = 3 ball, 10/3 roller), Lnm = a1·aISO·L10, hours at the speed."""
    c = q(C, "force", "C")
    if P is not None:
        p_load = q(P, "force", "P")
    elif Fr is not None:
        p_load = float(X) * q(Fr, "force", "Fr") + float(Y) * q(Fa or 0, "force", "Fa")
    else:
        raise ElementError("give P, or Fr (and Fa with the catalogue X, Y)")
    if p_load <= 0:
        raise ElementError("the equivalent load must be positive")
    exponent = 3.0 if kind == "ball" else 10 / 3
    a1 = A1.get(float(reliability))
    if a1 is None:
        raise ElementError(f"reliability: one of {', '.join(map(str, A1))} %")
    l10 = (c / p_load) ** exponent
    out: dict[str, Any] = {"P_kN": p_load / 1e3, "exponent": exponent, "L10_million_rev": l10, "a1": a1,
                           "aISO": float(aiso), "Lnm_million_rev": a1 * float(aiso) * l10,
                           "source": "ISO 281:2007 basic / modified rating life"}
    if speed is not None:
        omega = q(speed, "angular_velocity", "speed")
        rpm = omega * 60 / (2 * math.pi)
        out["L10h_hours"] = l10 * 1e6 / (60 * rpm)
        out["Lnmh_hours"] = out["L10h_hours"] * a1 * float(aiso)
        if required_hours:
            needed = p_load * (float(required_hours) * 60 * rpm / 1e6 / (a1 * float(aiso))) ** (1 / exponent)
            out["required_C_kN"] = needed / 1e3
    if c / p_load < 1:
        out["warning"] = "P exceeds C: life below one million revolutions; check the static load rating C0 too"
    return out


# --------------------------------------------------------------------------- #
# Gears
# --------------------------------------------------------------------------- #

LEWIS_Y = [(12, 0.245), (13, 0.261), (14, 0.277), (15, 0.290), (16, 0.296), (17, 0.303), (18, 0.309), (19, 0.314),
           (20, 0.322), (21, 0.328), (22, 0.331), (24, 0.337), (26, 0.346), (28, 0.353), (30, 0.359), (34, 0.371),
           (38, 0.384), (43, 0.397), (50, 0.409), (60, 0.422), (75, 0.435), (100, 0.447), (150, 0.460),
           (300, 0.472), (400, 0.480), (10_000, 0.485)]


def lewis_y(teeth: float) -> float:
    """Lewis form factor, 20° full-depth teeth (Shigley table 14-2), linear interpolation."""
    if teeth < 12:
        raise ElementError("Lewis factors start at 12 teeth")
    zs, ys = zip(*LEWIS_Y)
    return float(np.interp(teeth, zs, ys))


def gear_pair(module: Any, z1: int, z2: int, pressure_angle: float = 20.0, helix_angle: float = 0.0,
              face_width: Any = None, torque: Any = None, speed: Any = None, E: Any = "210 GPa", nu: float = 0.3,
              profile_shift: Sequence[float] = (0.0, 0.0), velocity_factor: str = "hobbed", power: Any = None) -> dict:
    """Spur / helical pair geometry (standard addendum 1 m, dedendum 1.25 m), contact ratio, forces and stresses.
    power (with speed, instead of torque): the pinion's torque is power / angular speed."""
    if power is not None and torque is None:
        if speed is None:
            raise ElementError("power needs the pinion's speed (e.g. \"1450 rpm\") to give the torque")
        torque = q(power, "power", "power") / q(speed, "angular_velocity", "speed")
    mn = q(module, "length", "module") * 1e3                      # mm
    z1, z2 = int(z1), int(z2)
    if min(z1, z2) < 5:
        raise ElementError("too few teeth")
    beta = math.radians(float(helix_angle))
    alpha_n = math.radians(float(pressure_angle))
    mt = mn / math.cos(beta)
    alpha_t = math.atan(math.tan(alpha_n) / math.cos(beta))
    x1, x2 = (float(profile_shift[0]), float(profile_shift[1])) if profile_shift else (0.0, 0.0)
    d1, d2 = mt * z1, mt * z2
    da1, da2 = d1 + 2 * mn * (1 + x1), d2 + 2 * mn * (1 + x2)
    df1, df2 = d1 - 2 * mn * (1.25 - x1), d2 - 2 * mn * (1.25 - x2)
    db1, db2 = d1 * math.cos(alpha_t), d2 * math.cos(alpha_t)
    a = (d1 + d2) / 2
    if x1 or x2:
        inv = math.tan(alpha_t) - alpha_t + 2 * (x1 + x2) * math.tan(alpha_n) / (z1 + z2)
        alpha_w = _inverse_involute(inv)
        a = a * math.cos(alpha_t) / math.cos(alpha_w)
    else:
        alpha_w = alpha_t
    eps_alpha = (math.sqrt((da1 / 2) ** 2 - (db1 / 2) ** 2) + math.sqrt((da2 / 2) ** 2 - (db2 / 2) ** 2)
                 - a * math.sin(alpha_w)) / (math.pi * mt * math.cos(alpha_t))
    z_min = 2 / math.sin(alpha_n) ** 2 * math.cos(beta) ** 3
    out: dict[str, Any] = {
        "ratio": z2 / z1, "transverse_module_mm": mt, "pitch_diameters_mm": [d1, d2],
        "tip_diameters_mm": [da1, da2], "root_diameters_mm": [df1, df2], "base_diameters_mm": [db1, db2],
        "centre_distance_mm": a, "circular_pitch_mm": math.pi * mn, "transverse_contact_ratio": eps_alpha,
        "min_teeth_no_undercut": z_min,
        "check": _gear_check(a, alpha_w, alpha_t, alpha_n, db1, db2, x1 + x2, z1 + z2)}
    warnings = []
    if min(z1, z2) < z_min and not (x1 or x2):
        warnings.append(f"undercut: fewer than {z_min:.1f} teeth without profile shift")
    if eps_alpha < 1.2:
        warnings.append("contact ratio below 1.2: rough running")
    if helix_angle:
        out["overlap_ratio"] = (q(face_width, "length", "face_width") * 1e3 * math.sin(beta) / (math.pi * mn)
                                if face_width is not None else None)
    if torque is not None:
        t = q(torque, "torque", "torque")
        ft = 2 * t / (d1 / 1e3)
        out["tangential_force_N"] = ft
        out["radial_force_N"] = ft * math.tan(alpha_t)
        out["axial_force_N"] = ft * math.tan(beta)
        if speed is not None:
            omega = q(speed, "angular_velocity", "speed")
            v = omega * d1 / 2e3
            out["pitch_line_velocity_m_s"] = v
            out["power_kW"] = t * omega / 1e3
            kv = {"cast": (3.05 + v) / 3.05, "cut": (6.1 + v) / 6.1, "hobbed": (3.56 + math.sqrt(v)) / 3.56,
                  "ground": math.sqrt((5.56 + math.sqrt(v)) / 5.56)}.get(velocity_factor)
            if kv is None:
                raise ElementError("velocity_factor: cast, cut, hobbed, ground")
            out["Kv"] = kv
        else:
            kv = 1.0
        if face_width is not None:
            b = q(face_width, "length", "face_width") * 1e3
            y = lewis_y(z1 / math.cos(beta) ** 3)
            out["lewis_Y_pinion"] = y
            out["lewis_bending_MPa"] = kv * ft / (b * mn * y)
            e = q(E, "stress", "E")
            r1 = d1 / 2 * math.sin(alpha_t) / math.cos(beta) ** 2 / 1e3
            r2 = d2 / 2 * math.sin(alpha_t) / math.cos(beta) ** 2 / 1e3
            cp = math.sqrt(1 / (math.pi * 2 * (1 - nu ** 2) / e))
            out["hertz_contact_MPa"] = cp * math.sqrt(kv * ft / (b / 1e3 * math.cos(alpha_t)) * (1 / r1 + 1 / r2)) / 1e6
            out["note"] = ("Lewis / Hertz are first-sizing stresses (Shigley 14-1); a rating to ISO 6336 or AGMA "
                           "2001 adds load distribution, life and reliability factors")
    if warnings:
        out["warnings"] = warnings
    return out


def _gear_check(a: float, alpha_w: float, alpha_t: float, alpha_n: float, db1: float, db2: float,
                shift: float, teeth: int) -> dict:
    """The base circles fit the centre distance (a·cos αw = (db1 + db2)/2) and the working pressure angle solves the
    involute equation of the profile shift (checks the iterative inverse involute)."""
    involute = math.tan(alpha_w) - alpha_w
    target = math.tan(alpha_t) - alpha_t + 2 * shift * math.tan(alpha_n) / teeth
    base = abs(a * math.cos(alpha_w) - (db1 + db2) / 2)
    return {"method": "base circles vs centre distance, involute equation of the working pressure angle",
            "working_pressure_angle_deg": math.degrees(alpha_w),
            "agrees": bool(base < 1e-9 * a and abs(involute - target) < 1e-12)}


def _inverse_involute(value: float) -> float:
    angle = (3 * value) ** (1 / 3)
    for _ in range(50):
        angle -= (math.tan(angle) - angle - value) / (math.tan(angle) ** 2)
    return angle


def gear_train(stages: Sequence[Sequence[int]], input_speed: Any = None, input_torque: Any = None,
               efficiency: float = 1.0) -> dict:
    """Stages [[z_driver, z_driven], ...] in series: total ratio, direction, output speed / torque."""
    if not stages:
        raise ElementError("give the stages [[z_driver, z_driven], ...]")
    ratio = 1.0
    sign = 1
    for stage in stages:
        driver, driven = float(stage[0]), float(stage[1])
        ratio *= driven / driver
        internal = len(stage) > 2 and str(stage[2]).lower() in ("internal", "ring")
        sign *= 1 if internal else -1
    eta = float(efficiency) ** len(stages)
    out: dict[str, Any] = {"ratio": ratio, "output_direction": "same as input" if sign > 0 else "opposite to input",
                           "overall_efficiency": eta}
    if input_speed is not None:
        omega = q(input_speed, "angular_velocity", "input_speed")
        out["output_rpm"] = omega / ratio * 60 / (2 * math.pi)
    if input_torque is not None:
        out["output_torque_Nm"] = q(input_torque, "torque", "input_torque") * ratio * eta
    return out


def planetary(z_sun: int, z_ring: int, sun: Any = None, ring: Any = None, carrier: Any = None) -> dict:
    """Willis: (n_sun - n_carrier)/(n_ring - n_carrier) = -z_ring/z_sun. Give two speeds (rpm), get the third."""
    zs, zr = float(z_sun), float(z_ring)
    if (zr - zs) % 2:
        raise ElementError("z_ring - z_sun must be even (planets of equal teeth)")
    speeds = {k: (q(v, "angular_velocity", k) * 60 / (2 * math.pi) if v is not None else None)
              for k, v in (("sun", sun), ("ring", ring), ("carrier", carrier))}
    unknown = [k for k, v in speeds.items() if v is None]
    if len(unknown) != 1:
        raise ElementError("give exactly two of sun, ring, carrier speeds (0 for a fixed member)")
    k = -zr / zs
    ns, nr, nc = speeds["sun"], speeds["ring"], speeds["carrier"]
    if unknown[0] == "sun":
        ns = k * (nr - nc) + nc
    elif unknown[0] == "ring":
        nr = (ns - nc) / k + nc
    else:
        nc = (ns - k * nr) / (1 - k)
    out = {"sun_rpm": ns, "ring_rpm": nr, "carrier_rpm": nc, "z_planet": (zr - zs) / 2,
           "check": {"method": "Willis equation residual", "agrees": abs((ns - nc) - k * (nr - nc)) < 1e-9 * max(
               1, abs(ns), abs(nr), abs(nc))}}
    if nr == 0 and nc:
        out["ratio_sun_to_carrier"] = ns / nc
    return out


# --------------------------------------------------------------------------- #
# Bolts (ISO metric, ISO 898-1)
# --------------------------------------------------------------------------- #

COARSE_PITCH = {3: 0.5, 4: 0.7, 5: 0.8, 6: 1.0, 8: 1.25, 10: 1.5, 12: 1.75, 14: 2.0, 16: 2.0, 18: 2.5, 20: 2.5,
                22: 2.5, 24: 3.0, 27: 3.0, 30: 3.5, 33: 3.5, 36: 4.0}
# class: (Rm, Rp0.2 / ReL, proof stress Sp) MPa — 8.8 above M16 in PROPERTY_88_LARGE
PROPERTY = {"4.6": (400, 240, 225), "4.8": (420, 340, 310), "5.6": (500, 300, 280), "5.8": (520, 420, 380),
            "6.8": (600, 480, 440), "8.8": (800, 640, 580), "9.8": (900, 720, 650), "10.9": (1040, 940, 830),
            "12.9": (1220, 1100, 970)}
PROPERTY_88_LARGE = (830, 660, 600)


def bolt(size: Any, property_class: str = "8.8", pitch: Any = None, preload_fraction: float = 0.75,
         nut_factor: float = 0.2, external_load: Any = None, joint_stiffness_ratio: float | None = None,
         shear: Any = None, shear_planes: int = 1, bolts: int = 1) -> dict:
    """ISO metric bolt: stress area, strengths, preload, tightening torque T = K·F·d, joint load factor."""
    thread = str(size).upper().replace(" ", "").lstrip("M").split("X")
    try:
        d = float(thread[0])
        written = float(thread[1]) if len(thread) > 1 and thread[1] else None       # "M10x1.25": a fine pitch
    except ValueError:
        raise ElementError(f"cannot read the thread {size!r} (e.g. M12 or M10x1.25)") from None
    if pitch is not None:
        p = q(pitch, "length", "pitch") * 1e3
    elif written is not None:
        p = written
    else:
        p = COARSE_PITCH.get(int(d)) if d == int(d) else None
    if p is None:
        raise ElementError(f"M{d:g}: give the pitch (coarse pitches known for M3-M36)")
    cls = str(property_class)
    if cls not in PROPERTY:
        raise ElementError(f"property class {cls!r}: {', '.join(PROPERTY)}")
    rm, ry, sp = PROPERTY_88_LARGE if cls == "8.8" and d > 16 else PROPERTY[cls]
    a_s = math.pi / 4 * (d - 0.9382 * p) ** 2
    preload = float(preload_fraction) * sp * a_s
    out: dict[str, Any] = {"thread": f"M{d:g}x{p:g}", "stress_area_mm2": a_s, "Rm_MPa": rm, "Rp_MPa": ry,
                           "proof_stress_MPa": sp, "proof_load_kN": sp * a_s / 1e3, "preload_kN": preload / 1e3,
                           "tightening_torque_Nm": float(nut_factor) * preload * d / 1e3, "nut_factor_K": nut_factor,
                           "source": "ISO 898-1 property classes, ISO 724 basic dimensions",
                           # π/4·((d2+d3)/2)² is π/4·(d - 0.9382p)² written another way: not a verification
                           "check": unverified_check("ISO 898-1 stress area formula; no second method")}
    if external_load is not None:
        pe = q(external_load, "force", "external_load") / max(1, int(bolts))
        c = float(joint_stiffness_ratio) if joint_stiffness_ratio is not None else 0.2
        out["joint"] = {"C": c, "bolt_load_kN": (preload + c * pe) / 1e3,
                        "load_factor_n": (sp * a_s - preload) / (c * pe) if pe > 0 else None,
                        "separation_factor_n0": preload / (pe * (1 - c)) if pe > 0 else None,
                        "note": "C = kb/(kb+km) (default 0.2 when not given: compute it from the joint stiffness)"}
    if shear is not None:
        v = q(shear, "force", "shear") / max(1, int(bolts)) / max(1, int(shear_planes))
        out["shear_stress_on_stress_area_MPa"] = v / a_s
        out["shear_stress_on_shank_MPa"] = v / (math.pi * d * d / 4)
    return out


# --------------------------------------------------------------------------- #
# Springs
# --------------------------------------------------------------------------- #

SPRING_WIRE = {"music_wire": (2211, 0.145), "oil_tempered": (1855, 0.187), "hard_drawn": (1783, 0.190),
               "chrome_vanadium": (2005, 0.168), "chrome_silicon": (1974, 0.108), "stainless_302": (1867, 0.146)}


def spring(d: Any, D: Any, active_coils: float, G: Any = "79.3 GPa", force: Any = None, free_length: Any = None,
           material: str = "music_wire", end: str = "squared_ground", allowable_fraction: float = 0.45,
           density: Any = "7850 kg/m3") -> dict:
    """Helical compression spring: rate, Wahl stress, solid length, surge frequency, buckling hint."""
    wire, mean = q(d, "length", "d"), q(D, "length", "D")
    na = float(active_coils)
    g = q(G, "stress", "G")
    c = mean / wire
    if c < 3:
        raise ElementError("spring index D/d below 3: not manufacturable")
    rate = g * wire ** 4 / (8 * mean ** 3 * na)
    kw = (4 * c - 1) / (4 * c - 4) + 0.615 / c
    kb = (4 * c + 2) / (4 * c - 3)
    total = {"plain": na, "plain_ground": na + 1, "squared": na + 2, "squared_ground": na + 2}.get(end)
    if total is None:
        raise ElementError("end: plain, plain_ground, squared, squared_ground")
    solid = wire * (total + (0 if end in ("squared_ground", "plain_ground") else 1))
    out: dict[str, Any] = {"index_C": c, "rate_N_mm": rate / 1e3, "wahl_factor": kw, "bergstrasser_factor": kb,
                           "total_coils": total, "solid_length_mm": solid * 1e3}
    a_coef, m_exp = SPRING_WIRE.get(material, (None, None))
    if a_coef:
        sut = a_coef / (wire * 1e3) ** m_exp
        out["wire_Sut_MPa"] = sut
        out["allowable_tau_MPa"] = float(allowable_fraction) * sut
    if force is not None:
        f = q(force, "force", "force")
        tau = kb * 8 * f * mean / (math.pi * wire ** 3)
        out["tau_MPa"] = tau / 1e6
        out["deflection_mm"] = f / rate * 1e3
        if a_coef:
            out["safety_factor"] = out["allowable_tau_MPa"] / out["tau_MPa"]
    rho = q(density, "density", "density")
    mass = math.pi ** 2 * wire ** 2 * mean * na * rho / 4
    out["surge_frequency_Hz"] = 0.5 * math.sqrt(rate / mass)
    if free_length is not None:
        l0 = q(free_length, "length", "free_length")
        out["slenderness_L0_D"] = l0 / mean
        out["force_at_solid_N"] = rate * (l0 - solid)
        out["tau_at_solid_MPa"] = kb * 8 * rate * (l0 - solid) * mean / (math.pi * wire ** 3) / 1e6
        if l0 / mean > 2.63:
            out["buckling_warning"] = "L0/D above 2.63 (fixed-fixed ends limit 5.26 / 2): guide the spring"
    if force is not None:
        # check: Castigliano on the wire (torsion energy of the length π·D·Na) gives the same deflection
        f = q(force, "force", "force")
        polar = math.pi * wire ** 4 / 32
        castigliano = f * (mean / 2) ** 2 * math.pi * mean * na / (g * polar)
        out["check"] = {"method": "deflection by Castigliano (torsion energy of the wire)",
                        "deflection_mm": castigliano * 1e3, "agrees": abs(castigliano - f / rate) < 1e-9 * castigliano}
    return out


# --------------------------------------------------------------------------- #
# Keys, belts, chains, clutches
# --------------------------------------------------------------------------- #

def parallel_key(torque: Any, d: Any, b: Any, h: Any, length: Any, t1: Any = None, allowable_shear: Any = None,
                 allowable_pressure: Any = None) -> dict:
    """Parallel key (DIN 6885 / UNI 6604): shear on b·l, bearing pressure on the hub side (h - t1)·l."""
    t = q(torque, "torque", "torque")
    dm = q(d, "length", "d")
    bm, hm, lm = q(b, "length", "b"), q(h, "length", "h"), q(length, "length", "length")
    depth = hm - q(t1, "length", "t1") if t1 is not None else hm / 2
    force = 2 * t / dm
    out = {"force_kN": force / 1e3, "shear_MPa": force / (bm * lm) / 1e6, "pressure_MPa": force / (depth * lm) / 1e6,
           "bearing_depth_mm": depth * 1e3}
    if allowable_shear is not None:
        out["safety_shear"] = _mpa(allowable_shear, "allowable_shear") / out["shear_MPa"]
    if allowable_pressure is not None:
        out["safety_pressure"] = _mpa(allowable_pressure, "allowable_pressure") / out["pressure_MPa"]
        out["min_length_mm"] = 2 * t / dm / (depth * q(allowable_pressure, "stress", "allowable_pressure")) * 1e3
    return out


def belt(D: Any, d: Any, centre_distance: Any, friction: float = 0.3, groove_angle: float | None = None,
         speed: Any = None, power: Any = None, mass_per_length: Any = 0, max_tension: Any = None) -> dict:
    """Open belt: length, wrap angles, capstan ratio (V-belt μ' = μ/sin(β/2)), tensions for a power."""
    big, small = q(D, "length", "D"), q(d, "length", "d")
    c = q(centre_distance, "length", "centre_distance")
    if big < small:
        big, small = small, big
    if c <= (big - small) / 2:
        raise ElementError("the centre distance is too short for these pulleys")
    length = 2 * c + math.pi * (big + small) / 2 + (big - small) ** 2 / (4 * c)
    phi = math.asin((big - small) / (2 * c))
    wrap_small = math.pi - 2 * phi
    mu = float(friction) / math.sin(math.radians(groove_angle) / 2) if groove_angle else float(friction)
    ratio = math.exp(mu * wrap_small)
    exact = 2 * math.sqrt(c * c - ((big - small) / 2) ** 2) + wrap_small * small / 2 + (math.pi + 2 * phi) * big / 2
    out: dict[str, Any] = {"belt_length_mm": exact * 1e3, "approximate_length_mm": length * 1e3,
                           "wrap_small_deg": math.degrees(wrap_small), "wrap_large_deg": 360 - math.degrees(wrap_small),
                           "effective_friction": mu, "tension_ratio_F1_F2": ratio,
                           "check": {"method": "exact belt length vs the usual approximation",
                                     "agrees": abs(length - exact) < 0.01 * exact}}
    if speed is not None:
        omega = q(speed, "angular_velocity", "speed")
        v = omega * small / 2
        out["belt_speed_m_s"] = v
        if power is not None:
            p = q(power, "power", "power")
            diff = p / v
            mass = q(mass_per_length or 0, "linear_density", "mass_per_length")
            fc = mass * v * v
            f2 = diff / (ratio - 1)
            out.update({"effective_pull_N": diff, "F1_N": f2 * ratio + fc, "F2_N": f2 + fc, "centrifugal_N": fc,
                        "shaft_load_N": math.sqrt((f2 * ratio) ** 2 + f2 ** 2 + 2 * f2 * ratio * f2 *
                                                  math.cos(2 * phi))})
            if max_tension is not None and out["F1_N"] > q(max_tension, "force", "max_tension"):
                out["warning"] = "the tight-side tension exceeds the belt's allowable tension"
    return out


def chain(pitch: Any, z1: int, z2: int, centre_distance: Any, speed: Any = None) -> dict:
    """Roller chain: length in pitches (rounded up to even), real centre distance, chain speed, polygon effect."""
    p = q(pitch, "length", "pitch")
    c = q(centre_distance, "length", "centre_distance")
    n1, n2 = int(z1), int(z2)
    links = 2 * c / p + (n1 + n2) / 2 + (n2 - n1) ** 2 / (4 * math.pi ** 2 * c / p)
    even = math.ceil(links / 2) * 2
    a_term = (n1 + n2) / 2 - even
    real_c = p / 4 * (-a_term + math.sqrt(a_term ** 2 - 8 * ((n2 - n1) / (2 * math.pi)) ** 2))
    out: dict[str, Any] = {"links_exact": links, "links": even, "centre_distance_mm": real_c * 1e3,
                           "ratio": n2 / n1, "sprocket_pitch_diameters_mm": [p / math.sin(math.pi / n1) * 1e3,
                                                                             p / math.sin(math.pi / n2) * 1e3],
                           "chordal_speed_variation_percent": (1 - math.cos(math.pi / n1)) * 100}
    if speed is not None:
        out["chain_speed_m_s"] = q(speed, "angular_velocity", "speed") / (2 * math.pi) * n1 * p
    if n1 < 17:
        out["warning"] = "fewer than 17 teeth on the small sprocket: rough running and wear"
    return out


def disc_clutch(r_outer: Any, r_inner: Any, friction: float, surfaces: int = 2, force: Any = None,
                pressure_max: Any = None) -> dict:
    """Disc clutch / brake: torque with uniform wear (worn, conservative) and uniform pressure (new)."""
    ro, ri = q(r_outer, "length", "r_outer"), q(r_inner, "length", "r_inner")
    if ri >= ro:
        raise ElementError("r_inner must be smaller than r_outer")
    n = int(surfaces)
    out: dict[str, Any] = {}
    if force is not None:
        f = q(force, "force", "force")
        out["torque_uniform_wear_Nm"] = friction * f * (ro + ri) / 2 * n
        out["torque_uniform_pressure_Nm"] = friction * f * 2 / 3 * (ro ** 3 - ri ** 3) / (ro ** 2 - ri ** 2) * n
        out["max_pressure_uniform_wear_MPa"] = f / (2 * math.pi * ri * (ro - ri)) / 1e6
    if pressure_max is not None:
        pa = q(pressure_max, "stress", "pressure_max")
        f = 2 * math.pi * pa * ri * (ro - ri)
        out["force_at_max_pressure_kN"] = f / 1e3
        out["torque_at_max_pressure_Nm"] = math.pi * friction * pa * ri * (ro ** 2 - ri ** 2) * n
        out["optimum_ri_for_max_torque_mm"] = ro / math.sqrt(3) * 1e3
    if not out:
        raise ElementError("give force or pressure_max")
    return out


# --------------------------------------------------------------------------- #
# Welds (EN 1993-1-8)
# --------------------------------------------------------------------------- #

BETA_W = {"S235": 0.80, "S275": 0.85, "S355": 0.90, "S420": 1.00, "S460": 1.00}
FU = {"S235": 360, "S275": 430, "S355": 490, "S420": 520, "S460": 540}


def fillet_weld(throat: Any, length: Any = None, steel: str = "S235", force: Any = None, sigma_perp: Any = None,
                tau_perp: Any = None, tau_par: Any = None, gamma_m2: float = 1.25, fu: Any = None) -> dict:
    """Fillet weld: simplified method (Fw,Rd = fu/(√3 βw γM2)·a per length) and directional method stresses."""
    a = q(throat, "length", "throat") * 1e3
    grade = steel.upper()[:4]
    beta = BETA_W.get(grade)
    if beta is None:
        raise ElementError(f"steel {steel!r}: {', '.join(BETA_W)}")
    f_u = _mpa(fu, "fu") if fu is not None else FU[grade]
    fvw = f_u / (math.sqrt(3) * beta * gamma_m2)
    out: dict[str, Any] = {"throat_mm": a, "beta_w": beta, "fu_MPa": f_u, "gamma_M2": gamma_m2,
                           "fvw_d_MPa": fvw, "Fw_Rd_N_per_mm": fvw * a, "source": "EN 1993-1-8 §4.5.3"}
    if length is not None:
        span = q(length, "length", "length") * 1e3
        out["Fw_Rd_kN"] = fvw * a * span / 1e3
        if force is not None:
            f = q(force, "force", "force")
            out["utilisation_simplified"] = f / (fvw * a * span)
    if any(v is not None for v in (sigma_perp, tau_perp, tau_par)):
        sp = _mpa(sigma_perp or 0, "sigma_perp")
        tp = _mpa(tau_perp or 0, "tau_perp")
        tl = _mpa(tau_par or 0, "tau_par")
        equivalent = math.sqrt(sp ** 2 + 3 * (tp ** 2 + tl ** 2))
        limit1 = f_u / (beta * gamma_m2)
        limit2 = 0.9 * f_u / gamma_m2
        out["directional"] = {"equivalent_MPa": equivalent, "limit_MPa": limit1,
                              "utilisation": max(equivalent / limit1, abs(sp) / limit2),
                              "sigma_perp_limit_MPa": limit2}
    return out


def weld_group(segments: Sequence[dict], throat: Any, Fx: Any = 0, Fy: Any = 0, M: Any = 0,
               at: Sequence[Any] = (0, 0)) -> dict:
    """
    Elastic method for a group of straight fillet welds [{start: [x, y], end: [x, y]}] (mm strings or m) loaded by
    Fx, Fy applied at `at` and a moment M: the shear stress at every weld end (resultant on the throat).
    """
    a = q(throat, "length", "throat")
    lines = []
    for seg in segments:
        (x0, y0), (x1, y1) = seg["start"], seg["end"]
        p0 = np.array([q(x0, "length", "x"), q(y0, "length", "y")])
        p1 = np.array([q(x1, "length", "x"), q(y1, "length", "y")])
        lines.append((p0, p1, float(np.linalg.norm(p1 - p0))))
    total = sum(length for *_, length in lines)
    if total <= 0:
        raise ElementError("no weld length")
    area = a * total
    centroid = sum(((p0 + p1) / 2 * length for p0, p1, length in lines), np.zeros(2)) / total
    polar = sum(a * length * (length ** 2 / 12 + float(np.sum(((p0 + p1) / 2 - centroid) ** 2)))
                for p0, p1, length in lines)
    fx, fy = q(Fx, "force", "Fx"), q(Fy, "force", "Fy")
    point = np.array([q(at[0], "length", "at x"), q(at[1], "length", "at y")])
    moment = q(M, "torque", "M") + (point[0] - centroid[0]) * fy - (point[1] - centroid[1]) * fx
    worst, rows = 0.0, []
    for p0, p1, _ in lines:
        for p in (p0, p1):
            r = p - centroid
            tx = fx / area - moment * r[1] / polar
            ty = fy / area + moment * r[0] / polar
            tau = math.hypot(tx, ty)
            rows.append({"point_mm": (p * 1e3).tolist(), "tau_MPa": tau / 1e6})
            worst = max(worst, tau)
    return {"throat_area_mm2": area * 1e6, "centroid_mm": (centroid * 1e3).tolist(), "polar_moment_mm4": polar * 1e12,
            "moment_about_centroid_Nm": moment, "points": rows, "tau_max_MPa": worst / 1e6,
            "note": "elastic (vector) method; compare tau_max with fvw,d of fillet_weld"}
