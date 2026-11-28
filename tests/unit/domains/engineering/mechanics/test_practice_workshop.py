"""
L5.3c: engine/domains/engineering/mechanics/practice.py against hand-computed values: availability and block
reliability, Weibull fitted on exact median-rank data, FMEA ordering, X-bar/R limits (A2, D3, D4 tables), Cp / Pp,
bend allowance (DIN 6935 K-factor), air-bending force, cutting data, part cost, tyre / gear / road-load / braking /
engine figures, Archard wear, plain bearing PV and the Walther oil line; plus the error paths.
"""

from __future__ import annotations

import math

import pytest

from engine.domains.engineering.mechanics import practice
from engine.domains.engineering.mechanics.practice import PracticeError

G = 9.80665
approx = pytest.approx


# --------------------------------------------------------------------------- #
# Reliability
# --------------------------------------------------------------------------- #

def test_availability():
    # A = 1000 / 1010; λ = 1/1000 per h; downtime 10/1010 · 8766 h; R(100 h) = e^-0.1
    out = practice.availability("1000 h", "10 h", mission_time="100 h")
    assert out["availability"] == approx(1000 / 1010) and out["failure_rate_per_h"] == approx(0.001)
    assert out["downtime_h_per_year"] == approx(86.79, rel=1e-3) and out["reliability_at_t"] == approx(math.exp(-0.1))
    assert "reliability_at_t" not in practice.availability("1000 h", "10 h")


def test_system_reliability_series_parallel():
    # 0.9 in series with two 0.8 in parallel: 0.9 · (1 - 0.2²) = 0.864
    assert practice.system_reliability([0.9, {"parallel": [0.8, 0.8]}])["reliability"] == approx(0.864)
    nested = practice.system_reliability([{"parallel": [{"series": [0.9, 0.9]}, 0.5]}])
    assert nested["reliability"] == approx(1 - (1 - 0.81) * 0.5)
    with pytest.raises(PracticeError, match="between 0 and 1"):
        practice.system_reliability([1.5])
    with pytest.raises(PracticeError, match="each node"):
        practice.system_reliability(["x"])


def _weibull_times(beta: float, eta: float, n: int) -> list[float]:
    """Failure times lying exactly on the Bernard median ranks of a Weibull(β, η)."""
    ranks = [(i - 0.3) / (n + 0.4) for i in range(1, n + 1)]
    return [eta * (-math.log(1 - f)) ** (1 / beta) for f in ranks]


def test_weibull_recovers_the_parameters():
    out = practice.weibull(_weibull_times(2.0, 1000.0, 10), at=500)
    assert out["beta"] == approx(2.0) and out["eta"] == approx(1000.0) and out["r_squared"] == approx(1.0)
    # MTTF = η·Γ(1 + 1/β) = 886.2; B10 = η·(-ln 0.9)^(1/β) = 324.6; R(500) = exp(-(0.5)²)
    assert out["mttf"] == approx(886.227, rel=1e-5) and out["B10_life"] == approx(324.59, rel=1e-4)
    assert out["reliability_at"] == approx(math.exp(-0.25)) and out["failure_mode"].startswith("wear-out")
    assert out["check"]["agrees"]
    assert practice.weibull(_weibull_times(0.6, 100.0, 8))["failure_mode"].startswith("infant")
    assert practice.weibull(_weibull_times(1.1, 100.0, 8))["failure_mode"].startswith("random")
    with pytest.raises(PracticeError, match="at least 3"):
        practice.weibull([10, 20])


def test_fmea_orders_safety_first_then_rpn():
    out = practice.fmea([{"mode": "a", "S": 5, "O": 5, "D": 5}, {"mode": "b", "S": 9, "O": 1, "D": 1},
                         {"mode": "c", "S": 8, "O": 8, "D": 8}])
    assert [r["mode"] for r in out["rows"]] == ["b", "c", "a"]
    assert [r["RPN"] for r in out["rows"]] == [9, 512, 125] and out["rows"][0]["safety_critical"]
    with pytest.raises(PracticeError, match="1 to 10"):
        practice.fmea([{"S": 11, "O": 1, "D": 1}])


# --------------------------------------------------------------------------- #
# Quality
# --------------------------------------------------------------------------- #

def test_xbar_r_limits_and_out_of_control():
    groups = [[10, 11, 9, 10, 10], [10, 12, 8, 10, 10], [11, 10, 10, 9, 10], [13, 13, 13, 13, 13]]
    out = practice.xbar_r(groups)
    # X̿ = 10.75, R̄ = 2; n = 5: A2 0.577, D4 2.114, d2 2.326
    assert out["limits"]["xbar"]["CL"] == approx(10.75) and out["limits"]["xbar"]["UCL"] == approx(10.75 + 1.154)
    assert out["limits"]["range"]["UCL"] == approx(4.228) and out["limits"]["range"]["LCL"] == 0
    assert out["sigma_within"] == approx(2 / 2.326) and out["out_of_control"] == [4]
    with pytest.raises(PracticeError, match="equal size"):
        practice.xbar_r([[1, 2], [1, 2, 3]])
    with pytest.raises(PracticeError):
        practice.xbar_r([[1, 2]])


def test_capability_indices():
    # mean 10, s 1, limits 7 / 13: Pp = 6/6 = 1, Ppk = 1; two tails beyond 3σ: 2699.8 ppm; σw 0.5 -> Cp = Cpk = 2
    out = practice.capability([9, 10, 11], lsl=7, usl=13, sigma_within=0.5)
    assert out["Pp"] == approx(1) and out["Ppk"] == approx(1) and out["expected_ppm_out"] == approx(2699.8, rel=1e-4)
    assert out["Cp"] == approx(2) and out["Cpk"] == approx(2)
    upper = practice.capability([9, 10, 11], usl=12)
    assert upper["Pp"] is None and upper["Ppk"] == approx(2 / 3) and "Cp" not in upper
    with pytest.raises(PracticeError, match="specification limit"):
        practice.capability([9, 10, 11])


# --------------------------------------------------------------------------- #
# Sheet metal and machining
# --------------------------------------------------------------------------- #

def test_bend_allowance_and_flat_length():
    # t = R = 2 mm, 90°: DIN 6935 k = 0.65 + 0.5·log10(1) = 0.65 -> K = 0.325; BA = π/2·(2 + 0.325·2) = 4.1626 mm;
    # OSSB = tan 45°·(R + t) = 4 mm, BD = 8 - 4.1626 = 3.8374 mm
    out = practice.bend("2 mm", "2 mm", flats=["20 mm", "30 mm"])
    assert out["K_factor"] == approx(0.325) and out["bend_allowance_mm"] == approx(math.pi / 2 * 2.65)
    assert out["bend_deduction_mm"] == approx(8 - math.pi / 2 * 2.65) and out["flat_length_mm"] == approx(54.1626,
                                                                                                          rel=1e-5)
    legs = practice.bend("2 mm", "2 mm", legs_outer=["22 mm", "32 mm"])
    assert legs["flat_length_mm"] == approx(54 - (8 - math.pi / 2 * 2.65))
    assert practice.bend("1 mm", "10 mm")["K_factor_DIN6935"] == 0.5                  # R/t >= 5 -> k = 1
    tight = practice.bend("2 mm", "1 mm", k_factor=0.4)
    assert tight["K_factor"] == 0.4 and "minimum bend radius" in tight["warning"]


def test_bending_force_rule_of_thumb():
    # F = 1.33·Rm·L·t²/V: 1.33·400 MPa·1 m·(2 mm)²/16 mm = 133 kN; inner radius ≈ V/6
    out = practice.bending_force("2 mm", "1 m", "400 MPa")
    assert out["force_kN"] == approx(133) and out["die_opening_mm"] == approx(16)
    assert out["inner_radius_approx_mm"] == approx(16 / 6)
    assert practice.bending_force("2 mm", "1 m", "400 MPa", die_opening="12 mm")["force_kN"] == approx(133 * 16 / 12)


def test_cutting_milling():
    # Ø10 at 100 m/min: n = 100/(π·0.01) = 3183 rpm; fz 0.05 × 4 teeth: vf = 636.6 mm/min; 100 mm in 0.157 min;
    # ae 5 × ap 2 × vf = 6366 mm³/min; kc 2000 N/mm²: Pc = 6.366e-6/60 m³/s · 2e9 Pa = 0.212 kW
    out = practice.cutting("10 mm", cutting_speed="100 m/min", feed_per_tooth="0.05 mm", teeth=4, length="100 mm",
                           depth="2 mm", width="5 mm", specific_force="2000 N/mm2")
    n = 100 / (math.pi * 0.01)
    assert out["rpm"] == approx(n) and out["feed_rate_mm_min"] == approx(0.2 * n)
    assert out["time_min"] == approx(100 / (0.2 * n)) and out["MRR_cm3_min"] == approx(10 * 0.2 * n / 1000)
    assert out["cutting_power_kW"] == approx(10 * 0.2 * n * 1e-9 / 60 * 2e9 / 1e3)
    # milling depth without a width: no MRR
    assert "MRR_cm3_min" not in practice.cutting("10 mm", rpm=1000, feed_per_tooth="0.05 mm", depth="2 mm")


def test_cutting_turning_and_bare_rpm():
    # a bare 1000 is rpm: Vc = π·0.05·1000 = 157.08 m/min
    assert practice.cutting("50 mm", rpm=1000)["cutting_speed_m_min"] == approx(157.08, rel=1e-5)
    # turning: MRR = Vc·f·ap = 200 m/min · 0.2 mm · 1 mm = 40 cm³/min; feed 0.2 mm/rev · n
    out = practice.cutting("50 mm", cutting_speed="200 m/min", feed_per_rev="0.2 mm", depth="1 mm",
                           process="turning")
    assert out["MRR_cm3_min"] == approx(40) and out["feed_rate_mm_min"] == approx(0.2 * 200 / (math.pi * 0.05))
    with pytest.raises(PracticeError, match="cutting_speed"):
        practice.cutting("10 mm")


def test_part_cost():
    # 1 l of steel = 7.85 kg; ×1.1 scrap × 2/kg = 17.27; 30 min at 60/h = 30; 60 min setup / 10 parts = 6; +5
    out = practice.part_cost(volume="1 l", price_per_kg=2, scrap_percent=10, machine_time="30 min",
                             machine_rate_per_h=60, setup_time="60 min", batch=10, extra_per_part=5)
    assert out["stock_mass_kg"] == approx(7.85) and out["material"] == approx(17.27)
    assert out["machining"] == approx(30) and out["setup_share"] == approx(6) and out["per_part"] == approx(58.27)
    assert out["batch_total"] == approx(582.7)
    assert practice.part_cost(mass="2 kg", price_per_kg=3)["per_part"] == approx(6)
    with pytest.raises(PracticeError, match="volume or mass"):
        practice.part_cost()


# --------------------------------------------------------------------------- #
# Vehicles
# --------------------------------------------------------------------------- #

def test_tyre_diameter():
    # 205/55 R16: 16·25.4 + 2·205·0.55 = 406.4 + 225.5 = 631.9 mm
    assert practice.tyre_diameter("205/55 R16") == approx(0.6319)
    with pytest.raises(PracticeError, match="tyre size"):
        practice.tyre_diameter("big")


def test_vehicle_gears_and_road_load():
    out = practice.vehicle([3.5, 1.0], 4.0, tyre="205/55 R16", rpm="3000 rpm", torque="200 Nm", mass="1500 kg",
                           cd=0.3, frontal_area="2.2 m2", speed="100 km/h")
    r = 0.6319 / 2 * 0.97
    # v = ω/i·r: 314.16/4·0.3065·3.6 = 86.65 km/h in 2nd; wheel force 1st = 200·14·0.9/r
    assert out["rolling_radius_m"] == approx(r) and out["gears"][1]["speed_km_h"] == approx(314.159 / 4 * r * 3.6,
                                                                                            rel=1e-5)
    assert out["gears"][0]["wheel_force_kN"] == approx(200 * 14 * 0.9 / r / 1e3)
    load = out["road_load"]
    v = 100 / 3.6
    # rolling 0.012·1500·g = 176.5 N; aero ½·1.2·0.3·2.2·v² = 305.6 N; P = F·v
    assert load["rolling_N"] == approx(0.012 * 1500 * G) and load["aero_N"] == approx(0.396 * v * v)
    assert load["grade_N"] == 0 and load["power_at_wheels_kW"] == approx((176.52 + 0.396 * v * v) * v / 1e3, rel=1e-4)
    assert load["engine_power_kW"] == approx(load["power_at_wheels_kW"] / 0.9)


def test_vehicle_on_a_grade_without_aero():
    out = practice.vehicle([1.0], 1.0, wheel_diameter="600 mm", mass="1000 kg", speed="10 m/s", grade_percent=10)
    slope = math.atan(0.1)
    assert out["road_load"]["aero_N"] == 0 and out["road_load"]["grade_N"] == approx(1000 * G * math.sin(slope))
    assert "wheel_force_kN" not in out["gears"][0]


def test_braking_distance():
    # 100 km/h, μ 0.7, 1 s: 27.78 m reaction + v²/(2·0.7·g) = 56.20 m
    out = practice.braking("100 km/h")
    v = 100 / 3.6
    assert out["reaction_m"] == approx(v) and out["braking_m"] == approx(v * v / (2 * 0.7 * G))
    assert out["total_m"] == approx(v + v * v / (2 * 0.7 * G))
    with pytest.raises(PracticeError, match="cannot stop"):
        practice.braking("50 km/h", friction=0.7, grade_percent=-100)


def test_engine_figures():
    # 86 × 86 mm, 4 cylinders: Vd = π/4·0.086²·0.086·4 = 1998.3 cc; 6000 rpm: cm = 2·s·n = 17.2 m/s;
    # 200 Nm at 628.3 rad/s = 125.7 kW = 170.9 CV; BMEP = 4π·T/Vd = 12.58 bar
    out = practice.engine("86 mm", "86 mm", 4, rpm="6000 rpm", torque="200 Nm")
    assert out["displacement_cc"] == approx(1998.3, rel=1e-4) and out["bore_stroke_ratio"] == approx(1)
    assert out["mean_piston_speed_m_s"] == approx(17.2) and out["power_kW"] == approx(125.66, rel=1e-4)
    assert out["power_CV"] == approx(170.86, rel=1e-4) and out["bmep_bar"] == approx(12.577, rel=1e-3)
    two = practice.engine("86 mm", "86 mm", 4, torque="200 Nm", four_stroke=False)
    assert two["bmep_bar"] == approx(out["bmep_bar"] / 2) and "power_kW" not in two


# --------------------------------------------------------------------------- #
# Tribology
# --------------------------------------------------------------------------- #

def test_archard_and_plain_bearing():
    # V = k·F·s/H = 1e-4·100 N·1000 m / 2 GPa = 5e-9 m³ = 5 mm³
    assert practice.archard("100 N", "1000 m", "2000 MPa", 1e-4)["wear_volume_mm3"] == approx(5)
    # 1 kN on Ø20 × 20 mm: p = 2.5 MPa; 300 rpm: v = 31.416 rad/s · 0.01 m = 0.314 m/s; PV = 0.785 MPa·m/s
    out = practice.plain_bearing("1 kN", "20 mm", "20 mm", "300 rpm", pv_limit="1.5 MPa")
    assert out["pressure_MPa"] == approx(2.5) and out["sliding_speed_m_s"] == approx(math.pi / 10)
    assert out["PV_MPa_m_s"] == approx(0.25 * math.pi) and out["PV_utilisation"] == approx(0.25 * math.pi / 1.5)


def test_oil_viscosity_walther_line():
    # ISO VG 46 (46 / 6.8 cSt): through both points; at 60 °C a VI-100 VG46 oil is about 20 cSt
    assert practice.oil_viscosity(46, 6.8, "40 °C")["nu_cSt"] == approx(46)
    assert practice.oil_viscosity(46, 6.8, "100 °C")["nu_cSt"] == approx(6.8)
    at60 = practice.oil_viscosity(46, 6.8, "60 °C")
    assert 18 < at60["nu_cSt"] < 23 and at60["check"]
