"""
L5.3c: engine/domains/engineering/mechanics/fluids.py against handbook values: water properties, Darcy friction
(laminar 64/Re, Colebrook vs the independent Swamee-Jain formula), pipe losses (Hagen-Poiseuille head in laminar
flow), the pump operating point on a system curve, NPSH available, affinity laws, cylinders and orifices, plus the
error paths.
"""

from __future__ import annotations

import math

import pytest

from engine.domains.engineering.mechanics import fluids
from engine.domains.engineering.mechanics.fluids import FluidError

G = 9.80665
approx = pytest.approx


# --------------------------------------------------------------------------- #
# Properties and friction
# --------------------------------------------------------------------------- #

def test_water_properties_from_the_table():
    at20 = fluids.fluid_properties("water", "20 °C")
    assert at20["density"] == approx(998.2) and at20["viscosity"] == approx(1.002e-3)
    assert at20["vapour_pressure_Pa"] == approx(2339, rel=1e-3)
    # 25 °C: density halfway 998.2 / 995.7; vapour pressure log-interpolated sqrt(2.339·4.247) = 3.152 kPa
    # (steam tables 3.169 kPa: within 1 %, a linear mean would be 3.293)
    at25 = fluids.fluid_properties("water", "25 °C")
    assert at25["density"] == approx(996.95) and at25["vapour_pressure_Pa"] == approx(3169, rel=0.01)
    with pytest.raises(FluidError, match="0 to 100"):
        fluids.fluid_properties("water", "150 °C")


def test_air_given_and_unknown_fluids():
    assert fluids.fluid_properties("air")["density"] == 1.204
    given = fluids.fluid_properties("oil", density="870 kg/m3", viscosity="0.03 Pa s")
    assert given == {"density": 870.0, "viscosity": 0.03, "source": "given"}
    with pytest.raises(FluidError, match="water or air"):
        fluids.fluid_properties("mercury")


def swamee_jain(re: float, rr: float) -> float:
    """Explicit Darcy friction factor (Swamee-Jain 1976), within ~1 % of Colebrook for 5e3 < Re < 1e8."""
    return 0.25 / math.log10(rr / 3.7 + 5.74 / re ** 0.9) ** 2


def test_friction_factor_regimes():
    assert fluids.friction_factor(1000, 0.001)["f"] == approx(0.064)                    # 64/Re
    # Moody chart: smooth pipe at Re 1e5 f ≈ 0.0180; e/D 0.001 at Re 1e6 f ≈ 0.0199
    smooth = fluids.friction_factor(1e5, 0)
    assert smooth["f"] == approx(0.0180, rel=0.01) and smooth["regime"] == "turbulent" and smooth["check"]["agrees"]
    assert fluids.friction_factor(1e6, 0.001)["f"] == approx(swamee_jain(1e6, 0.001), rel=0.015)
    assert fluids.friction_factor(3000, 0.0)["regime"].startswith("transitional")
    with pytest.raises(FluidError, match="positive"):
        fluids.friction_factor(0, 0.001)


# --------------------------------------------------------------------------- #
# Pipes, pumps
# --------------------------------------------------------------------------- #

def test_laminar_pipe_matches_hagen_poiseuille():
    # oil 900 kg/m³, 0.1 Pa·s, 1 l/s in 50 mm over 100 m: v = 0.5093 m/s, Re = 229;
    # hf = 32·μ·L·v / (ρ·g·D²) = 7.386 m
    out = fluids.pipe("1 l/s", "50 mm", "100 m", density="900 kg/m3", viscosity="0.1 Pa s", fluid="oil")
    v = 0.001 / (math.pi * 0.05 ** 2 / 4)
    assert out["velocity_m_s"] == approx(v) and out["reynolds"] == approx(900 * v * 0.05 / 0.1)
    assert out["regime"] == "laminar" and out["head_loss_major_m"] == approx(32 * 0.1 * 100 * v / (900 * G * 0.05 ** 2))
    assert out["pressure_drop_kPa"] == approx(900 * G * out["total_head_m"] / 1e3)


def test_turbulent_water_pipe_with_minor_losses_and_lift():
    # 36 m³/h in DN100 steel (ε 0.045 mm), 100 m: v = 1.273 m/s, Re = 998.2·1.273·0.1 / 1.002e-3 = 1.268e5
    out = fluids.pipe("36 m3/h", "100 mm", "100 m", minor_K=5, elevation="10 m")
    v = 0.01 / (math.pi * 0.01 / 4)
    re = 998.2 * v * 0.1 / 1.002e-3
    assert out["reynolds"] == approx(re) and out["relative_roughness"] == approx(0.00045)
    assert out["friction_factor"] == approx(swamee_jain(re, 0.00045), rel=0.015)
    assert out["head_loss_minor_m"] == approx(5 * v * v / (2 * G)) and out["static_head_m"] == 10
    assert out["total_head_m"] == approx(out["head_loss_major_m"] + out["head_loss_minor_m"] + 10)
    assert out["system_k_s2_m5"] == approx((out["head_loss_major_m"] + out["head_loss_minor_m"]) / 0.01 ** 2)
    assert "warning" not in out


def test_pipe_fast_water_custom_roughness_and_bad_material():
    fast = fluids.pipe("36 m3/h", "50 mm", "10 m", roughness="0.1 mm")              # v = 5.09 m/s
    assert fast["relative_roughness"] == approx(0.002) and "3 m/s" in fast["warning"]
    with pytest.raises(FluidError, match="material 'wood'"):
        fluids.pipe("1 l/s", "50 mm", "1 m", material="wood")


PUMP = [[0, 40], [20, 36], [40, 24], [50, 15]]           # H = 40 - 0.01·Q² (Q in m³/h)


def test_pump_point_on_a_system_curve():
    # system H = 10 + k·Q² through (30 m³/h, 31 m): k = 21 / (30/3600)² = 302400; pump at 30 m³/h: 40 - 9 = 31 m
    out = fluids.pump_point(PUMP, static_head="10 m", system_k=302400, efficiency=0.7, density="998 kg/m3")
    assert out["flow"] == approx(30) and out["head_m"] == approx(31) and out["check"]["agrees"]
    # P = ρ·g·Q·H = 998·9.80665·(30/3600)·31 = 2.528 kW; shaft / 0.7
    assert out["hydraulic_power_kW"] == approx(998 * G * 30 / 3600 * 31 / 1e3)
    assert out["shaft_power_kW"] == approx(out["hydraulic_power_kW"] / 0.7)
    assert out["pump_fit"]["c"] == approx(-0.01 * 3600 ** 2) and out["pump_fit"]["max_fit_error_m"] < 1e-9
    points = fluids.pump_point(PUMP, static_head="10 m", system_points=[[0, 10], [30, 31]])
    assert points["flow"] == approx(30) and "warning" not in points


def test_pump_point_extrapolated_and_errors():
    # flat system at 5 m: 40 - 0.01·Q² = 5 -> Q = 59.2 m³/h, beyond the last point 50 -> warning
    beyond = fluids.pump_point(PUMP, static_head="5 m", system_k=0)
    assert beyond["flow"] == approx(math.sqrt(3500)) and "outside" in beyond["warning"]
    with pytest.raises(FluidError, match="3 points"):
        fluids.pump_point(PUMP[:2], system_k=1)
    with pytest.raises(FluidError, match="system_k"):
        fluids.pump_point(PUMP)
    with pytest.raises(FluidError, match="cannot deliver"):
        fluids.pump_point(PUMP, static_head="50 m", system_k=1000)


def test_npsh_available():
    # (101325 - 2339) / (998.2·g) - 2 m (suction lift) - 0.5 m losses = 10.112 - 2.5 = 7.612 m
    out = fluids.npsh_available("-2 m", losses="0.5 m")
    assert out["NPSHa_m"] == approx((101325 - 2339) / (998.2 * G) - 2.5, rel=1e-3)
    assert out["vapour_pressure_kPa"] == approx(2.339, rel=1e-3)
    assert fluids.npsh_available("0 m", density="1000 kg/m3")["NPSHa_m"] == approx((101325 - 2339) / (1000 * G),
                                                                                    rel=1e-3)


def test_affinity_laws():
    # double speed: Q ×2, H ×4, P ×8
    out = fluids.affinity("36 m3/h", "20 m", "2 kW", "1450 rpm", "2900 rpm")
    assert out == {"flow_m3_h": approx(72), "head_m": approx(80), "power_kW": approx(16)}
    # impeller trimmed 200 -> 180 mm: Q ×0.9³, H ×0.9², P ×0.9⁵
    trim = fluids.affinity("36 m3/h", "20 m", "2 kW", "1450 rpm", "1450 rpm", "200 mm", "180 mm")
    assert trim["flow_m3_h"] == approx(36 * 0.729) and trim["head_m"] == approx(16.2)
    assert trim["power_kW"] == approx(2 * 0.59049)


# --------------------------------------------------------------------------- #
# Cylinders and orifices
# --------------------------------------------------------------------------- #

def test_hydraulic_cylinder():
    # Ø100 / rod 50 at 100 bar, η 0.9: A = 78.54 cm², ring 58.90 cm²; push 70.69 kN, pull 53.01 kN
    out = fluids.cylinder("100 mm", "50 mm", pressure="100 bar", flow="60 l/min", force="10 kN")
    assert out["area_piston_cm2"] == approx(78.54, rel=1e-4) and out["area_annulus_cm2"] == approx(58.905, rel=1e-4)
    assert out["push_force_kN"] == approx(70.686, rel=1e-4) and out["pull_force_kN"] == approx(53.014, rel=1e-4)
    # 10 kN needs 10000 / (7.854e-3·0.9) = 14.15 bar pushing; 60 l/min: 0.1273 m/s out, 0.1698 m/s in; P = p·Q = 10 kW
    assert out["pressure_needed_push_bar"] == approx(14.147, rel=1e-4)
    assert out["speed_out_m_s"] == approx(0.12732, rel=1e-4) and out["speed_in_m_s"] == approx(0.16977, rel=1e-4)
    assert out["hydraulic_power_kW"] == approx(10)


def test_pneumatic_cylinder_air_and_rod_check():
    # Ø50 / rod 20, stroke 200 mm, 6 bar gauge: (A + A_ring)·s·(p + p_atm)/p_atm = 3.6128e-3·0.2·6.9216 = 5.001 l
    out = fluids.cylinder("50 mm", "20 mm", pressure="6 bar", stroke="200 mm", pneumatic=True)
    assert out["free_air_per_cycle_l"] == approx(5.001, rel=1e-3)
    assert "free_air_per_cycle_l" not in fluids.cylinder("50 mm", pressure="6 bar", stroke="200 mm")
    with pytest.raises(FluidError, match="thinner"):
        fluids.cylinder("50 mm", "50 mm")


def test_orifice_flow():
    # Ø10 mm, 1 bar, water 1000 kg/m³, Cd 0.61: v = √(2·1e5/1000) = 14.14 m/s, Q = 0.61·7.854e-5·14.14 = 40.65 l/min
    out = fluids.orifice("10 mm", "1 bar", density="1000 kg/m3")
    assert out["velocity_jet_m_s"] == approx(math.sqrt(200)) and out["flow_l_min"] == approx(40.65, rel=1e-3)
    assert out["flow_m3_h"] == approx(out["flow_l_min"] * 60 / 1000)
