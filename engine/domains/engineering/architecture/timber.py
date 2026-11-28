"""
Timber structures (NTC 2018 §4.4 with Eurocode 5):

  timber_material  strength classes of EN 338 (solid softwood C16-C30) and EN 14080 (glulam GL24h-GL32h)
  timber_beam      simply supported rectangular beam under uniform permanent (G1, G2) and variable (Q) loads:
                   ULS bending and shear with kmod (service class, shortest load duration), γM (NTC Tab. 4.4.III),
                   kh (size effect), kcr; SLS instantaneous and final deflections with kdef and ψ2
  clt_panel        cross-laminated timber (X-LAM / CLT) floor panel spanning one way: effective bending stiffness of
                   the longitudinal layers by the γ-method (rolling shear of the cross layers, EC5 Annex B adapted),
                   bending stress and deflection under a uniform load; the net (rigid) stiffness as the check bound

Lengths as "4.5 m", loads per metre ("2.5 kN/m") for beams and per square metre ("2 kN/m2") for panels.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

from engine.core.checks import unverified_check
from engine.domains.engineering.architecture import PROFESSIONAL_NOTE, ArchitectureError
from engine.domains.engineering.mechanics.units import q

# class -> (fm,k, ft,0,k, fc,0,k, fv,k MPa, E0,mean, E0,05 MPa, ρk kg/m³, kind)
MATERIALS = {
    "C16": (16, 8.5, 17, 3.2, 8000, 5400, 310, "solid"), "C20": (20, 11.5, 19, 3.6, 9500, 6400, 330, "solid"),
    "C24": (24, 14.5, 21, 4.0, 11000, 7400, 350, "solid"), "C30": (30, 19.0, 24, 4.0, 12000, 8000, 380, "solid"),
    "GL24h": (24, 19.2, 24, 3.5, 11500, 9600, 385, "glulam"),
    "GL28h": (28, 22.3, 28, 3.5, 12600, 10500, 425, "glulam"),
    "GL32h": (32, 25.6, 32, 3.5, 14200, 11800, 440, "glulam"),
}
GAMMA_M = {"solid": 1.50, "glulam": 1.45, "clt": 1.45, "lvl": 1.40}       # NTC 2018 Tab. 4.4.III, column A
# kmod (solid, glulam, CLT, LVL): service class -> duration -> value (NTC Tab. 4.4.IV)
KMOD = {1: {"permanent": 0.60, "long": 0.70, "medium": 0.80, "short": 0.90, "instantaneous": 1.10},
        2: {"permanent": 0.60, "long": 0.70, "medium": 0.80, "short": 0.90, "instantaneous": 1.10},
        3: {"permanent": 0.50, "long": 0.55, "medium": 0.65, "short": 0.70, "instantaneous": 0.90}}
KDEF = {"solid": {1: 0.60, 2: 0.80, 3: 2.00}, "glulam": {1: 0.60, 2: 0.80, 3: 2.00}, "clt": {1: 0.80, 2: 1.00}}
DURATIONS = ("permanent", "long", "medium", "short", "instantaneous")


def timber_material(name: str) -> dict:
    key = next((k for k in MATERIALS if k.lower() == str(name).strip().lower()), None)
    if key is None:
        raise ArchitectureError(f"strength class: one of {', '.join(MATERIALS)}")
    fm, ft, fc, fv, e0, e05, rho, kind = MATERIALS[key]
    return {"class": key, "kind": kind, "fm_k_MPa": fm, "ft0_k_MPa": ft, "fc0_k_MPa": fc, "fv_k_MPa": fv,
            "E0_mean_MPa": e0, "E0_05_MPa": e05, "G_mean_MPa": e0 / 16, "rho_k_kg_m3": rho,
            "norm": "EN 338:2016 (solid softwood) / EN 14080:2013 (glulam)"}


def timber_beam(span: Any, b: Any, h: Any, material: str = "C24", G1: Any = "0 kN/m", G2: Any = "0 kN/m",
                Q: Any = "0 kN/m", service_class: int = 1, Q_duration: str = "medium", psi2: float = 0.3,
                limit_inst: float = 300, limit_final: float = 250) -> dict:
    """Simply supported rectangular timber beam, uniform loads (self-weight included in G1 by the user)."""
    length = q(span, "length", "span")
    bw, hh = q(b, "length", "b"), q(h, "length", "h")
    mat = timber_material(material)
    kind = mat["kind"]
    try:
        cls = int(service_class)
        kdef = KDEF[kind][cls]
    except (KeyError, ValueError):
        raise ArchitectureError("service class 1, 2 or 3") from None
    if Q_duration not in DURATIONS:
        raise ArchitectureError(f"Q_duration: one of {', '.join(DURATIONS)}")
    g1, g2, qq = (q(v, "linear_load", n) for v, n in ((G1, "G1"), (G2, "G2"), (Q, "Q")))
    duration = Q_duration if qq > 0 else "permanent"
    kmod = KMOD[cls][duration]
    gm = GAMMA_M[kind]
    h_mm = hh * 1e3
    if kind == "solid" and h_mm < 150:
        kh = min((150 / h_mm) ** 0.2, 1.3)
    elif kind == "glulam" and h_mm < 600:
        kh = min((600 / h_mm) ** 0.1, 1.1)
    else:
        kh = 1.0
    w_uls = 1.3 * g1 + 1.5 * g2 + 1.5 * qq
    m_ed = w_uls * length ** 2 / 8
    v_ed = w_uls * length / 2
    area, modulus, inertia = bw * hh, bw * hh ** 2 / 6, bw * hh ** 3 / 12
    sigma = m_ed / modulus / 1e6
    fmd = kmod * kh * mat["fm_k_MPa"] / gm
    kcr = 0.67
    tau = 1.5 * v_ed / (kcr * area) / 1e6
    fvd = kmod * mat["fv_k_MPa"] / gm
    e = mat["E0_mean_MPa"] * 1e6
    def deflection(w: float) -> float:
        return 5 * w * length ** 4 / (384 * e * inertia)
    w_g, w_q = deflection(g1 + g2), deflection(qq)
    w_fin = w_g * (1 + kdef) + w_q * (1 + psi2 * kdef)
    out = {"material": mat["class"], "service_class": cls, "load_duration": duration, "kmod": kmod, "gamma_M": gm,
           "kh": kh, "kdef": kdef,
           "ULS": {"w_d_kN_m": w_uls / 1e3, "M_Ed_kNm": m_ed / 1e3, "V_Ed_kN": v_ed / 1e3,
                   "sigma_m_d_MPa": sigma, "f_m_d_MPa": fmd, "bending_ratio": sigma / fmd,
                   "tau_d_MPa": tau, "f_v_d_MPa": fvd, "shear_ratio": tau / fvd, "kcr": kcr},
           "SLS": {"w_inst_G_mm": w_g * 1e3, "w_inst_Q_mm": w_q * 1e3, "w_fin_mm": w_fin * 1e3,
                   "limit_inst_Q_mm": length / limit_inst * 1e3, "limit_fin_mm": length / limit_final * 1e3},
           # M = V·L/4 is wL²/8 = (wL/2)·L/4: the same closed forms, not a verification
           "check": unverified_check("simply supported beam closed forms; no second method"),
           "norm": "NTC 2018 §4.4.6 (kmod Tab. 4.4.IV, γM Tab. 4.4.III), §4.4.7 (kdef Tab. 4.4.V), EC5 §3.2-3.3 "
                   "(kh), §6.1.6-6.1.7 (bending, shear with kcr = 0.67), §7.2 (deflections)",
           "notes": ["ULS combination 1.3·G1 + 1.5·G2 + 1.5·Q; lateral-torsional stability (kcrit) and bearing at "
                     "the supports not checked", "deflection limits L/" + f"{limit_inst:g} (Q, instantaneous) and L/"
                     f"{limit_final:g} (final) chosen by the designer", PROFESSIONAL_NOTE]}
    warnings = []
    if sigma > fmd:
        warnings.append("bending NOT verified (σm,d > fm,d)")
    if tau > fvd:
        warnings.append("shear NOT verified (τd > fv,d)")
    if w_q > length / limit_inst:
        warnings.append(f"instantaneous deflection under Q above L/{limit_inst:g}")
    if w_fin > length / limit_final:
        warnings.append(f"final deflection above L/{limit_final:g}")
    if warnings:
        out["warnings"] = warnings
    return out


def clt_panel(layers: Sequence[dict], span: Any, G1: Any = "0 kN/m2", G2: Any = "0 kN/m2", Q: Any = "2 kN/m2",
              E0: Any = "11000 MPa", G_rolling: Any = "50 MPa", fm_k: Any = "24 MPa", service_class: int = 1,
              Q_duration: str = "medium", psi2: float = 0.3, width: Any = "1 m") -> dict:
    """
    One-way CLT floor: layers [{thickness, orientation: 0 (along the span) | 90}] from top to bottom, symmetric
    lay-ups. EI_eff by the γ-method: each outer longitudinal layer is connected to the central one through the
    cross layers between them (γi = 1 / (1 + π²·E·Ai·t_cross / (G_R·b·L²))).
    """
    if not layers:
        raise ArchitectureError("give the layers from top to bottom: [{thickness, orientation}]")
    length, bw = q(span, "length", "span"), q(width, "length", "width")
    e, g_r = q(E0, "stress", "E0"), q(G_rolling, "stress", "G rolling")
    rows, z = [], 0.0
    for layer in layers:
        t = q(layer.get("thickness"), "length", "layer thickness")
        orientation = int(float(layer.get("orientation", 0))) % 180
        if orientation not in (0, 90):
            raise ArchitectureError("orientation 0 (along the span) or 90 (across)")
        rows.append({"t": t, "o": orientation, "z_top": z})
        z += t
    total = z
    longitudinal = [i for i, r in enumerate(rows) if r["o"] == 0]
    if not longitudinal:
        raise ArchitectureError("no layer along the span")
    centre = total / 2
    reference = min(longitudinal, key=lambda i: abs(rows[i]["z_top"] + rows[i]["t"] / 2 - centre))
    ei_eff = ei_rigid = 0.0
    details = []
    for i in longitudinal:
        r = rows[i]
        a_i = bw * r["t"]
        zc = r["z_top"] + r["t"] / 2
        between = rows[min(i, reference) + 1:max(i, reference)]
        t_cross = sum(x["t"] for x in between if x["o"] == 90)
        gamma = 1.0 if i == reference or t_cross == 0 else 1 / (1 + math.pi ** 2 * e * a_i * t_cross /
                                                                (g_r * bw * length ** 2))
        details.append({"layer": i + 1, "thickness_mm": r["t"] * 1e3, "gamma": gamma})
        r["gamma"], r["a"], r["zc"] = gamma, a_i, zc
    # neutral axis of the γ-weighted section, then the stiffness
    na = sum(rows[i]["gamma"] * rows[i]["a"] * rows[i]["zc"] for i in longitudinal) / \
        sum(rows[i]["gamma"] * rows[i]["a"] for i in longitudinal)
    na_rigid = sum(rows[i]["a"] * rows[i]["zc"] for i in longitudinal) / sum(rows[i]["a"] for i in longitudinal)
    for i in longitudinal:
        r = rows[i]
        own = bw * r["t"] ** 3 / 12
        ei_eff += e * (own + r["gamma"] * r["a"] * (r["zc"] - na) ** 2)
        ei_rigid += e * (own + r["a"] * (r["zc"] - na_rigid) ** 2)
    g1, g2, qq = (q(v, "stress", n) * bw for v, n in ((G1, "G1"), (G2, "G2"), (Q, "Q")))
    w_uls = 1.3 * g1 + 1.5 * g2 + 1.5 * qq
    m_ed = w_uls * length ** 2 / 8
    outer_layer = max(longitudinal, key=lambda i: abs(rows[i]["zc"] - na) + rows[i]["t"] / 2)
    sigma = m_ed / ei_eff * e * (rows[outer_layer]["gamma"] * abs(rows[outer_layer]["zc"] - na)
                                 + rows[outer_layer]["t"] / 2) / 1e6
    cls = int(service_class)
    if Q_duration not in DURATIONS:
        raise ArchitectureError(f"Q_duration: one of {', '.join(DURATIONS)}")
    kmod = KMOD.get(cls, KMOD[1])[Q_duration if qq > 0 else "permanent"]
    fmd = kmod * q(fm_k, "stress", "fm,k") / 1e6 / GAMMA_M["clt"]
    kdef = KDEF["clt"].get(cls)
    if kdef is None:
        raise ArchitectureError("CLT is used in service classes 1 and 2 only (EN 16351)")
    def deflection(w: float) -> float:
        return 5 * w * length ** 4 / (384 * ei_eff)
    w_g, w_q = deflection(g1 + g2), deflection(qq)
    out = {"thickness_mm": total * 1e3, "layers": details, "EI_eff_kNm2_per_width": ei_eff / 1e3,
           "EI_rigid_kNm2_per_width": ei_rigid / 1e3, "neutral_axis_from_top_mm": na * 1e3,
           "ULS": {"M_Ed_kNm": m_ed / 1e3, "sigma_m_d_MPa": sigma, "f_m_d_MPa": fmd, "bending_ratio": sigma / fmd,
                   "kmod": kmod, "gamma_M": GAMMA_M["clt"]},
           "SLS": {"w_inst_G_mm": w_g * 1e3, "w_inst_Q_mm": w_q * 1e3,
                   "w_fin_mm": (w_g * (1 + kdef) + w_q * (1 + psi2 * kdef)) * 1e3, "kdef": kdef},
           "check": {"method": "γ-method stiffness <= rigid (Steiner) stiffness of the longitudinal layers",
                     "agrees": ei_eff <= ei_rigid * (1 + 1e-9), "ratio": ei_eff / ei_rigid},
           "norm": "EC5 Annex B (γ-method adapted to CLT), NTC 2018 §4.4 (γM 1.45, kmod, kdef), EN 16351",
           "notes": ["rolling shear stress, vibrations (EC5 §7.3) and fire resistance not checked here",
                     PROFESSIONAL_NOTE]}
    if sigma > fmd:
        out["warnings"] = ["bending NOT verified (σm,d > fm,d)"]
    return out
