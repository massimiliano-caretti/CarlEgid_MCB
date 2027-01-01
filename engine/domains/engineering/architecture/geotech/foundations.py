"""Shallow foundations: bearing capacity (drained / undrained, NTC Approach 2) and settlement under a footing."""

from __future__ import annotations

import math
from typing import Any, Sequence


from engine.domains.engineering.architecture import PROFESSIONAL_NOTE, ArchitectureError
from engine.domains.engineering.architecture.inputs import deg, unit_weight
from engine.domains.engineering.mechanics.units import q


GAMMA_W = 9.81e3                                  # N/m³


def _n_factors(phi: float) -> dict:
    t = math.tan(math.radians(phi))
    nq = math.exp(math.pi * t) * math.tan(math.radians(45 + phi / 2)) ** 2
    nc = (nq - 1) / t if phi > 0 else math.pi + 2
    ng = 2 * (nq - 1) * t
    return {"Nq": nq, "Nc": nc, "Ngamma": ng}


def bearing_capacity(B: Any, L: Any = None, D: Any = "0 m", phi: Any = None, c: Any = "0 kPa", gamma: Any = 19,
                     cu: Any = None, V: Any = None, H: Any = "0 kN", e_B: Any = "0 m", e_L: Any = "0 m",
                     water_depth: Any = None, gamma_sat: Any = None, depth_factors: bool = False,
                     gamma_R: float = 2.3, delta_base: Any = None) -> dict:
    """
    Ultimate bearing pressure and NTC Approach 2 check of a footing B x L (L omitted: strip, loads per metre).
    V, H: DESIGN loads (A1: 1.3·G1 + 1.5·G2 + 1.5·Q), H parallel to B; water_depth below ground level.
    """
    b, d = q(B, "length", "B"), q(D, "length", "D")
    strip = L is None
    l_len = 1.0 if strip else q(L, "length", "L")
    if not strip and l_len < b:
        b, l_len = l_len, b
    eb, el = abs(q(e_B, "length", "e_B")), abs(q(e_L, "length", "e_L"))
    b_eff, l_eff = b - 2 * eb, (1.0 if strip else l_len - 2 * el)
    if b_eff <= 0 or l_eff <= 0:
        raise ArchitectureError("the eccentricity leaves no effective area (B - 2e <= 0): the footing overturns")
    ratio = 0.0 if strip else b_eff / l_eff
    area = b_eff * l_eff
    g = unit_weight(gamma, "gamma")
    g_sat = unit_weight(gamma_sat, "gamma_sat") if gamma_sat is not None else g + 1e3
    g_sub = g_sat - GAMMA_W
    dw = q(water_depth, "length", "water depth") if water_depth is not None else math.inf
    overburden = g * min(d, dw) + g_sub * max(d - dw, 0)
    if dw <= d:
        g_eff = g_sub
    elif dw < d + b_eff:
        g_eff = g_sub + (dw - d) / b_eff * (g - g_sub)
    else:
        g_eff = g
    v = q(V, "force", "V") if V is not None else None
    h = abs(q(H, "force", "H"))
    out: dict[str, Any] = {"B_eff_m": b_eff, "L_eff_m": None if strip else l_eff, "A_eff_m2": area,
                           "overburden_q_kPa": overburden / 1e3, "gamma_in_Ngamma_term_kN_m3": g_eff / 1e3,
                           "per_metre": strip}
    cases = {}
    if phi is not None:
        f = deg(phi, "phi")
        if not 0 < f < 50:
            raise ArchitectureError("phi between 0 and 50 degrees (use cu for undrained conditions)")
        coh = q(c, "stress", "c'")
        n = _n_factors(f)
        s = math.sin(math.radians(f))
        sq, sg = 1 + ratio * s, 1 - 0.3 * ratio
        sc = (sq * n["Nq"] - 1) / (n["Nq"] - 1)
        iq = ig = ic = 1.0
        if h > 0:
            if v is None or v <= 0:
                raise ArchitectureError("give the design vertical load V with a horizontal load H")
            m = (2 + ratio) / (1 + ratio)
            base = 1 - h / (v + area * coh / math.tan(math.radians(f)))
            if base <= 0:
                raise ArchitectureError("H too large for V: the footing slides (inclination factor <= 0)")
            iq, ig = base ** m, base ** (m + 1)
            ic = iq - (1 - iq) / (n["Nc"] * math.tan(math.radians(f)))
        dq = dc = 1.0
        if depth_factors:
            k = d / b if d <= b else math.atan(d / b)
            dq = 1 + 2 * math.tan(math.radians(f)) * (1 - s) ** 2 * k
            dc = dq - (1 - dq) / (n["Nc"] * math.tan(math.radians(f)))
        terms = {"cohesion_kPa": coh * n["Nc"] * sc * ic * dc / 1e3,
                 "overburden_kPa": overburden * n["Nq"] * sq * iq * dq / 1e3,
                 "self_weight_kPa": 0.5 * g_eff * b_eff * n["Ngamma"] * sg * ig / 1e3}
        qult = sum(terms.values())
        cases["drained"] = {"phi_deg": f, **n, "s_q": sq, "s_c": sc, "s_gamma": sg, "i_q": iq, "i_c": ic,
                            "i_gamma": ig, "d_q": dq, "d_c": dc, "terms": terms, "q_ult_kPa": qult}
    if cu is not None:
        su = q(cu, "stress", "cu")
        sc = 1 + 0.2 * ratio
        ic = 1.0
        if h > 0:
            if h > area * su:
                raise ArchitectureError("H exceeds A'·cu: the footing slides in undrained conditions")
            ic = 0.5 * (1 + math.sqrt(1 - h / (area * su)))
        total_overburden = g * min(d, dw) + g_sat * max(d - dw, 0)
        qult = ((math.pi + 2) * su * sc * ic + total_overburden) / 1e3
        cases["undrained"] = {"cu_kPa": su / 1e3, "Nc": math.pi + 2, "s_c": sc, "i_c": ic, "q_ult_kPa": qult}
    if not cases:
        raise ArchitectureError("give phi (drained) and/or cu (undrained)")
    out["cases"] = cases
    governing = min(cases.values(), key=lambda case: case["q_ult_kPa"])
    rd = governing["q_ult_kPa"] * 1e3 * area / gamma_R
    out["R_d_kN"] = rd / 1e3
    out["gamma_R"] = gamma_R
    warnings = []
    if v is not None:
        out["V_d_kN"] = v / 1e3
        out["bearing_ratio"] = v / rd
        if v > rd:
            warnings.append(f"bearing capacity NOT verified: V_d {v / 1e3:.1f} > R_d {rd / 1e3:.1f} kN")
        if h > 0 and phi is not None:
            delta = deg(delta_base, "base friction angle") if delta_base is not None else deg(phi, "phi")
            sliding = v * math.tan(math.radians(delta)) / 1.1
            out["sliding"] = {"H_d_kN": h / 1e3, "R_d_kN": sliding / 1e3, "ratio": h / sliding, "gamma_R": 1.1}
            if h > sliding:
                warnings.append("sliding NOT verified")
    if warnings:
        out["warnings"] = warnings
    out["norm"] = ("EC7 Annex D (Nq, Nc, Nγ = 2(Nq-1)tanφ, shape and inclination factors), NTC 2018 §6.4.2.1 "
                   "Approach 2 A1+M1+R3 (Tab. 6.4.I: γR = 2.3 bearing, 1.1 sliding)")
    out["note"] = PROFESSIONAL_NOTE
    return out


def _corner(qnet: float, b: float, l_len: float, z: float) -> float:
    """Vertical stress under the corner of a loaded rectangle b x l at depth z (Boussinesq / Newmark)."""
    if z <= 0:
        return qnet / 4
    m, n = b / z, l_len / z
    v = m * m + n * n + 1
    first = 2 * m * n * math.sqrt(v) / (v + m * m * n * n) * (v + 1) / v
    second = math.atan2(2 * m * n * math.sqrt(v), v - m * m * n * n)
    return qnet / (4 * math.pi) * (first + second)


def settlement(q_net: Any, B: Any, L: Any, layers: Sequence[dict], D: Any = "0 m", water_depth: Any = None,
               sublayer: Any = "0.5 m") -> dict:
    """
    Consolidation / oedometric settlement under the centre of a rectangular footing B x L at depth D, net pressure
    q_net; layers from the foundation level down: [{thickness, gamma, gamma_sat?, Eoed} | {..., Cc, e0, Cr?,
    sigma_p?}].
    """
    qn = q(q_net, "stress", "q_net")
    b, l_len = q(B, "length", "B"), q(L, "length", "L")
    d = q(D, "length", "D")
    dw = q(water_depth, "length", "water depth") if water_depth is not None else math.inf
    step = q(sublayer, "length", "sublayer")
    if not layers:
        raise ArchitectureError("give the soil layers below the foundation")
    z_abs, sigma_v, total, rows = d, 0.0, 0.0, []
    # effective stress at the foundation level from the first layer's unit weight
    first_g = unit_weight(layers[0].get("gamma", 19), "gamma")
    first_sat = unit_weight(layers[0].get("gamma_sat"), "gamma_sat") if layers[0].get("gamma_sat") else first_g + 1e3
    sigma_v = first_g * min(d, dw) + (first_sat - GAMMA_W) * max(d - dw, 0)
    for index, layer in enumerate(layers):
        thick = q(layer.get("thickness"), "length", "thickness")
        g = unit_weight(layer.get("gamma", 19), "gamma")
        gs = unit_weight(layer.get("gamma_sat"), "gamma_sat") if layer.get("gamma_sat") else g + 1e3
        parts = max(1, int(math.ceil(thick / step)))
        dz = thick / parts
        layer_total = 0.0
        for _ in range(parts):
            top = z_abs
            mid = top + dz / 2
            above_water = max(0.0, min(mid, dw) - top)
            sigma_mid = sigma_v + g * above_water + (gs - GAMMA_W) * (dz / 2 - above_water)
            delta = 4 * _corner(qn, b / 2, l_len / 2, mid - d)
            if "Eoed" in layer:
                ds = delta / q(layer["Eoed"], "stress", "Eoed") * dz
            elif "Cc" in layer:
                cc, e0 = float(layer["Cc"]), float(layer.get("e0", 0.8))
                cr = float(layer.get("Cr", cc / 5))
                sp = q(layer["sigma_p"], "stress", "sigma_p") if layer.get("sigma_p") else sigma_mid
                final = sigma_mid + delta
                if final <= sp:
                    ds = cr / (1 + e0) * dz * math.log10(final / sigma_mid)
                else:
                    ds = dz / (1 + e0) * (cr * math.log10(max(sp, sigma_mid) / sigma_mid) +
                                          cc * math.log10(final / max(sp, sigma_mid)))
            else:
                raise ArchitectureError(f"layer {index + 1}: give Eoed, or Cc and e0")
            layer_total += ds
            rows.append({"layer": index + 1, "z_below_foundation_m": mid - d, "sigma_v0_kPa": sigma_mid / 1e3,
                         "delta_sigma_kPa": delta / 1e3, "settlement_mm": ds * 1e3})
            above = max(0.0, min(top + dz, dw) - top)
            sigma_v += g * above + (gs - GAMMA_W) * (dz - above)
            z_abs = top + dz
        total += layer_total
    near = 4 * _corner(qn, b / 2, l_len / 2, 1e-6)
    out = {"settlement_mm": total * 1e3, "sublayers": rows,
           "check": {"method": "Boussinesq stress just below the footing centre equals q_net",
                     "delta_sigma_kPa": near / 1e3, "agrees": abs(near - qn) <= 1e-3 * qn},
           "influence_note": "the stress increase at the bottom of the layers is "
                             f"{rows[-1]['delta_sigma_kPa'] / max(rows[-1]['sigma_v0_kPa'], 1e-9):.0%} of σ'v0"
                             " (layers below about 10-20% usually add little)",
           "norm": "Boussinesq (elastic half-space) stresses, oedometric settlement; NTC 2018 §6.4.2.2 (SLS)",
           "note": PROFESSIONAL_NOTE}
    if rows[-1]["delta_sigma_kPa"] > 0.2 * rows[-1]["sigma_v0_kPa"]:
        out["warning"] = "the stress increase is still above 20% of σ'v0 at the last layer: add deeper layers"
    return out
