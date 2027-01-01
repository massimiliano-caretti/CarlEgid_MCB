"""Earth pressure coefficients (K0, Rankine, Coulomb, Mononobe-Okabe) and the cantilever retaining wall checks."""

from __future__ import annotations

import math
from typing import Any


from engine.domains.engineering.architecture import PROFESSIONAL_NOTE, ArchitectureError
from engine.domains.engineering.architecture.inputs import deg, unit_weight
from engine.domains.engineering.mechanics.units import q

from engine.domains.engineering.architecture.geotech.foundations import bearing_capacity


def _coulomb_active(phi: float, delta: float, beta: float, psi: float) -> float:
    p, d, b, w = (math.radians(x) for x in (phi, delta, beta, psi))
    if phi < beta:
        raise ArchitectureError("backfill slope steeper than phi: not stable")
    root = math.sqrt(math.sin(p + d) * math.sin(p - b) / (math.cos(d + w) * math.cos(w - b)))
    return math.cos(p - w) ** 2 / (math.cos(w) ** 2 * math.cos(d + w) * (1 + root) ** 2)


def _coulomb_passive(phi: float, delta: float, beta: float, psi: float) -> float:
    p, d, b, w = (math.radians(x) for x in (phi, delta, beta, psi))
    root = math.sqrt(math.sin(p + d) * math.sin(p + b) / (math.cos(d - w) * math.cos(b - w)))
    if root >= 1:
        raise ArchitectureError("Coulomb passive coefficient undefined for these angles")
    return math.cos(p + w) ** 2 / (math.cos(w) ** 2 * math.cos(d - w) * (1 - root) ** 2)


def mononobe_okabe(phi: float, delta: float, beta: float, psi: float, kh: float, kv: float) -> float:
    theta = math.atan(kh / (1 - kv))
    p, d, b, w = (math.radians(x) for x in (phi, delta, beta, psi))
    if p - b - theta < 0:
        raise ArchitectureError("φ - β - θ < 0: the Mononobe-Okabe formula does not apply (NTC eq. 7.11.8 note)")
    root = math.sqrt(math.sin(p + d) * math.sin(p - b - theta) / (math.cos(d + w + theta) * math.cos(b - w)))
    return math.cos(p - theta - w) ** 2 / (math.cos(theta) * math.cos(w) ** 2 * math.cos(d + w + theta) * (1 + root) ** 2)


def earth_pressure(phi: Any, delta: Any = 0, beta: Any = 0, wall_angle: Any = 0, kh: float = 0.0, kv: float = 0.0,
                   gamma: Any = None, height: Any = None) -> dict:
    """K0, Rankine and Coulomb coefficients (wall_angle: back face from the vertical), Mononobe-Okabe with kh/kv."""
    f = deg(phi, "phi")
    d, b, w = deg(delta, "delta"), deg(beta, "beta"), deg(wall_angle, "wall angle")
    rad = math.radians(f)
    out: dict[str, Any] = {
        "K0": 1 - math.sin(rad),
        "Ka_Rankine": math.tan(math.radians(45 - f / 2)) ** 2, "Kp_Rankine": math.tan(math.radians(45 + f / 2)) ** 2,
        "Ka_Coulomb": _coulomb_active(f, d, b, w), "Kp_Coulomb": _coulomb_passive(f, d, b, w),
    }
    rankine_case = _coulomb_active(f, 0, 0, 0)
    out["check"] = {"method": "Coulomb with δ = β = ψ = 0 equals Rankine", "agrees":
                    abs(rankine_case - out["Ka_Rankine"]) < 1e-9}
    warnings = []
    if d > f / 3 and d > 0:
        warnings.append("Coulomb Kp with δ > φ/3 overestimates the passive resistance (use log-spiral values)")
    if kh:
        out["KAE_Mononobe_Okabe_kv_down"] = mononobe_okabe(f, d, b, w, kh, kv)
        out["KAE_Mononobe_Okabe_kv_up"] = mononobe_okabe(f, d, b, w, kh, -kv)
        out["kh"], out["kv"] = kh, kv
    if gamma is not None and height is not None:
        g, h = unit_weight(gamma, "gamma"), q(height, "length", "height")
        out["thrust_active_kN_m"] = 0.5 * out["Ka_Coulomb"] * g * h * h / 1e3
        if kh:
            out["thrust_seismic_kN_m"] = max(0.5 * (1 - kv) * g * h * h * out["KAE_Mononobe_Okabe_kv_down"],
                                             0.5 * (1 + kv) * g * h * h * out["KAE_Mononobe_Okabe_kv_up"]) / 1e3
    if warnings:
        out["warnings"] = warnings
    out["norm"] = "Rankine, Coulomb; Mononobe-Okabe (NTC 2018 §7.11.6.2.1, EN 1998-5 Annex E)"
    return out


def retaining_wall(stem_height: Any, stem_top: Any, stem_bottom: Any, base_thickness: Any, toe: Any, heel: Any,
                   backfill_phi: Any, backfill_gamma: Any = 19, surcharge: Any = "0 kPa", foundation_phi: Any = None,
                   foundation_c: Any = "0 kPa", foundation_gamma: Any = 19, embedment: Any = None,
                   base_friction: Any = None, concrete_gamma: Any = 25, kh: float = 0.0, kv: float = 0.0) -> dict:
    """
    Cantilever wall per metre: stem with a vertical back face (battered front), base slab toe + stem + heel; thrust
    of a horizontal backfill on the vertical through the heel end (Rankine), surcharge as a variable action.
    """
    hs = q(stem_height, "length", "stem height")
    tt, tb_ = q(stem_top, "length", "stem top"), q(stem_bottom, "length", "stem bottom")
    tbase = q(base_thickness, "length", "base thickness")
    xt, xh = q(toe, "length", "toe"), q(heel, "length", "heel")
    if tt > tb_:
        raise ArchitectureError("the stem top cannot be thicker than the stem bottom")
    width = xt + tb_ + xh
    height = hs + tbase
    phi_b = deg(backfill_phi, "backfill phi")
    g_s, g_c = unit_weight(backfill_gamma, "backfill gamma"), unit_weight(concrete_gamma, "concrete gamma")
    qs = q(surcharge, "stress", "surcharge")
    phi_f = deg(foundation_phi, "foundation phi") if foundation_phi is not None else phi_b
    delta_b = deg(base_friction, "base friction") if base_friction is not None else phi_f
    d_emb = q(embedment, "length", "embedment") if embedment is not None else tbase
    batter = tb_ - tt
    # weights (N/m) with lever arm from the toe edge and height of the centroid
    weights = [("base slab", g_c * width * tbase, width / 2, tbase / 2),
               ("stem (rectangle)", g_c * tt * hs, xt + tb_ - tt / 2, tbase + hs / 2),
               ("stem (batter)", g_c * batter * hs / 2, xt + 2 * batter / 3, tbase + hs / 3),
               ("soil on the heel", g_s * xh * hs, width - xh / 2, tbase + hs / 2)]
    weights = [w for w in weights if w[1] > 0]
    sum_w = sum(w[1] for w in weights)
    m_w = sum(w[1] * w[2] for w in weights)

    def ka(phi: float) -> float:
        return math.tan(math.radians(45 - phi / 2)) ** 2

    def thrusts(k: float) -> tuple[float, float]:
        return 0.5 * k * g_s * height ** 2, k * qs * height

    def bearing(n: float, m_net: float, h_force: float, gamma_r: float) -> dict:
        xr = m_net / n
        e = width / 2 - xr
        b_eff = width - 2 * abs(e)
        if b_eff <= 0:
            return {"e_m": e, "verified": False, "ratio": math.inf, "note": "resultant outside the base"}
        cap = bearing_capacity(B=b_eff, D=d_emb, phi=phi_f, c=foundation_c, gamma=foundation_gamma, V=n, H=h_force,
                               gamma_R=gamma_r)
        if abs(e) <= width / 6:
            p_max, p_min = n / width * (1 + 6 * abs(e) / width), n / width * (1 - 6 * abs(e) / width)
        else:
            p_max, p_min = 2 * n / (3 * (width / 2 - abs(e))), 0.0
        return {"N_kN": n / 1e3, "e_m": e, "in_middle_third": abs(e) <= width / 6, "B_eff_m": b_eff,
                "q_ult_kPa": min(c_["q_ult_kPa"] for c_ in cap["cases"].values()), "R_d_kN": cap["R_d_kN"],
                "ratio": n / (cap["R_d_kN"] * 1e3), "p_max_kPa": p_max / 1e3, "p_min_kPa": p_min / 1e3,
                "gamma_R": gamma_r}

    out: dict[str, Any] = {"base_width_m": width, "total_height_m": height,
                           "weights": [{"part": n, "W_kN_m": w / 1e3, "arm_m": x} for n, w, x, _ in weights],
                           "sum_weights_kN_m": sum_w / 1e3}
    # static: overturning EQU + M2 (tanφ/1.25), sliding and bearing A1 + M1 + R3 (Tab. 6.5.I: 1.1, 1.4)
    phi_m2 = math.degrees(math.atan(math.tan(math.radians(phi_b)) / 1.25))
    pg, pq = thrusts(ka(phi_m2))
    m_ov = 1.1 * pg * height / 3 + 1.5 * pq * height / 2
    m_st = 0.9 * m_w
    out["overturning"] = {"Ka_M2": ka(phi_m2), "M_destabilising_kNm_m": m_ov / 1e3,
                          "M_stabilising_kNm_m": m_st / 1e3, "ratio": m_ov / m_st,
                          "factors": "EQU: γG1 1.1 / 0.9, γQ 1.5; M2: tanφ / 1.25"}
    pg, pq = thrusts(ka(phi_b))
    h_d = 1.3 * pg + 1.5 * pq
    r_slide = sum_w * math.tan(math.radians(delta_b)) / 1.1
    out["sliding"] = {"Ka": ka(phi_b), "H_d_kN_m": h_d / 1e3, "R_d_kN_m": r_slide / 1e3, "ratio": h_d / r_slide,
                      "gamma_R": 1.1, "note": "passive resistance in front of the toe neglected"}
    m_ov_a1 = 1.3 * pg * height / 3 + 1.5 * pq * height / 2
    cases = [bearing(factor * sum_w, factor * m_w - m_ov_a1, h_d, 1.4) for factor in (1.0, 1.3)]
    out["bearing"] = max(cases, key=lambda c_: c_["ratio"])
    out["bearing"]["weights_factor"] = 1.0 if cases[0]["ratio"] >= cases[1]["ratio"] else 1.3
    # seismic pseudo-static (§7.11.6.2): all γ = 1, Mononobe-Okabe on the virtual back, inertia of wall and soil
    if kh:
        worst = None
        for sign in (1, -1):
            kvs = sign * kv
            k_ae = mononobe_okabe(phi_b, 0, 0, 0, kh, kvs)
            p_ae = 0.5 * (1 - kvs) * g_s * height ** 2 * k_ae
            pg_s, pq_s = thrusts(ka(phi_b))
            increment = max(p_ae - pg_s, 0)
            n = (1 - kvs) * sum_w
            inertia = kh * sum_w
            m_inertia = kh * sum(w * y for _, w, _, y in weights)
            m_dest = pg_s * height / 3 + increment * height / 2 + m_inertia
            h_e = pg_s + increment + inertia
            slide = n * math.tan(math.radians(delta_b)) / 1.0
            case = {"kv": kvs, "KAE": k_ae, "thrust_kN_m": (pg_s + increment) / 1e3,
                    "inertia_kN_m": inertia / 1e3,
                    "overturning_ratio": m_dest / ((1 - kvs) * m_w),
                    "sliding_ratio": h_e / slide,
                    "bearing": bearing(n, (1 - kvs) * m_w - m_dest, h_e, 1.2)}
            if worst is None or case["sliding_ratio"] > worst["sliding_ratio"]:
                worst = case
        worst["norm"] = ("NTC 2018 §7.11.6.2 (pseudo-static, Mononobe-Okabe; Tab. 7.11.III γR: bearing 1.2, "
                         "sliding 1.0); the seismic thrust increment at mid-height")
        worst["note"] = "the surcharge is taken with ψ2 = 0 in the seismic combination"
        out["seismic"] = worst
    warnings = []
    for key, label in (("overturning", "overturning"), ("sliding", "sliding")):
        if out[key]["ratio"] > 1:
            warnings.append(f"{label} NOT verified (ratio {out[key]['ratio']:.2f} > 1)")
    if out["bearing"]["ratio"] > 1:
        warnings.append(f"bearing capacity NOT verified (ratio {out['bearing']['ratio']:.2f} > 1)")
    if kh and (out["seismic"]["sliding_ratio"] > 1 or out["seismic"]["overturning_ratio"] > 1
               or out["seismic"]["bearing"]["ratio"] > 1):
        warnings.append("seismic checks NOT verified")
    if warnings:
        out["warnings"] = warnings
    out["check"] = {"method": "sum of the parts' weights equals the weights of the gross concrete and soil areas",
                    "agrees": abs(sum_w - (g_c * (width * tbase + (tt + tb_) / 2 * hs) + g_s * xh * hs))
                    <= 1e-6 * sum_w}
    out["norm"] = ("NTC 2018 §6.5.3.1.1 (EQU + M2 overturning; Approach 2 A1+M1+R3, Tab. 6.5.I γR 1.1 sliding, "
                   "1.4 bearing), §7.11.6 seismic")
    out["notes"] = ["Rankine thrust on the vertical through the heel end, horizontal backfill, drained, no water "
                    "behind the wall: provide drainage", "structural checks of stem and base slab not included",
                    PROFESSIONAL_NOTE]
    return out
