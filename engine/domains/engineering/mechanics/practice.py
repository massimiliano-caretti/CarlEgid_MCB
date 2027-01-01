"""
Workshop and plant practice: reliability (MTBF / MTTR / availability, series-parallel systems, Weibull analysis by
median-rank regression checked by maximum likelihood, FMEA risk priority numbers), metrology and quality (X̄-R
control charts, process capability Cp / Cpk / Pp / Ppk), sheet metal (bend allowance with a K-factor and the
DIN 6935 correction, flat length, air-bending force), machining (cutting speed / spindle speed, feed rate, material
removal rate, cutting power and time) and part cost, vehicle mechanics (speed per gear, tractive force, road-load
power, braking distance, engine displacement / mean piston speed / BMEP), tribology (Archard wear, PV of plain
bearings, oil viscosity at a temperature by the ASTM D341 Walther equation).

CNC programs, slicing and 3D-printing cost belong to the Digital Fabrication agent.
"""

from __future__ import annotations

import math
import re
from typing import Any, Sequence

import numpy as np

from engine.core.checks import unverified_check
from engine.domains.engineering.mechanics.units import G0, parse, q


class PracticeError(ValueError):
    pass


# --------------------------------------------------------------------------- #
# Reliability
# --------------------------------------------------------------------------- #

def availability(mtbf: Any, mttr: Any, mission_time: Any = None) -> dict:
    """A = MTBF / (MTBF + MTTR); constant failure rate λ = 1/MTBF; R(t) = exp(-t/MTBF)."""
    up, down = q(mtbf, "time", "mtbf"), q(mttr, "time", "mttr")
    out = {"availability": up / (up + down), "failure_rate_per_h": 3600 / up,
           "downtime_h_per_year": down / (up + down) * 8766}
    if mission_time is not None:
        out["reliability_at_t"] = math.exp(-q(mission_time, "time", "mission_time") / up)
    return out


def system_reliability(blocks: Sequence[Any]) -> dict:
    """Reliability of a block diagram: a number = one block; {"series": [...]} or {"parallel": [...]} nested."""
    def value(node: Any) -> float:
        if isinstance(node, (int, float)):
            if not 0 <= node <= 1:
                raise PracticeError("block reliabilities are between 0 and 1")
            return float(node)
        if isinstance(node, dict) and "series" in node:
            return float(np.prod([value(n) for n in node["series"]]))
        if isinstance(node, dict) and "parallel" in node:
            return 1 - float(np.prod([1 - value(n) for n in node["parallel"]]))
        raise PracticeError("each node is a number or {series: [...]} / {parallel: [...]}")

    return {"reliability": value({"series": list(blocks)})}


def weibull(times: Sequence[float], at: float | None = None) -> dict:
    """2-parameter Weibull of complete failure data: median-rank regression (Bernard), checked by MLE."""
    t = np.sort(np.asarray(times, dtype=float))
    n = t.size
    if n < 3 or np.any(t <= 0):
        raise PracticeError("give at least 3 positive failure times (censored data: use the 'reliability' library)")
    ranks = (np.arange(1, n + 1) - 0.3) / (n + 0.4)
    x, y = np.log(t), np.log(-np.log(1 - ranks))
    beta, intercept = np.polyfit(x, y, 1)
    eta = math.exp(-intercept / beta)
    r2 = float(np.corrcoef(x, y)[0, 1] ** 2)
    b = beta
    for _ in range(200):                                     # MLE for β (Newton on the profile equation)
        tb = t ** b
        g = np.sum(tb * x) / np.sum(tb) - 1 / b - x.mean()
        dg = (np.sum(tb * x * x) * np.sum(tb) - np.sum(tb * x) ** 2) / np.sum(tb) ** 2 + 1 / b ** 2
        step = g / dg
        b -= step
        if abs(step) < 1e-12:
            break
    eta_mle = float((np.sum(t ** b) / n) ** (1 / b))
    out = {"beta": float(beta), "eta": eta, "r_squared": r2, "mttf": eta * math.gamma(1 + 1 / beta),
           "B10_life": eta * (-math.log(0.9)) ** (1 / beta),
           "failure_mode": "infant mortality (β < 1)" if beta < 1 else ("random (β ≈ 1)" if beta < 1.2
                                                                        else "wear-out (β > 1)"),
           "check": {"method": "maximum likelihood estimate", "beta": float(b), "eta": eta_mle,
                     "agrees": abs(b - beta) <= 0.25 * beta and abs(eta_mle - eta) <= 0.1 * eta,
                     "note": "regression and MLE differ with few points; MLE is preferred for n > 15"}}
    if at is not None:
        out["reliability_at"] = math.exp(-(float(at) / eta) ** beta)
    return out


def fmea(rows: Sequence[dict]) -> dict:
    """RPN = S × O × D (1-10 each), sorted; severity ≥ 9 always flagged (whatever the RPN)."""
    out = []
    for row in rows:
        s, o, d = int(row["S"]), int(row["O"]), int(row["D"])
        if not all(1 <= v <= 10 for v in (s, o, d)):
            raise PracticeError("S, O, D are integers from 1 to 10")
        out.append({**row, "RPN": s * o * d, "safety_critical": s >= 9})
    out.sort(key=lambda r: (not r["safety_critical"], -r["RPN"]))
    return {"rows": out, "note": "AIAG-VDA 2019 replaces RPN with Action Priority tables; RPN kept for ranking"}


# --------------------------------------------------------------------------- #
# Quality
# --------------------------------------------------------------------------- #

CHART = {2: (1.880, 0, 3.267, 1.128), 3: (1.023, 0, 2.574, 1.693), 4: (0.729, 0, 2.282, 2.059),
         5: (0.577, 0, 2.114, 2.326), 6: (0.483, 0, 2.004, 2.534), 7: (0.419, 0.076, 1.924, 2.704),
         8: (0.373, 0.136, 1.864, 2.847), 9: (0.337, 0.184, 1.816, 2.970), 10: (0.308, 0.223, 1.777, 3.078)}


def xbar_r(subgroups: Sequence[Sequence[float]]) -> dict:
    """X̄-R control chart limits (A2, D3, D4) and the points beyond them."""
    data = [list(map(float, g)) for g in subgroups]
    size = len(data[0]) if data else 0
    if size not in CHART or any(len(g) != size for g in data) or len(data) < 2:
        raise PracticeError("subgroups of equal size 2-10, at least 2 of them")
    a2, d3, d4, d2 = CHART[size]
    means = [float(np.mean(g)) for g in data]
    ranges = [max(g) - min(g) for g in data]
    grand, rbar = float(np.mean(means)), float(np.mean(ranges))
    limits = {"xbar": {"CL": grand, "UCL": grand + a2 * rbar, "LCL": grand - a2 * rbar},
              "range": {"CL": rbar, "UCL": d4 * rbar, "LCL": d3 * rbar}}
    return {"limits": limits, "sigma_within": rbar / d2,
            "out_of_control": [i + 1 for i, (m, r) in enumerate(zip(means, ranges))
                               if not limits["xbar"]["LCL"] <= m <= limits["xbar"]["UCL"] or r > limits["range"]["UCL"]],
            "means": means, "ranges": ranges}


def capability(values: Sequence[float], lsl: float | None = None, usl: float | None = None,
               sigma_within: float | None = None) -> dict:
    """Pp / Ppk from the overall standard deviation; Cp / Cpk with the within-subgroup sigma when given."""
    x = np.asarray(values, dtype=float)
    if x.size < 2 or (lsl is None and usl is None):
        raise PracticeError("give the values and at least one specification limit")
    mean, s = float(x.mean()), float(x.std(ddof=1))

    def indices(sigma: float) -> tuple[float | None, float]:
        both = lsl is not None and usl is not None
        spread = (usl - lsl) / (6 * sigma) if both else None
        sides = [v for v in ((usl - mean) / (3 * sigma) if usl is not None else None,
                             (mean - lsl) / (3 * sigma) if lsl is not None else None) if v is not None]
        return spread, min(sides)

    pp, ppk = indices(s)
    out: dict[str, Any] = {"n": int(x.size), "mean": mean, "sd_overall": s, "Pp": pp, "Ppk": ppk}
    tail = 0.0
    for limit, sign in ((usl, 1), (lsl, -1)):
        if limit is not None:
            z = sign * (limit - mean) / s
            tail += 0.5 * math.erfc(z / math.sqrt(2))
    out["expected_ppm_out"] = tail * 1e6
    if sigma_within:
        out["Cp"], out["Cpk"] = indices(float(sigma_within))
    out["note"] = "assumes a stable process and normal data (check the control chart and a normality test)"
    return out


# --------------------------------------------------------------------------- #
# Sheet metal and machining
# --------------------------------------------------------------------------- #

def _omega(rpm: Any) -> float:
    """rad/s of a rotation speed; a bare number is in rpm, as the parameter says (it was read as rad/s, the defect
    fixed in aeronautics/propulsion.py) (review 2026-10-29)."""
    number, unit = parse(rpm)
    return q(rpm if unit else f"{number} rpm", "angular_velocity", "rpm")


def _din6935_k(radius: float, thickness: float) -> float:
    ratio = radius / thickness
    return 1.0 if ratio >= 5 else min(1.0, 0.65 + 0.5 * math.log10(ratio))


def bend(thickness: Any, radius: Any, angle: float = 90.0, k_factor: float | None = None,
         flats: Sequence[Any] | None = None, legs_outer: Sequence[Any] | None = None) -> dict:
    """
    Bend allowance BA = θ·(R + K·t) with the inner radius R; flat length from the straight parts (flats) or from the
    outer leg dimensions (legs_outer, all bends equal). K-factor default from DIN 6935 (k/2).
    """
    t, r = q(thickness, "length", "thickness"), q(radius, "length", "radius")
    theta = math.radians(float(angle))
    din_k = _din6935_k(r, t) / 2
    k = float(k_factor) if k_factor is not None else din_k
    ba = theta * (r + k * t)
    ossb = math.tan(theta / 2) * (r + t)
    out: dict[str, Any] = {"K_factor": k, "K_factor_DIN6935": din_k, "bend_allowance_mm": ba * 1e3,
                           "bend_deduction_mm": (2 * ossb - ba) * 1e3}
    if flats is not None:
        straight = [q(v, "length", "flat") for v in flats]
        out["flat_length_mm"] = (sum(straight) + ba * (len(straight) - 1)) * 1e3
    if legs_outer is not None:
        legs = [q(v, "length", "leg") for v in legs_outer]
        out["flat_length_mm"] = (sum(legs) - (2 * ossb - ba) * (len(legs) - 1)) * 1e3
    if r < t:
        out["warning"] = "inner radius below the thickness: check the material's minimum bend radius"
    return out


def bending_force(thickness: Any, length: Any, uts: Any, die_opening: Any = None) -> dict:
    """Air bending force F ≈ 1.33·Rm·L·t²/V (rule of thumb; V default 8·t)."""
    t, span = q(thickness, "length", "thickness"), q(length, "length", "length")
    rm = q(uts, "stress", "uts")
    v = q(die_opening, "length", "die_opening") if die_opening is not None else 8 * t
    return {"force_kN": 1.33 * rm * span * t * t / v / 1e3, "die_opening_mm": v * 1e3,
            "inner_radius_approx_mm": v / 6 * 1e3, "note": "estimate; the press brake's tables prevail"}


def cutting(diameter: Any, cutting_speed: Any = None, rpm: Any = None, feed_per_tooth: Any = None, teeth: int = 1,
            feed_per_rev: Any = None, depth: Any = None, width: Any = None, length: Any = None,
            specific_force: Any = None, process: str = "milling") -> dict:
    """n = Vc/(π·D), feed rate, MRR (milling ae·ap·vf, turning Vc·f·ap), cutting power Pc = MRR·kc, time."""
    d = q(diameter, "length", "diameter")
    if cutting_speed is not None:
        vc = q(cutting_speed, "velocity", "cutting_speed")
        n = vc / (math.pi * d)
    elif rpm is not None:
        n = _omega(rpm) / (2 * math.pi)
        vc = math.pi * d * n
    else:
        raise PracticeError("give cutting_speed (e.g. '200 m/min') or rpm")
    out: dict[str, Any] = {"rpm": n * 60, "cutting_speed_m_min": vc * 60}
    if feed_per_tooth is not None:
        vf = q(feed_per_tooth, "length", "feed_per_tooth") * int(teeth) * n
    elif feed_per_rev is not None:
        vf = q(feed_per_rev, "length", "feed_per_rev") * n
    else:
        vf = None
    if vf is not None:
        out["feed_rate_mm_min"] = vf * 60e3
        if length is not None:
            out["time_min"] = q(length, "length", "length") / vf / 60
    if depth is not None:
        ap = q(depth, "length", "depth")
        if process == "turning" and feed_per_rev is not None:
            mrr = vc * q(feed_per_rev, "length", "feed_per_rev") * ap
        elif width is not None and vf is not None:
            mrr = q(width, "length", "width") * ap * vf
        else:
            mrr = None
        if mrr is not None:
            out["MRR_cm3_min"] = mrr * 60e6
            if specific_force is not None:
                out["cutting_power_kW"] = mrr * q(specific_force, "stress", "specific_force") / 1e3
    return out


def part_cost(volume: Any = None, mass: Any = None, density: Any = "7850 kg/m3", price_per_kg: float = 0.0,
              scrap_percent: float = 0.0, machine_time: Any = "0 min", machine_rate_per_h: float = 0.0,
              setup_time: Any = "0 min", batch: int = 1, extra_per_part: float = 0.0) -> dict:
    """Material + machining + setup shared over the batch (+ extra per part: treatments, purchased items)."""
    if mass is not None:
        m = q(mass, "mass", "mass")
    elif volume is not None:
        m = q(volume, "volume", "volume") * q(density, "density", "density")
    else:
        raise PracticeError("give the stock volume or mass")
    material = m * (1 + float(scrap_percent) / 100) * float(price_per_kg)
    run = q(machine_time, "time", "machine_time") / 3600 * float(machine_rate_per_h)
    setup = q(setup_time, "time", "setup_time") / 3600 * float(machine_rate_per_h) / max(1, int(batch))
    total = material + run + setup + float(extra_per_part)
    return {"stock_mass_kg": m, "material": material, "machining": run, "setup_share": setup,
            "extra": float(extra_per_part), "per_part": total, "batch_total": total * max(1, int(batch)),
            "note": "currency of the prices given; overheads and margin not included"}


# --------------------------------------------------------------------------- #
# Vehicles
# --------------------------------------------------------------------------- #

def tyre_diameter(size: str) -> float:
    """'205/55 R16' -> outer diameter in m."""
    match = re.search(r"(\d{3})\s*/\s*(\d{2})\s*[A-Z]*\s*(\d{2})", size.upper())
    if not match:
        raise PracticeError("tyre size like 205/55 R16")
    width, aspect, rim = map(float, match.groups())
    return (rim * 25.4 + 2 * width * aspect / 100) / 1e3


def vehicle(gear_ratios: Sequence[float], final_drive: float, tyre: str | None = None, wheel_diameter: Any = None,
            rpm: Any = "3000 rpm", torque: Any = None, efficiency: float = 0.9, mass: Any = None,
            crr: float = 0.012, cd: float | None = None, frontal_area: Any = None, speed: Any = None,
            grade_percent: float = 0.0, air_density: float = 1.2) -> dict:
    """Speed per gear at an engine speed, wheel force per gear, road-load power at a speed."""
    dia = tyre_diameter(tyre) if tyre else q(wheel_diameter, "length", "wheel_diameter")
    radius = dia / 2 * 0.97                                  # dynamic rolling radius ≈ 97 % of the free radius
    omega = _omega(rpm)
    t = q(torque, "torque", "torque") if torque is not None else None
    gears = []
    for i, ratio in enumerate(gear_ratios):
        total = float(ratio) * float(final_drive)
        row = {"gear": i + 1, "overall_ratio": total, "speed_km_h": omega / total * radius * 3.6}
        if t is not None:
            row["wheel_force_kN"] = t * total * efficiency / radius / 1e3
        gears.append(row)
    out: dict[str, Any] = {"rolling_radius_m": radius, "gears": gears}
    if speed is not None and mass is not None:
        v = q(speed, "velocity", "speed")
        m = q(mass, "mass", "mass")
        slope = math.atan(float(grade_percent) / 100)
        rolling = crr * m * G0 * math.cos(slope)
        aero = 0.5 * air_density * float(cd) * q(frontal_area, "area", "frontal_area") * v * v if cd else 0.0
        climb = m * G0 * math.sin(slope)
        out["road_load"] = {"rolling_N": rolling, "aero_N": aero, "grade_N": climb,
                            "power_at_wheels_kW": (rolling + aero + climb) * v / 1e3,
                            "engine_power_kW": (rolling + aero + climb) * v / 1e3 / efficiency}
    return out


def braking(speed: Any, friction: float = 0.7, reaction_time: Any = "1 s", grade_percent: float = 0.0) -> dict:
    """Stopping distance: reaction distance + v²/(2·g·(μ·cos α + sin α)) (downhill: negative grade)."""
    v = q(speed, "velocity", "speed")
    slope = math.atan(float(grade_percent) / 100)
    decel = G0 * (friction * math.cos(slope) + math.sin(slope))
    if decel <= 0:
        raise PracticeError("the vehicle cannot stop on this slope with this friction")
    reaction = v * q(reaction_time, "time", "reaction_time")
    return {"reaction_m": reaction, "braking_m": v * v / (2 * decel), "total_m": reaction + v * v / (2 * decel),
            "deceleration_m_s2": decel}


def engine(bore: Any, stroke: Any, cylinders: int, rpm: Any = None, torque: Any = None, four_stroke: bool = True) -> dict:
    """Displacement, mean piston speed, power from torque, BMEP."""
    b, s = q(bore, "length", "bore"), q(stroke, "length", "stroke")
    vd = math.pi / 4 * b * b * s * int(cylinders)
    out: dict[str, Any] = {"displacement_cc": vd * 1e6, "bore_stroke_ratio": b / s}
    if rpm is not None:
        omega = _omega(rpm)
        out["mean_piston_speed_m_s"] = 2 * s * omega / (2 * math.pi)
        if torque is not None:
            t = q(torque, "torque", "torque")
            out["power_kW"] = t * omega / 1e3
            out["power_CV"] = t * omega / 735.49875
    if torque is not None:
        t = q(torque, "torque", "torque")
        out["bmep_bar"] = (4 if four_stroke else 2) * math.pi * t / vd / 1e5
    return out


# --------------------------------------------------------------------------- #
# Tribology
# --------------------------------------------------------------------------- #

def archard(load: Any, distance: Any, hardness: Any, k: float) -> dict:
    """Archard wear volume V = k·F·s/H (k dimensionless, H the hardness of the softer surface as a pressure)."""
    f, s, h = q(load, "force", "load"), q(distance, "length", "distance"), q(hardness, "stress", "hardness")
    return {"wear_volume_mm3": float(k) * f * s / h * 1e9}


def plain_bearing(load: Any, d: Any, length: Any, speed: Any, pv_limit: Any = None) -> dict:
    """Plain bearing: p = F/(d·L), v = π·d·n, PV value (compare with the bushing maker's limit)."""
    f, dia, span = q(load, "force", "load"), q(d, "length", "d"), q(length, "length", "length")
    v = q(speed, "angular_velocity", "speed") * dia / 2
    p = f / (dia * span)
    out = {"pressure_MPa": p / 1e6, "sliding_speed_m_s": v, "PV_MPa_m_s": p * v / 1e6}
    if pv_limit is not None:
        out["PV_utilisation"] = p * v / q(pv_limit, "stress", "pv_limit")
    return out


def oil_viscosity(nu_40: float, nu_100: float, temperature: Any) -> dict:
    """Kinematic viscosity (cSt) at a temperature from the 40 and 100 °C values (ASTM D341 Walther equation)."""
    t = q(temperature, "temperature", "temperature")

    def z(nu: float) -> float:
        return math.log10(math.log10(nu + 0.7))

    t1, t2 = 313.15, 373.15
    b = (z(nu_40) - z(nu_100)) / (math.log10(t2) - math.log10(t1))
    a = z(nu_40) + b * math.log10(t1)
    nu = 10 ** (10 ** (a - b * math.log10(t))) - 0.7
    # The line passes through the two given points by construction: reading one back would prove nothing
    return {"nu_cSt": nu, "check": unverified_check("Walther line through the 40 and 100 °C values; no second "
                                                    "method")}
