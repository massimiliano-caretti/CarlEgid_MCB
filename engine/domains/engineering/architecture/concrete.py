"""
Reinforced concrete sections (NTC 2018 §4.1, Eurocode 2 with the Italian national annex):

  concrete_class   fck, fcm, fctm, Ecm, fcd = αcc·fck/γc (αcc 0.85, γc 1.5) of a class "C25/30"
  rc_section       rectangular section with tension and compression bars under M (and an axial force N):
                   neutral axis by equilibrium with strain compatibility (stress block 0.8·x, εcu 0.35 %,
                   elastic-perfectly plastic steel), MRd, x/d, bar strains; independent check with the
                   parabola-rectangle diagram integrated numerically; minimum / maximum reinforcement; shear
                   resistance without (eq. 4.1.23) and with stirrups (variable strut inclination, 1 <= cot θ <= 2.5)

Units: dimensions as lengths ("30 cm", "500 mm"), bar areas as areas ("9.42 cm2") or bars {"n": 3, "diameter":
"20 mm"}, moments as torques ("150 kNm"), forces ("80 kN"); N positive in compression.
"""

from __future__ import annotations

import math
import re
from typing import Any

from engine.domains.engineering.architecture import PROFESSIONAL_NOTE, ArchitectureError
from engine.domains.engineering.architecture.inputs import deg
from engine.domains.engineering.mechanics.units import q

GAMMA_C, GAMMA_S, ALPHA_CC = 1.5, 1.15, 0.85
EPS_CU, EPS_C2 = 0.0035, 0.002
STEELS = {"B450C": 450.0, "B450A": 450.0}
ES = 200_000.0                                   # MPa


def concrete_class(name: str) -> dict:
    """Properties of a concrete class (NTC 2018 §11.2.10, EC2 Tab. 3.1) for fck up to 50 MPa."""
    match = re.fullmatch(r"\s*C?\s*(\d{2})\s*/\s*(\d{2})\s*", str(name), re.IGNORECASE)
    if not match:
        raise ArchitectureError("concrete class as 'C25/30'")
    fck = float(match.group(1))
    if not 12 <= fck <= 50:
        raise ArchitectureError("classes C12/15 to C50/60 (high-strength concrete needs EC2 §3.1.7 changes)")
    fcm = fck + 8
    fctm = 0.30 * fck ** (2 / 3)
    return {"class": f"C{match.group(1)}/{match.group(2)}", "fck_MPa": fck, "Rck_MPa": float(match.group(2)),
            "fcm_MPa": fcm, "fctm_MPa": fctm, "fctk005_MPa": 0.7 * fctm, "Ecm_MPa": 22000 * (fcm / 10) ** 0.3,
            "fcd_MPa": ALPHA_CC * fck / GAMMA_C, "fctd_MPa": 0.7 * fctm / GAMMA_C,
            "norm": "NTC 2018 §11.2.10, §4.1.2.1.1 (αcc = 0.85, γc = 1.5)"}


def _area(value: Any, name: str) -> float:
    """mm² from an area or bars {n, diameter}."""
    if value in (None, "", 0):
        return 0.0
    if isinstance(value, dict):
        d = q(value.get("diameter"), "length", f"{name} diameter") * 1e3
        return float(value.get("n", 1)) * math.pi * d ** 2 / 4
    if isinstance(value, list):
        return sum(_area(v, name) for v in value)
    return q(value, "area", name) * 1e6


def _steel(value: float, eps: float, fyd: float) -> float:
    return max(-fyd, min(fyd, ES * eps))


def _solve_x(b: float, h: float, d: float, d2: float, as1: float, as2: float, fcd: float, fyd: float, n_ed: float,
             block) -> float:
    """Neutral axis depth (mm) for equilibrium C - T = N (bisection: the resultant grows with x)."""
    def residual(x: float) -> float:
        eps1 = EPS_CU * (d - x) / x                       # tension positive
        eps2 = EPS_CU * (x - d2) / x                      # compression positive
        return block(x) + as2 * _steel(0, eps2, fyd) - as1 * _steel(0, eps1, fyd) - n_ed
    low, high = 1e-6 * h, 5 * h
    if residual(high) < 0:
        raise ArchitectureError("the axial force exceeds the compression resistance of the section")
    if residual(low) > 0:
        raise ArchitectureError("the section is in tension under this axial force: not covered")
    for _ in range(200):
        mid = (low + high) / 2
        if residual(mid) > 0:
            high = mid
        else:
            low = mid
    return (low + high) / 2


def _moment(b: float, h: float, d: float, d2: float, as1: float, as2: float, fyd: float, x: float, comp) -> float:
    """MRd (N·mm) about the mid-depth of the section."""
    force, arm = comp(x)
    eps1 = EPS_CU * (d - x) / x
    eps2 = EPS_CU * (x - d2) / x
    return force * (h / 2 - arm) + as2 * _steel(0, eps2, fyd) * (h / 2 - d2) + as1 * _steel(0, eps1, fyd) * (d - h / 2)


def rc_section(b: Any, h: Any, As: Any, d: Any = None, cover: Any = None, As2: Any = None, d2: Any = None,
               concrete: str = "C25/30", steel: str = "B450C", M_Ed: Any = None, N_Ed: Any = "0 kN",
               V_Ed: Any = None, Asw: Any = None, s: Any = None, stirrup_angle: Any = "90 deg") -> dict:
    """Bending (with N), shear and reinforcement limits of a rectangular RC section (NTC 2018 §4.1.2.3)."""
    bw = q(b, "length", "b") * 1e3
    hh = q(h, "length", "h") * 1e3
    if d is not None:
        dd = q(d, "length", "d") * 1e3
    elif cover is not None:
        dd = hh - q(cover, "length", "cover (to the bar centre)") * 1e3
    else:
        raise ArchitectureError("give d (effective depth) or cover (from the edge to the bar centre)")
    dc = q(d2, "length", "d2") * 1e3 if d2 is not None else hh - dd
    if not 0 < dd < hh or not 0 <= dc < hh / 2:
        raise ArchitectureError("d must be within the section, d2 in the compressed half")
    as1, as2 = _area(As, "As"), _area(As2, "As2")
    if as1 <= 0:
        raise ArchitectureError("give the tension reinforcement As")
    cls = concrete_class(concrete)
    fck, fcd, fctm = cls["fck_MPa"], cls["fcd_MPa"], cls["fctm_MPa"]
    if steel not in STEELS:
        raise ArchitectureError(f"steel: {', '.join(STEELS)}")
    fyk = STEELS[steel]
    fyd = fyk / GAMMA_S
    n_ed = q(N_Ed, "force", "N_Ed")                       # N, compression positive
    def block(x: float) -> float:
        return 0.8 * min(x, hh / 0.8) * bw * fcd
    x = _solve_x(bw, hh, dd, dc, as1, as2, fcd, fyd, n_ed, block)
    def block_moment(xx: float) -> tuple[float, float]:
        depth = min(0.8 * xx, hh)
        return depth * bw * fcd, depth / 2
    m_rd = _moment(bw, hh, dd, dc, as1, as2, fyd, x, block_moment)

    # independent check: parabola-rectangle diagram integrated over the depth
    def parabola(xx: float, parts: int = 400) -> tuple[float, float]:
        force = moment = 0.0
        top = min(xx, hh)
        for i in range(parts):
            y = (i + 0.5) * top / parts                  # from the compressed edge
            eps = EPS_CU * (xx - y) / xx
            sigma = fcd if eps >= EPS_C2 else fcd * (1 - (1 - eps / EPS_C2) ** 2)
            force += sigma * bw * top / parts
            moment += sigma * bw * top / parts * y
        return force, moment / force if force else 0.0
    x_check = _solve_x(bw, hh, dd, dc, as1, as2, fcd, fyd, n_ed, lambda xx: parabola(xx, 200)[0])
    m_check = _moment(bw, hh, dd, dc, as1, as2, fyd, x_check, parabola)
    eps_s = EPS_CU * (dd - x) / x
    eps_yd = fyd / ES
    out: dict[str, Any] = {
        "b_mm": bw, "h_mm": hh, "d_mm": dd, "d2_mm": dc, "As_mm2": as1, "As2_mm2": as2, "concrete": cls["class"],
        "fcd_MPa": fcd, "steel": steel, "fyd_MPa": fyd, "N_Ed_kN": n_ed / 1e3,
        "bending": {"x_mm": x, "x_over_d": x / dd, "eps_s_pct": eps_s * 100,
                    "tension_steel_yields": eps_s >= eps_yd, "M_Rd_kNm": m_rd / 1e6},
        "check": {"method": "parabola-rectangle diagram integrated numerically (EC2 §3.1.7)",
                  "M_Rd_kNm": m_check / 1e6, "agrees": abs(m_check - m_rd) <= 0.03 * abs(m_rd)},
    }
    warnings = []
    if not eps_s >= eps_yd:
        warnings.append("the tension steel does not yield (brittle failure in the concrete): increase the depth or "
                        "add compression reinforcement")
    as_min = max(0.26 * fctm / fyk * bw * dd, 0.0013 * bw * dd)
    out["reinforcement_limits"] = {"As_min_mm2": as_min, "As_max_mm2": 0.04 * bw * hh,
                                   "norm": "NTC 2018 §4.1.6.1.1 (eq. 4.1.43, As and As' <= 4% Ac)"}
    if as1 < as_min:
        warnings.append(f"As = {as1:.0f} mm² is below the minimum {as_min:.0f} mm² (NTC 2018 eq. 4.1.43)")
    if max(as1, as2) > 0.04 * bw * hh:
        warnings.append("reinforcement above 4% of the concrete area (NTC 2018 §4.1.6.1.1)")
    if M_Ed is not None:
        m_ed = abs(q(M_Ed, "torque", "M_Ed")) * 1e3
        out["bending"]["M_Ed_kNm"] = m_ed / 1e6
        out["bending"]["ratio"] = m_ed / m_rd
        if m_ed > m_rd:
            warnings.append(f"bending NOT verified: M_Ed {m_ed / 1e6:.1f} > M_Rd {m_rd / 1e6:.1f} kNm")
    # shear
    sigma_cp = min(max(n_ed, 0) / (bw * hh), 0.2 * fcd)
    k = min(1 + math.sqrt(200 / dd), 2.0)
    rho = min(as1 / (bw * dd), 0.02)
    v_min = 0.035 * k ** 1.5 * math.sqrt(fck)
    v_rd_c = max(0.18 * k * (100 * rho * fck) ** (1 / 3) / GAMMA_C + 0.15 * sigma_cp, v_min + 0.15 * sigma_cp) * bw * dd
    shear: dict[str, Any] = {"V_Rd_no_stirrups_kN": v_rd_c / 1e3, "k": k, "rho_l": rho,
                             "norm": "NTC 2018 §4.1.2.3.5.1 (eq. 4.1.23) and §4.1.2.3.5.2 (eq. 4.1.27-4.1.29)"}
    if Asw is not None and s is not None:
        asw = _area(Asw, "Asw")
        spacing = q(s, "length", "s") * 1e3
        alpha = math.radians(deg(stirrup_angle, "stirrup angle"))
        cot_a = 1 / math.tan(alpha) if abs(alpha - math.pi / 2) > 1e-9 else 0.0
        alpha_c = 1.0 if sigma_cp <= 0 else (1 + sigma_cp / fcd if sigma_cp <= 0.25 * fcd else
                                             1.25 if sigma_cp <= 0.5 * fcd else 2.5 * (1 - sigma_cp / fcd))
        def vrsd(cot_t: float) -> float:
            return 0.9 * dd * asw / spacing * fyd * (cot_a + cot_t) * math.sin(alpha)
        def vrcd(cot_t: float) -> float:
            return 0.9 * dd * bw * alpha_c * 0.5 * fcd * (cot_a + cot_t) / (1 + cot_t ** 2)
        best = max((min(vrsd(c), vrcd(c)), c) for c in [1 + i * 0.001 for i in range(1501)])
        shear.update({"cot_theta": best[1], "V_Rsd_kN": vrsd(best[1]) / 1e3, "V_Rcd_kN": vrcd(best[1]) / 1e3,
                      "V_Rd_kN": best[0] / 1e3, "alpha_c": alpha_c})
        rho_w = asw / (spacing * bw * math.sin(alpha))
        shear["stirrups_min"] = {"Ast_min_mm2_per_m": 1.5 * bw, "spacing_max_mm": min(333.0, 0.8 * dd),
                                 "norm": "NTC 2018 §4.1.6.1.1 (beams: Ast >= 1.5·b mm²/m, at least 3 per metre, "
                                         "s <= 0.8 d)"}
        if asw / spacing * 1000 < 1.5 * bw:
            warnings.append("stirrups below the NTC minimum 1.5·b mm²/m (§4.1.6.1.1)")
        shear["rho_w"] = rho_w
    if V_Ed is not None:
        v_ed = abs(q(V_Ed, "force", "V_Ed"))
        resistance = shear.get("V_Rd_kN", v_rd_c / 1e3) * 1e3
        shear["V_Ed_kN"] = v_ed / 1e3
        shear["ratio"] = v_ed / resistance
        if v_ed > resistance:
            warnings.append(f"shear NOT verified: V_Ed {v_ed / 1e3:.1f} > V_Rd {resistance / 1e3:.1f} kN"
                            + ("" if "V_Rd_kN" in shear else " (no stirrups given: add them)"))
    out["shear"] = shear
    if warnings:
        out["warnings"] = warnings
    out["norm"] = "NTC 2018 §4.1.2.3.4 (bending, stress block 0.8·x, εcu = 0.35%), §4.1.2.3.5 (shear)"
    out["note"] = PROFESSIONAL_NOTE
    return out
