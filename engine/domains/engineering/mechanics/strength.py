"""
Strength of materials: stress states (principal stresses, Mohr's circle, von Mises / Tresca, brittle criteria),
axial / torsion / bending / combined loads on round shafts, fatigue (Marin factors, notch sensitivity, Goodman /
Gerber / Soderberg / ASME-elliptic / Langer, Basquin S-N life, Miner's rule), stress concentration closed forms,
thin and thick-walled cylinders (Lamé), shrink fits and Hertz contact.

Methods and coefficients: Shigley's Mechanical Engineering Design (Budynas, Nisbett) for the fatigue factors and the
notch sensitivity (Neuber constant), Roark's Formulas for Stress and Strain for the closed-form stress
concentrations and the Hertz formulas. Every function returns SI-derived engineering units in the key names
(MPa, mm, N·m) and a "check" where an independent computation exists.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from engine.core.checks import unverified_check
from engine.domains.engineering.mechanics.units import q, q_opt

FATIGUE_SOURCE = "Shigley's Mechanical Engineering Design, 10th ed., ch. 6 (Marin factors, Neuber constant)"
SURFACE = {"ground": (1.58, -0.085), "machined": (4.51, -0.265), "cold_drawn": (4.51, -0.265),
           "hot_rolled": (57.7, -0.718), "as_forged": (272.0, -0.995)}
LOADING = {"bending": 1.0, "axial": 0.85, "torsion": 0.59}
RELIABILITY = {50: 1.0, 90: 0.897, 95: 0.868, 99: 0.814, 99.9: 0.753, 99.99: 0.702, 99.999: 0.659,
               99.9999: 0.620}


class StrengthError(ValueError):
    pass


def _mpa(value: Any, name: str) -> float:
    return q(value, "stress", name) / 1e6


def stress_state(sx: Any = 0, sy: Any = 0, sz: Any = 0, txy: Any = 0, tyz: Any = 0, txz: Any = 0,
                 yield_strength: Any = None, uts_tension: Any = None, uts_compression: Any = None) -> dict:
    """Principal stresses (eigenvalues of the stress tensor), max shear, von Mises, Tresca, safety factors."""
    s = np.array([[_mpa(sx, "sx"), _mpa(txy, "txy"), _mpa(txz, "txz")],
                  [_mpa(txy, "txy"), _mpa(sy, "sy"), _mpa(tyz, "tyz")],
                  [_mpa(txz, "txz"), _mpa(tyz, "tyz"), _mpa(sz, "sz")]])
    p = sorted(np.linalg.eigvalsh(s).tolist(), reverse=True)
    vm = math.sqrt(((p[0] - p[1]) ** 2 + (p[1] - p[2]) ** 2 + (p[2] - p[0]) ** 2) / 2)
    tresca = p[0] - p[2]
    out: dict[str, Any] = {"principal_MPa": p, "tau_max_MPa": tresca / 2, "von_mises_MPa": vm,
                           "tresca_equivalent_MPa": tresca}
    a, b, t = s[0, 0], s[1, 1], s[0, 1]
    if s[0, 2] == s[1, 2] == s[2, 2] == 0:                     # plane stress: Mohr's circle and the closed form
        centre, radius = (a + b) / 2, math.hypot((a - b) / 2, t)
        out["mohr_circle"] = {"centre_MPa": centre, "radius_MPa": radius,
                              "principal_angle_deg": math.degrees(0.5 * math.atan2(2 * t, a - b))}
        closed = sorted([centre + radius, centre - radius, 0.0], reverse=True)
        vm_closed = math.sqrt(a * a - a * b + b * b + 3 * t * t)
        out["check"] = {"method": "plane-stress closed form (Mohr) vs eigenvalues", "principal_MPa": closed,
                        "von_mises_MPa": vm_closed,
                        "agrees": max(abs(x - y) for x, y in zip(closed, p)) < 1e-6 * max(1, abs(vm))
                        and abs(vm_closed - vm) < 1e-6 * max(1, vm)}
    else:
        vm_direct = math.sqrt(0.5 * ((s[0, 0] - s[1, 1]) ** 2 + (s[1, 1] - s[2, 2]) ** 2 + (s[2, 2] - s[0, 0]) ** 2)
                              + 3 * (s[0, 1] ** 2 + s[1, 2] ** 2 + s[0, 2] ** 2))
        out["check"] = {"method": "von Mises from the components vs from the principal stresses",
                        "von_mises_MPa": vm_direct, "agrees": abs(vm_direct - vm) < 1e-6 * max(1, vm)}
    fy = q_opt(yield_strength, "stress", "yield_strength")
    if fy:
        out["safety_factor_von_mises"] = fy / 1e6 / vm if vm else None
        out["safety_factor_tresca"] = fy / 1e6 / tresca if tresca else None
    st, sc = q_opt(uts_tension, "stress", "uts_tension"), q_opt(uts_compression, "stress", "uts_compression")
    if st and sc:                                               # brittle: modified Mohr / Coulomb-Mohr
        s1, s3 = p[0], p[2]
        st_, sc_ = st / 1e6, abs(sc) / 1e6
        coulomb = 1 / (max(s1, 0) / st_ - min(s3, 0) / sc_) if (s1 > 0 or s3 < 0) else None
        out["safety_factor_coulomb_mohr"] = coulomb
        out["safety_factor_max_normal"] = min(st_ / s1 if s1 > 0 else math.inf, sc_ / -s3 if s3 < 0 else math.inf)
    return out


def shaft_stress(d: Any, M: Any = 0, T: Any = 0, F: Any = 0, d_inner: Any = 0, yield_strength: Any = None,
                 length: Any = None, G: Any = "80 GPa") -> dict:
    """Round (hollow) shaft under bending M, torque T and axial force F: stresses at the surface, von Mises, twist."""
    do = q(d, "length", "d")
    di = q(d_inner or 0, "length", "d_inner")
    if not 0 <= di < do:
        raise StrengthError("d_inner must be smaller than d")
    m, t, f = q(M, "torque", "M"), q(T, "torque", "T"), q(F, "force", "F")
    area = math.pi * (do ** 2 - di ** 2) / 4
    inertia = math.pi * (do ** 4 - di ** 4) / 64
    sigma_b = m * (do / 2) / inertia
    sigma_a = f / area
    tau = t * (do / 2) / (2 * inertia)
    # the worst fibre is the one where bending and the axial stress have the same sign
    sigma = abs(sigma_b) + abs(sigma_a)
    vm = math.sqrt(sigma ** 2 + 3 * tau ** 2)
    out = {"sigma_bending_MPa": sigma_b / 1e6, "sigma_axial_MPa": sigma_a / 1e6, "tau_torsion_MPa": tau / 1e6,
           "von_mises_MPa": vm / 1e6, "tresca_MPa": math.sqrt(sigma ** 2 + 4 * tau ** 2) / 1e6}
    solid = di == 0
    if solid:
        out["check"] = {"method": "solid-shaft formulas 32M/(πd³), 16T/(πd³)",
                        "sigma_bending_MPa": 32 * m / (math.pi * do ** 3) / 1e6,
                        "tau_torsion_MPa": 16 * t / (math.pi * do ** 3) / 1e6,
                        "agrees": abs(32 * m / (math.pi * do ** 3) - sigma_b) < 1e-6 * max(1, abs(sigma_b))
                        and abs(16 * t / (math.pi * do ** 3) - tau) < 1e-6 * max(1, abs(tau))}
    fy = q_opt(yield_strength, "stress", "yield_strength")
    if fy and vm:
        out["safety_factor_von_mises"] = fy / vm
    if length is not None:
        g = q(G, "stress", "G")
        out["twist_deg"] = math.degrees(t * q(length, "length", "length") / (g * 2 * inertia))
    return out


def axial(F: Any, A: Any = None, length: Any = None, E: Any = "210 GPa", d: Any = None, alpha: Any = None,
          delta_T: Any = None) -> dict:
    """Axial stress, elongation; thermal strain and the stress of a fully restrained bar."""
    force = q(F, "force", "F")
    area = q(A, "area", "A") if A is not None else (math.pi * q(d, "length", "d") ** 2 / 4 if d is not None else None)
    if not area:
        raise StrengthError("give A or d")
    e = q(E, "stress", "E")
    out = {"sigma_MPa": force / area / 1e6, "strain": force / area / e}
    if length is not None:
        span = q(length, "length", "length")
        out["elongation_mm"] = force * span / (e * area) * 1e3
        if alpha is not None and delta_T is not None:
            a = float(alpha)
            a = a * 1e-6 if a > 1e-3 else a                    # 12 means 12e-6 /K
            dt = q(delta_T, "temperature_difference", "delta_T")
            out["thermal_elongation_mm"] = a * dt * span * 1e3
            out["restrained_thermal_stress_MPa"] = -e * a * dt / 1e6
    return out


def notch_sensitivity(uts: Any, radius: Any, loading: str = "bending") -> dict:
    """q = 1 / (1 + √a/√r) with the Neuber constant of steels (Rm 340-1700 MPa)."""
    rm = _mpa(uts, "uts")
    r = q(radius, "length", "radius") * 1e3
    if loading == "torsion":
        sqrt_a = 0.958 - 1.83e-3 * rm + 1.43e-6 * rm ** 2 - 4.11e-10 * rm ** 3
    else:
        sqrt_a = 1.24 - 2.25e-3 * rm + 1.60e-6 * rm ** 2 - 4.11e-10 * rm ** 3
    out = {"neuber_sqrt_a_sqrt_mm": sqrt_a, "q": 1 / (1 + sqrt_a / math.sqrt(r)), "source": FATIGUE_SOURCE}
    if not 340 <= rm <= 1700:
        out["warning"] = "the Neuber fit is for steels with Rm 340-1700 MPa"
    return out


def stress_concentration(case: str, **dims: Any) -> dict:
    """Closed forms: plate_hole_tension {d, W} (Heywood fit), elliptical_hole {a, b} (Inglis), or Kt given."""
    if case == "plate_hole_tension":
        ratio = q(dims["d"], "length", "d") / q(dims["W"], "length", "W")
        if not 0 < ratio < 0.65:
            raise StrengthError("d/W must be between 0 and 0.65 for this fit")
        kt = 3 - 3.14 * ratio + 3.667 * ratio ** 2 - 1.527 * ratio ** 3
        return {"Kt_net": kt, "d_over_W": ratio, "basis": "net section, Roark / Heywood fit",
                "check": unverified_check("a fitted curve of published data; its bound Kt <= 3 holds for every "
                                          "d/W, so comparing with it proves nothing")}
    if case == "elliptical_hole":
        a, b = q(dims["a"], "length", "a"), q(dims["b"], "length", "b")
        return {"Kt": 1 + 2 * a / b, "basis": "Inglis, infinite plate, a = half-axis perpendicular to the load"}
    raise StrengthError("case: plate_hole_tension, elliptical_hole (other Kt from Peterson's charts: give Kt)")


def endurance_limit(uts: Any, surface: str = "machined", d: Any = None, loading: str = "bending",
                    reliability: float = 50, temperature_factor: float = 1.0, misc_factor: float = 1.0,
                    se_prime: Any = None) -> dict:
    """Se = ka kb kc kd ke kf · Se' (steels: Se' = 0.5 Rm up to 1400 MPa, 700 MPa above)."""
    rm = _mpa(uts, "uts")
    base = _mpa(se_prime, "se_prime") if se_prime is not None else (0.5 * rm if rm <= 1400 else 700.0)
    if surface not in SURFACE:
        raise StrengthError(f"surface {surface!r}: {', '.join(SURFACE)}")
    a, b = SURFACE[surface]
    ka = a * rm ** b
    if loading == "axial":
        kb = 1.0
    elif d is None:
        kb = 1.0
    else:
        dm = q(d, "length", "d") * 1e3
        if dm <= 2.79:
            kb = 1.0
        elif dm <= 51:
            kb = 1.24 * dm ** -0.107
        elif dm <= 254:
            kb = 1.51 * dm ** -0.157
        else:
            raise StrengthError("size factor defined up to 254 mm")
    if loading not in LOADING:
        raise StrengthError(f"loading {loading!r}: {', '.join(LOADING)}")
    kc = LOADING[loading]
    ke = RELIABILITY.get(float(reliability))
    if ke is None:
        ke = 1 - 0.08 * _z(float(reliability) / 100)
    se = ka * kb * kc * float(temperature_factor) * ke * float(misc_factor) * base
    return {"Se_MPa": se, "Se_prime_MPa": base, "ka": ka, "kb": kb, "kc": kc, "kd": float(temperature_factor),
            "ke": ke, "kf_misc": float(misc_factor), "source": FATIGUE_SOURCE}


def _z(p: float) -> float:
    """Standard normal quantile (Acklam's rational approximation, |error| < 1.2e-9)."""
    if not 0 < p < 1:
        raise StrengthError("reliability must be between 0 and 100 %")
    a = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02, 1.383577518672690e+02,
         -3.066479806614716e+01, 2.506628277459239e+00]
    b = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02, 6.680131188771972e+01,
         -1.328068155288572e+01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00, -2.549732539343734e+00,
         4.374664141464968e+00, 2.938163982698783e+00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00, 3.754408661907416e+00]
    low = 0.02425
    if p < low:
        x = math.sqrt(-2 * math.log(p))
        return (((((c[0] * x + c[1]) * x + c[2]) * x + c[3]) * x + c[4]) * x + c[5]) / \
            ((((d[0] * x + d[1]) * x + d[2]) * x + d[3]) * x + 1)
    if p > 1 - low:
        return -_z(1 - p)
    x = p - 0.5
    r = x * x
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * x / \
        (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1)


def fatigue(sigma_a: Any, sigma_m: Any, uts: Any, yield_strength: Any, Se: Any = None, Kf: float = 1.0,
            f: float | None = None, **marin: Any) -> dict:
    """
    Safety factors of a fluctuating (equivalent) stress: Goodman, Gerber, Soderberg, ASME-elliptic, first-cycle yield
    (Langer); the life from the Basquin S-N line when the stress is above the endurance limit.
    """
    sa, sm = _mpa(sigma_a, "sigma_a") * float(Kf), _mpa(sigma_m, "sigma_m") * float(Kf)
    rm, sy = _mpa(uts, "uts"), _mpa(yield_strength, "yield_strength")
    limit = endurance_limit(uts, **marin) if Se is None else {"Se_MPa": _mpa(Se, "Se")}
    se = limit["Se_MPa"]
    if sa <= 0 and sm <= 0:
        raise StrengthError("no stress")
    out: dict[str, Any] = {"sigma_a_MPa": sa, "sigma_m_MPa": sm, "Se_MPa": se, "Sut_MPa": rm, "Sy_MPa": sy,
                           "Kf": float(Kf)}
    if Se is None:
        out["endurance"] = limit
    if sm < 0:                                                   # compressive mean: the alternating limit governs
        out["goodman_n"] = se / sa if sa else math.inf
        out["note"] = "compressive mean stress: n = Se / σa (conservative), first-cycle yield checked"
    else:
        out["goodman_n"] = 1 / (sa / se + sm / rm)
        out["soderberg_n"] = 1 / (sa / se + sm / sy)
        out["asme_elliptic_n"] = 1 / math.sqrt((sa / se) ** 2 + (sm / sy) ** 2)
        if sm > 0 and sa > 0:
            out["gerber_n"] = 0.5 * (rm / sm) ** 2 * (sa / se) * (-1 + math.sqrt(1 + (2 * sm * se / (rm * sa)) ** 2))
        else:
            out["gerber_n"] = se / sa if sa else rm / sm
    out["first_cycle_yield_n"] = sy / (sa + abs(sm))
    # No independent check: putting n back into the Goodman line only repeats the formula it came from
    out["check"] = unverified_check("the safety factors are the closed forms of each criterion; no second method")
    # Basquin life with the Goodman equivalent fully reversed stress
    fraction = float(f) if f else (0.9 if rm < 490 else _f_fraction(rm))
    a_coef = (fraction * rm) ** 2 / se
    b_exp = -math.log10(fraction * rm / se) / 3
    if sm >= rm:                                  # no Goodman equivalent: the mean stress alone breaks the part
        out["sn_curve"] = {"f": fraction, "a_MPa": a_coef, "b": b_exp, "sigma_rev_equivalent_MPa": None,
                           "law": "S = a·N^b between 10³ and 10⁶ cycles (Basquin, Shigley)"}
        out["life_cycles"] = "static failure: the mean stress reaches the ultimate strength"
        out["warnings"] = ["the mean stress reaches the ultimate strength: the part fails statically"]
        return out
    s_rev = sa / (1 - sm / rm) if sm > 0 else sa
    out["sn_curve"] = {"f": fraction, "a_MPa": a_coef, "b": b_exp, "sigma_rev_equivalent_MPa": s_rev,
                       "law": "S = a·N^b between 10³ and 10⁶ cycles (Basquin, Shigley)"}
    if s_rev <= se:
        out["life_cycles"] = "infinite (below the endurance limit)"
    elif s_rev >= fraction * rm:
        out["life_cycles"] = "below 10³ cycles (low-cycle fatigue: use strain-life methods)"
    else:
        out["life_cycles"] = (s_rev / a_coef) ** (1 / b_exp)
    warnings = []
    if out["first_cycle_yield_n"] < 1:
        warnings.append("the part YIELDS at the first cycle")
    if out["goodman_n"] < 1:
        warnings.append("finite life: Goodman safety factor below 1")
    if warnings:
        out["warnings"] = warnings
    return out


def _f_fraction(rm: float) -> float:
    """Fatigue strength fraction f at 10³ cycles (Shigley fig. 6-18 fit, Sut 490-1400 MPa; kpsi fit converted)."""
    kpsi = min(max(rm, 490.0), 1400.0) / 6.894757
    return 1.06 - 2.8e-3 * kpsi + 6.9e-6 * kpsi ** 2


def miner(blocks: Sequence[dict], uts: Any, Se: Any, f: float = 0.9) -> dict:
    """Palmgren-Miner damage of load blocks [{sigma_a (fully reversed), cycles}] on the Basquin line."""
    rm, se = _mpa(uts, "uts"), _mpa(Se, "Se")
    a_coef = (f * rm) ** 2 / se
    b_exp = -math.log10(f * rm / se) / 3
    rows, damage = [], 0.0
    for block in blocks:
        s = _mpa(block["sigma_a"], "sigma_a")
        n = float(block["cycles"])
        life = math.inf if s <= se else (s / a_coef) ** (1 / b_exp)
        rows.append({"sigma_a_MPa": s, "cycles": n, "life_cycles": life, "damage": 0.0 if life == math.inf else n / life})
        damage += rows[-1]["damage"]
    return {"blocks": rows, "damage": damage, "repetitions_to_failure": (1 / damage) if damage else math.inf,
            "note": "Miner's rule: failure predicted at D = 1 (real scatter: 0.7-2.2)"}


def cylinder(p_inner: Any = 0, p_outer: Any = 0, d_inner: Any = None, d_outer: Any = None, t: Any = None,
             closed_ends: bool = True, allowable: Any = None, weld_efficiency: float = 1.0) -> dict:
    """Thick-walled cylinder (Lamé) stresses at the bore and the outside; thin-wall check; required thickness."""
    pi, po = q(p_inner, "stress", "p_inner"), q(p_outer, "stress", "p_outer")
    ri = q(d_inner, "length", "d_inner") / 2
    ro = q(d_outer, "length", "d_outer") / 2 if d_outer is not None else ri + q(t, "length", "t")
    if ro <= ri:
        raise StrengthError("the outer diameter must exceed the inner one")
    k = ro * ro - ri * ri

    def lame(r: float) -> tuple[float, float]:
        a = (pi * ri * ri - po * ro * ro) / k
        b = (pi - po) * ri * ri * ro * ro / k
        return a - b / r ** 2, a + b / r ** 2              # radial, hoop

    sr_i, sh_i = lame(ri)
    sr_o, sh_o = lame(ro)
    axial = (pi * ri * ri - po * ro * ro) / k if closed_ends else 0.0
    vm_i = math.sqrt(((sh_i - sr_i) ** 2 + (sr_i - axial) ** 2 + (axial - sh_i) ** 2) / 2)
    thickness = ro - ri
    out = {"bore": {"radial_MPa": sr_i / 1e6, "hoop_MPa": sh_i / 1e6, "axial_MPa": axial / 1e6,
                    "von_mises_MPa": vm_i / 1e6},
           "outside": {"radial_MPa": sr_o / 1e6, "hoop_MPa": sh_o / 1e6},
           "thin_wall_hoop_MPa": (pi - po) * ri / thickness / 1e6 if thickness else None,
           "D_over_t": 2 * ro / thickness}
    out["check"] = {"method": "Lamé boundary conditions σr(ri) = -pi, σr(ro) = -po",
                    "agrees": abs(sr_i + pi) < 1e-6 * max(1, pi, po) and abs(sr_o + po) < 1e-6 * max(1, pi, po)}
    f_allow = q_opt(allowable, "stress", "allowable")
    if f_allow and pi > 0:
        z = float(weld_efficiency)
        # e = P·Di / (2fz - P): no thickness carries the pressure when the denominator is not positive
        out["required_thickness_mm"] = {"cylinder_EN13445": (pi * 2 * ri / (2 * f_allow * z - pi) * 1e3
                                                             if 2 * f_allow * z > pi else None),
                                        "sphere_EN13445": (pi * 2 * ri / (4 * f_allow * z - pi) * 1e3
                                                           if 4 * f_allow * z > pi else None),
                                        "note": "EN 13445-3 / ASME VIII formulas for internal pressure, before "
                                                "corrosion allowance and tolerances; the code in force governs"}
        out["safety_factor_hoop_bore"] = f_allow / sh_i if sh_i > 0 else None
    return out


def shrink_fit(d: Any, interference: Any, d_inner: Any = 0, d_outer: Any = None, length: Any = None,
               E_hub: Any = "210 GPa", E_shaft: Any = "210 GPa", nu_hub: float = 0.3, nu_shaft: float = 0.3,
               friction: float = 0.15) -> dict:
    """Contact pressure of an interference fit (diametral interference δ), hub / shaft stresses, torque capacity."""
    dn = q(d, "length", "d")
    delta = q(interference, "length", "interference")
    di = q(d_inner or 0, "length", "d_inner")
    do = q(d_outer, "length", "d_outer") if d_outer is not None else math.inf
    eo, ei = q(E_hub, "stress", "E_hub"), q(E_shaft, "stress", "E_shaft")
    hub = 1.0 if do == math.inf else (do ** 2 + dn ** 2) / (do ** 2 - dn ** 2)
    shaft = 1.0 if di == 0 else (dn ** 2 + di ** 2) / (dn ** 2 - di ** 2)
    p = delta / (dn * ((hub + nu_hub) / eo + (shaft - nu_shaft) / ei))
    out = {"pressure_MPa": p / 1e6, "hub_hoop_bore_MPa": p * hub / 1e6, "shaft_hoop_MPa": -p * shaft / 1e6}
    if length is not None:
        span = q(length, "length", "length")
        out["torque_capacity_Nm"] = friction * p * math.pi * dn * span * dn / 2
        out["axial_force_capacity_kN"] = friction * p * math.pi * dn * span / 1e3
    # No independent check: the displacements of the two parts add up to the interference by the very equation
    # the pressure was solved from
    out["check"] = unverified_check("Lamé thick-cylinder closed form; no second method")
    return out


def hertz(geometry: str, F: Any, R1: Any, R2: Any = None, length: Any = None, E1: Any = "210 GPa",
          E2: Any = "210 GPa", nu1: float = 0.3, nu2: float = 0.3) -> dict:
    """Hertz contact: sphere on sphere / plane (R2 omitted) or parallel cylinders (length); concave R negative."""
    force = q(F, "force", "F")
    r1 = q(R1, "length", "R1")
    r2 = q(R2, "length", "R2") if R2 is not None else math.inf
    inv = 1 / r1 + (0 if r2 == math.inf else 1 / r2)
    if inv <= 0:
        raise StrengthError("the curvatures give no contact (sum of 1/R must be positive)")
    re = 1 / inv
    estar = 1 / ((1 - nu1 ** 2) / q(E1, "stress", "E1") + (1 - nu2 ** 2) / q(E2, "stress", "E2"))
    if geometry == "sphere":
        a = (3 * force * re / (4 * estar)) ** (1 / 3)
        pmax = 3 * force / (2 * math.pi * a * a)
        # independent closed form of the peak pressure, without the contact radius (Johnson, Contact Mechanics)
        direct = (6 * force * estar ** 2 / (math.pi ** 3 * re ** 2)) ** (1 / 3)
        return {"contact_radius_mm": a * 1e3, "p_max_MPa": pmax / 1e6, "approach_um": a * a / re * 1e6,
                "tau_max_MPa": 0.31 * pmax / 1e6, "tau_max_depth_mm": 0.48 * a * 1e3,
                "check": {"method": "p_max = (6·F·E*²/(π³·R²))^(1/3), without the contact radius",
                          "p_max_MPa": direct / 1e6, "agrees": abs(direct - pmax) < 1e-9 * pmax}}
    if geometry == "cylinder":
        span = q(length, "length", "length")
        b = math.sqrt(4 * force * re / (math.pi * span * estar))
        pmax = 2 * force / (math.pi * b * span)
        direct = math.sqrt(force * estar / (math.pi * span * re))
        return {"half_width_mm": b * 1e3, "p_max_MPa": pmax / 1e6, "tau_max_MPa": 0.30 * pmax / 1e6,
                "tau_max_depth_mm": 0.786 * b * 1e3,
                "check": {"method": "p_max = √(F·E*/(π·L·R)), without the half-width",
                          "p_max_MPa": direct / 1e6, "agrees": abs(direct - pmax) < 1e-9 * pmax}}
    raise StrengthError("geometry: sphere or cylinder")
