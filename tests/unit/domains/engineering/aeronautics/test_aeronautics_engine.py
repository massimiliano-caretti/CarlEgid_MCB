"""
engine/domains/engineering/aeronautics: the computations of the Aeronautics agent against values computed independently (textbook
examples, closed forms, published tables) and the readers / writers on small synthetic files built here.

  atmosphere (US 1976 table values, E6B airspeeds), airfoils (Abbott & von Doenhoff thin-airfoil values, inviscid
  NACA 0012 lift, .dat round trips, XFOIL polar), wings (elliptic lifting line, Helmbold), design, performance,
  stability (Nelson's Navion example), propulsion (ideal turbojet = Brayton), rotors, flight logs (ULog and
  DataFlash written here), navigation (wind triangle, METAR / TAF, IGC, OpenAir, missions), rules, wind tunnel,
  the aviation units added to the shared unit tables.
"""

from __future__ import annotations

import json
import math
import struct

import numpy as np
import pytest

G0 = 9.80665


# --------------------------------------------------------------------------- #
# Units and atmosphere
# --------------------------------------------------------------------------- #

def test_aviation_units_in_the_shared_tables():
    from engine.domains.engineering.mechanics.units import UnitError, q

    assert q("100 kt", "velocity") == pytest.approx(51.4444, rel=1e-5)
    assert q("1013.25 hPa", "stress") == pytest.approx(101325.0)
    assert q("29.92 inHg", "stress") == pytest.approx(101320, rel=1e-4)
    assert q("10 NM", "length") == 18520.0
    assert q("500 fpm", "velocity") == pytest.approx(2.54)
    assert q("5000 mAh", "charge") == pytest.approx(18000.0)
    assert q("0.5 lb/(lbf·h)", "tsfc") == pytest.approx(0.5 / 3600)
    assert q("250 g/kWh", "bsfc") == pytest.approx(0.25 / 3.6e6)
    assert q("200 Wh/kg", "specific_energy") == pytest.approx(720000.0)
    assert q("14.8 V", "voltage") == 14.8 and q("80 mΩ", "resistance") == pytest.approx(0.08)
    with pytest.raises(UnitError):
        q("120 kt", "length")


def test_isa_against_the_us_1976_table():
    from engine.domains.engineering.aeronautics.atmosphere import isa

    sea = isa(0)
    assert sea["density_kg_m3"] == pytest.approx(1.225, abs=1e-4) and sea["speed_of_sound_m_s"] == pytest.approx(
        340.29, abs=0.01)
    assert sea["dynamic_viscosity_Pa_s"] == pytest.approx(1.789e-5, rel=1e-3)
    tropopause = isa("11019 m")                                  # geopotential 11 000 m
    assert tropopause["temperature_K"] == pytest.approx(216.65, abs=0.02)
    assert tropopause["pressure_Pa"] == pytest.approx(22632, rel=1e-3)
    assert isa("20 km")["pressure_Pa"] == pytest.approx(5529.3, rel=2e-3)        # US 1976, geometric 20 km
    assert isa("32 km")["temperature_K"] == pytest.approx(228.49, abs=0.1)
    assert isa("5000 m")["check"]["agrees"]                       # the Geography agent's troposphere formula
    hot = isa("0 m", delta_T="15 K")
    assert hot["pressure_Pa"] == pytest.approx(101325) and hot["density_kg_m3"] < sea["density_kg_m3"]


def test_airspeeds_and_altitudes():
    from engine.domains.engineering.aeronautics.atmosphere import airspeed, altitudes

    cruise = airspeed(altitude="35000 ft", cas="250 kt")         # flight computer: M 0.74, TAS ~427 kt
    assert cruise["mach"] == pytest.approx(0.740, abs=0.003) and cruise["TAS_kt"] == pytest.approx(427, abs=2)
    assert cruise["check"]["agrees"] and cruise["EAS_kt"] < cruise["CAS_kt"]
    low = airspeed(altitude=0, tas="100 kt")
    assert low["CAS_kt"] == pytest.approx(100, abs=1e-6) and low["EAS_kt"] == pytest.approx(100, abs=1e-6)
    hot_day = altitudes(elevation="0 m", qnh="1013.25 hPa", oat="35 °C")
    assert hot_day["pressure_altitude_ft"] == pytest.approx(0, abs=1)
    assert 2000 < hot_day["density_altitude_ft"] < 2600 and hot_day["check"]["agrees"]
    field = altitudes(elevation="1000 ft", qnh="1003.25 hPa")
    assert field["pressure_altitude_ft"] == pytest.approx(1000 + 10 * 27.3, abs=15)   # ~27 ft per hPa


# --------------------------------------------------------------------------- #
# Airfoils and wings
# --------------------------------------------------------------------------- #

def test_naca_sections_and_thin_airfoil_theory():
    from engine.domains.engineering.aeronautics import airfoils

    section = airfoils.naca("2412")
    assert section["max_thickness"] == pytest.approx(0.12, abs=2e-3)
    assert section["max_camber"] == pytest.approx(0.02, abs=5e-4) and section["max_camber_at_x"] == pytest.approx(
        0.4, abs=0.02)
    thin = airfoils.thin_airfoil("2412", alpha_deg=4)
    assert thin["alpha_zero_lift_deg"] == pytest.approx(-2.08, abs=0.05)              # Abbott & von Doenhoff
    assert thin["cm_quarter_chord"] == pytest.approx(-0.053, abs=0.002)
    assert thin["cl"] == pytest.approx(2 * math.pi * math.radians(4 + 2.077), rel=1e-3)
    assert airfoils.thin_airfoil("0012")["alpha_zero_lift_deg"] == pytest.approx(0, abs=1e-9)
    assert airfoils.thin_airfoil("23012")["cm_quarter_chord"] == pytest.approx(-0.013, abs=0.002)


def test_panel_method_inviscid_lift():
    from engine.domains.engineering.aeronautics import airfoils

    symmetric = airfoils.panel("0012", alpha_deg=0)
    assert symmetric["cl"] == pytest.approx(0, abs=1e-9)
    five = airfoils.panel("0012", alpha_deg=5)
    # inviscid NACA 0012 at 5°: 2π·α·(1 + 0.77 t/c) ≈ 0.60
    assert five["cl"] == pytest.approx(2 * math.pi * math.radians(5) * (1 + 0.77 * 0.12), rel=0.02)
    assert five["check"]["agrees"] and five["cp_max"] == pytest.approx(1.0, abs=0.02)
    assert abs(five["pressure_drag_cd"]) < 0.005                  # d'Alembert
    cambered = airfoils.panel("2412", alpha_deg=0)
    assert cambered["cl"] == pytest.approx(0.25, abs=0.02) and cambered["cm_quarter_chord"] < 0


def test_dat_files_round_trip_and_xfoil_polar():
    from engine.domains.engineering.aeronautics import airfoils

    coords = airfoils.naca_coordinates("4412", 41)
    selig = airfoils.read_dat(airfoils.write_dat("NACA 4412", coords, "selig"))
    assert selig["format"] == "Selig" and np.allclose(selig["coords"], coords, atol=1e-6)
    lednicer = airfoils.read_dat(airfoils.write_dat("NACA 4412", coords, "lednicer"))
    assert lednicer["format"] == "Lednicer" and np.allclose(lednicer["coords"], coords, atol=1e-6)
    with pytest.raises(airfoils.AeroError):
        airfoils.read_dat("just a title\n1 2\n")
    polar = airfoils.read_polar(xfoil_polar_text())
    summary = polar["summary"]
    assert polar["reynolds"] == 1e6 and polar["mach"] == 0 and polar["rows"] == 19
    assert summary["lift_slope_per_deg"] == pytest.approx(0.11, abs=1e-3)
    assert summary["alpha_zero_lift_deg"] == pytest.approx(-2.1, abs=0.02)
    assert summary["cl_max"] == pytest.approx(1.331, abs=1e-3) and summary["cd_min"] == pytest.approx(0.006, abs=1e-4)
    script = airfoils.xfoil_script(None, "2412", 1e6, alpha_start=-2, alpha_end=10, alpha_step=1)
    assert "NACA 2412" in script and "VISC 1e+06" in script and "ASEQ -2 10 1" in script and script.endswith("QUIT\n")


def xfoil_polar_text() -> str:
    lines = [" ", "       XFOIL         Version 6.99", "", " Calculated polar for: NACA 2412", "",
             " 1 1 Reynolds number fixed          Mach number fixed", "",
             " xtrf =   1.000 (top)        1.000 (bottom)",
             " Mach =   0.000     Re =     1.000 e 6     Ncrit =   9.000", "",
             "  alpha    CL        CD       CDp       CM     Top_Xtr  Bot_Xtr",
             " ------ -------- --------- --------- -------- -------- --------"]
    for alpha in range(-4, 15):
        cl = min(0.11 * (alpha + 2.1), 1.331)
        cd = 0.006 + 0.008 * cl * cl
        lines.append(f"  {alpha:6.3f}  {cl:7.4f}  {cd:8.5f}  {cd / 2:8.5f}  -0.0520   0.5000   0.9000")
    return "\n".join(lines) + "\n"


def test_wings_lifting_line_vlm_and_planform():
    from engine.domains.engineering.aeronautics import wings

    plan = wings.planform(10, 1.2, 0.6, 5)
    assert plan["mac_m"] == pytest.approx(2 / 3 * 1.2 * (1 + 0.5 + 0.25) / 1.5) and plan["check"]["agrees"]
    elliptic = wings.lifting_line(span=10, root_chord=1.6, shape="elliptic", alpha_deg=5)
    ar = elliptic["aspect_ratio"]
    expected = 2 * math.pi * math.radians(5) / (1 + 2 / ar)       # a0 = 2π: CL = a0 α / (1 + a0 / (π AR))
    assert elliptic["CL"] == pytest.approx(expected, rel=1e-4)
    assert elliptic["span_efficiency_e"] == pytest.approx(1.0, abs=1e-6)
    assert elliptic["CDi"] == pytest.approx(elliptic["CL"] ** 2 / (math.pi * ar), rel=1e-6)
    tapered = wings.lifting_line(span=10, root_chord=1.4, tip_chord=0.6, alpha_deg=5)
    assert 0.97 < tapered["span_efficiency_e"] < 1.0 and tapered["check"]["agrees"]
    swept = wings.vlm(span=10, root_chord=1, tip_chord=1, sweep_le_deg=30, alpha_deg=5)
    straight = wings.vlm(span=10, root_chord=1, tip_chord=1, alpha_deg=5)
    assert swept["check"]["agrees"] and straight["check"]["agrees"]
    assert swept["CL"] < straight["CL"] and straight["aerodynamic_centre_fraction_of_mac"] == pytest.approx(
        0.25, abs=0.02)
    assert straight["CL"] == pytest.approx(tapered["CL"], rel=0.1)
    avl = wings.avl_input("Test", 16, 1.5, 11, [{"name": "Wing", "sections": [
        {"xle": 0, "yle": 0, "zle": 0, "chord": 1.6, "naca": "2412"},
        {"xle": 0.1, "yle": 5.5, "zle": 0.3, "chord": 1.2, "naca": "2412"}]}])
    assert "SURFACE\nWing" in avl and "YDUPLICATE" in avl and "NACA\n2412" in avl
    parsed = wings.parse_avl(" CLtot =   0.45231     CDind =   0.0081234\n  e =    0.9876   Xnp =   0.6123")
    assert parsed["main"]["CLtot"] == pytest.approx(0.45231) and parsed["main"]["Xnp"] == pytest.approx(0.6123)


# --------------------------------------------------------------------------- #
# Design and performance
# --------------------------------------------------------------------------- #

def test_design_sizing_tails_cg_and_static_margin():
    from engine.domains.engineering.aeronautics import design

    diagram = design.constraint_diagram(CD0=0.025, aspect_ratio=8, oswald=0.8, stall_speed="50 kt", CL_max=1.6,
                                        cruise_speed="120 kt", cruise_altitude="2000 m", climb_rate="4 m/s",
                                        wing_loading_range=["200 Pa", "3000 Pa"], points=400)
    assert diagram["check"]["agrees"] and diagram["design_point"]["wing_loading_Pa"] <= \
        diagram["wing_loading_limits_Pa"]["stall"]
    sized = design.weight_sizing(payload="300 kg", crew="80 kg", range="1200 km", L_D=11, bsfc="280 g/kWh")
    assert sized["check"]["agrees"] and 1000 < sized["takeoff_mass_kg"] < 1700
    cruise = math.exp(-1.2e6 * 0.28 / 3.6e6 * G0 / (0.8 * 11))
    assert next(s for s in sized["segments"] if s["segment"].startswith("cruise"))["fraction"] == pytest.approx(cruise)
    electric = design.weight_sizing(payload="1 kg", range="60 km", L_D=12, electric=True, empty_fraction=0.5,
                                    battery_specific_energy="180 Wh/kg")
    fraction = 60e3 * G0 / (180 * 3600 * 0.7 * 12) / 0.8
    assert electric["battery_fraction"] == pytest.approx(fraction) and electric["takeoff_mass_kg"] == pytest.approx(
        1 / (1 - 0.5 - fraction))
    with pytest.raises(design.AeroError):
        design.weight_sizing(payload="1 kg", range="2000 km", L_D=8, electric=True, empty_fraction=0.6)
    tails = design.tail_sizing("16 m2", "1.5 m", "11 m", "4.5 m")
    assert tails["horizontal_tail_area_m2"] == pytest.approx(0.7 * 16 * 1.5 / 4.5)
    cg = design.centre_of_gravity([{"name": "empty", "mass": "700 kg", "x": "2.2 m"},
                                   {"name": "pilot", "mass": "80 kg", "x": "2.0 m"}], mac_le="1.85 m", mac="1.5 m",
                                  limits_percent_mac=[15, 35])
    assert cg["x_cg_m"] == pytest.approx((700 * 2.2 + 80 * 2.0) / 780) and cg["within_limits"]
    margin = design.static_margin("16 m2", "1.5 m", 7.5, "2.3 m", "2.2 m", "3 m2", "6.7 m", tail_aspect_ratio=4,
                                  x_mac_le="1.85 m")
    assert margin["check"]["agrees"] and 5 < margin["static_margin_percent_mac"] < 30
    unstable = design.static_margin("16 m2", "1.5 m", 7.5, "2.8 m", "2.2 m", "1 m2", "6.7 m", x_mac_le="1.85 m")
    assert unstable["static_margin_percent_mac"] < 0 and "UNSTABLE" in unstable["warning"]


def test_performance_closed_forms():
    from engine.domains.engineering.aeronautics import performance

    polar = performance.drag_polar("1100 kg", "16 m2", 0.027, aspect_ratio=7.5, oswald=0.8, CL_max=1.5)
    k = 1 / (math.pi * 7.5 * 0.8)
    assert polar["L_D_max"] == pytest.approx(1 / (2 * math.sqrt(k * 0.027))) and polar["check"]["agrees"]
    jet = performance.range_endurance("70000 kg", mass_end="60000 kg", L_D=17, speed="230 m/s", sfc="0.55 1/h")
    assert jet["range_km"] == pytest.approx(230 / (0.55 / 3600) * 17 * math.log(7 / 6) / 1e3)
    assert jet["check"]["agrees"]
    prop = performance.range_endurance("1100 kg", fuel="120 kg", L_D=11, bsfc="280 g/kWh")
    assert prop["range_km"] == pytest.approx(0.8 / (0.28 / 3.6e6 * G0) * 11 * math.log(1100 / 980) / 1e3)
    roll = performance.takeoff("1100 kg", "16 m2", 1.6, thrust="3000 N")
    assert roll["check"]["agrees"] and 100 < roll["ground_roll_m"] < 300
    assert performance.takeoff("1100 kg", "16 m2", 1.6, thrust="3000 N", altitude="2000 m")["ground_roll_m"] > \
        roll["ground_roll_m"]
    landing = performance.landing("1100 kg", "16 m2", 2.0)
    assert landing["check"]["agrees"]
    climb = performance.climb("2 kg", "0.5 m2", 0.03, aspect_ratio=8, power="150 W", engine="electric",
                              propeller_efficiency=0.6, CL_max=1.5)
    assert climb["check"]["agrees"] and climb["max_rate_of_climb_m_s"] > 0
    piston = performance.climb("1100 kg", "16 m2", 0.027, aspect_ratio=7.5, power="134 kW", CL_max=1.5)
    assert 4000 < piston["service_ceiling_m"] < piston["absolute_ceiling_m"] < 9000
    turn = performance.turn("100 kt", bank_deg=60, stall_speed="50 kt")
    v = 100 * 1852 / 3600
    assert turn["load_factor"] == pytest.approx(2.0) and turn["radius_m"] == pytest.approx(v * v / (G0 * math.tan(
        math.radians(60))))
    vn = performance.vn_diagram("1100 kg", "16 m2", 1.5, "120 kt", mac="1.5 m")
    assert vn["n_limit_positive"] == 3.8 and vn["n_limit_negative"] == pytest.approx(-1.52)
    assert vn["manoeuvring_speed_VA_m_s"] == pytest.approx(vn["stall_speed_EAS_m_s"] * math.sqrt(3.8))
    assert performance.vn_diagram("700 kg", "12 m2", 1.4, "100 kt", category="acrobatic")["n_limit_positive"] == 6.0
    beam = performance.wing_beam("1100 kg", "11 m", load_factor=3.8, wing_mass="120 kg", I="2e-5 m4")
    assert beam["check"]["agrees"] and beam["tip_deflection_mm"] > 0


# --------------------------------------------------------------------------- #
# Stability and control (Nelson, Navion: ft units converted)
# --------------------------------------------------------------------------- #

def test_navion_modes_and_handling_qualities():
    from engine.domains.engineering.aeronautics import stability

    longitudinal = stability.longitudinal("176 ft/s", Xu=-0.045, Xw=0.036, Zu=-0.369, Zw=-2.02, Mu=0,
                                          Mw=-0.05 / 0.3048, Mq=-2.05, Mwdot=-0.0051 / 0.3048)
    assert longitudinal["short_period"]["natural_frequency_rad_s"] == pytest.approx(3.6, abs=0.05)
    assert longitudinal["short_period"]["damping_ratio"] == pytest.approx(0.69, abs=0.02)
    assert longitudinal["phugoid"]["natural_frequency_rad_s"] == pytest.approx(0.21, abs=0.01)
    assert longitudinal["phugoid"]["damping_ratio"] == pytest.approx(0.08, abs=0.01)
    assert longitudinal["check"]["agrees"] and longitudinal["stable"]
    lateral = stability.lateral("176 ft/s", Ybeta=-45.72 * 0.3048, Lbeta=-15.97, Lp=-8.4, Lr=2.19, Nbeta=4.49,
                                Np=-0.35, Nr=-0.76)
    assert lateral["dutch_roll"]["natural_frequency_rad_s"] == pytest.approx(2.38, abs=0.05)
    assert lateral["dutch_roll"]["damping_ratio"] == pytest.approx(0.2, abs=0.02)
    assert lateral["roll"]["eigenvalue"][0] == pytest.approx(-8.43, abs=0.05)
    assert lateral["spiral"]["eigenvalue"][0] == pytest.approx(-0.0088, abs=0.001)
    levels = stability.handling("I", "B", short_period_damping=0.69, dutch_roll_damping=0.2,
                                dutch_roll_frequency=2.38, roll_time_constant=0.12, spiral_time_to_double=50)
    assert all(item["level"] == 1 for item in levels["levels"].values())
    assert stability.handling("I", "A", short_period_damping=0.2)["levels"]["short_period"]["level"] == 3
    generic = stability.modes([[0, 1], [-4, -0.4]])
    assert generic["modes"][0]["natural_frequency_rad_s"] == pytest.approx(2.0) and generic["check"]["agrees"]


def test_pid_step_response_final_values():
    from engine.domains.engineering.aeronautics import stability

    integral = stability.pid_step([1], [1, 3, 2], Kp=10, Ki=5, Kd=1)
    assert integral["final_value"] == pytest.approx(1.0, abs=0.01) and integral["check"]["agrees"]
    proportional = stability.pid_step([1], [1, 1], Kp=4)
    assert proportional["final_value"] == pytest.approx(0.8, abs=1e-3) and proportional["overshoot_percent"] == 0
    with pytest.raises(stability.AeroError):
        stability.pid_step([1, 0], [1, 0])
    with pytest.raises(stability.AeroError):
        stability.pid_step([1], [1, -1, -1], Kp=0.1, duration_s=200)


# --------------------------------------------------------------------------- #
# Propulsion and rotors
# --------------------------------------------------------------------------- #

def test_propellers_turbines_motors_batteries():
    from engine.domains.engineering.aeronautics import propulsion

    static = propulsion.propeller_momentum("0.254 m", thrust="10 N")
    area = math.pi * 0.254 ** 2 / 4
    assert static["ideal_power_W"] == pytest.approx(10 ** 1.5 / math.sqrt(2 * 1.225 * area), rel=1e-4)
    forward = propulsion.propeller_momentum("1.9 m", power="100 kW", speed="60 m/s")
    assert forward["check"]["agrees"] and forward["thrust_N"] * 60 == pytest.approx(
        100e3 * forward["ideal_efficiency"], rel=1e-6)
    coefficients = propulsion.propeller_coefficients("10 in", "8000 rpm", thrust="8 N", power="120 W")
    assert coefficients["CT"] == pytest.approx(8 / (1.225 * (8000 / 60) ** 2 * 0.254 ** 4), rel=1e-3)
    bemt = propulsion.propeller_bemt("10 in", "8000 rpm", speed="12 m/s", pitch="4.5 in", chord="20 mm")
    assert bemt["thrust_N"] > 0 and bemt["check"]["agrees"] and 0.3 < bemt["efficiency"] < 0.9
    ideal = propulsion.turbojet(altitude="10 km", mach=0.8, pressure_ratio=12, eta_c=1, eta_t=1, eta_m=1, eta_n=1,
                                eta_b=1, pi_d=1, pi_b=1, gamma_t=1.4, cp_t=1004)
    from engine.domains.engineering.aeronautics.atmosphere import isa

    t0 = isa("10 km")["temperature_K"]
    tau_r = 1 + 0.2 * 0.8 ** 2
    assert ideal["check"]["agrees"]
    assert ideal["thermal_efficiency"] == pytest.approx(1 - 1 / (tau_r * 12 ** (0.4 / 1.4)), rel=0.03)
    assert ideal["Tt2_K"] == pytest.approx(t0 * tau_r)
    real = propulsion.turbofan(altitude="11 km", mach=0.8)
    assert 0.5 < real["TSFC_lb_lbf_h"] < 1.0 and real["thermal_efficiency"] < real["ideal_brayton_efficiency"]
    assert propulsion.piston_lapse("100 kW", "3000 m")["check"]["agrees"]
    motor = propulsion.electric_motor(920, "0.08 ohm", "0.5 A", "14.8 V", current="15 A")
    assert motor["check"]["status"] == "unverified" and motor["rpm"] == pytest.approx(920 * (14.8 - 15 * 0.08))
    pack = propulsion.battery(4, "5000 mAh", c_rating=50)
    assert pack["energy_Wh"] == pytest.approx(74.0) and pack["max_continuous_current_A"] == 250


def test_rotors_hover_forward_flight_and_multicopter():
    from engine.domains.engineering.aeronautics import rotors

    heli = rotors.hover("10 m", mass="2500 kg", solidity=0.08, tip_speed="210 m/s")
    assert heli["check"]["agrees"] and 0.5 < heli["figure_of_merit"] < 0.8
    curve = rotors.forward_flight("2500 kg", "10 m", "210 m/s", 0.08, "1.2 m2")
    assert curve["check"]["agrees"] and 0 < curve["best_endurance_speed_m_s"] < curve["best_range_speed_m_s"]
    assert curve["minimum_power_W"] < curve["hover_power_W"]
    drone = rotors.multicopter("1.4 kg", 4, "10 in", 4, "5000 mAh", max_thrust_per_motor="900 g", c_rating=30)
    assert drone["hover_thrust_per_rotor_g"] == pytest.approx(350) and drone["thrust_to_weight"] == pytest.approx(
        3.6 / 1.4)
    area = math.pi * 0.254 ** 2 / 4
    shaft = 4 * (1.4 * G0 / 4) ** 1.5 / math.sqrt(2 * 1.225 * area) / 0.6
    assert drone["hover_electrical_power_W"] == pytest.approx(shaft / 0.85, rel=1e-4)
    assert drone["hover_endurance_min"] == pytest.approx(74 * 0.8 / (shaft / 0.85) * 60, rel=1e-4)
    weak = rotors.multicopter("2 kg", 4, "8 in", max_thrust_per_motor="600 g")
    assert any("thrust-to-weight" in w for w in weak["warnings"])


# --------------------------------------------------------------------------- #
# Flight logs (written here)
# --------------------------------------------------------------------------- #

def ulog_bytes() -> bytes:
    out = bytearray(b"ULog\x01\x12\x35" + bytes([1]) + struct.pack("<Q", 1000))

    def message(kind: str, body: bytes):
        out.extend(struct.pack("<HB", len(body), ord(kind)) + body)

    message("B", bytes(40))
    message("F", b"battery_status:uint64_t timestamp;float voltage_v;float current_a;float remaining;"
                 b"uint8_t[4] _padding0;")
    message("F", b"vehicle_local_position:uint64_t timestamp;float z;float vx;float vy;")
    message("F", b"sensor_gps:uint64_t timestamp;int32_t lat;int32_t lon;int32_t alt;")
    key = b"char[7] sys_name"
    message("I", bytes([len(key)]) + key + b"PX4_SIM")
    key = b"float MPC_XY_VEL_MAX"
    message("P", bytes([len(key)]) + key + struct.pack("<f", 12.0))
    for msg_id, name in ((1, b"battery_status"), (2, b"vehicle_local_position"), (3, b"sensor_gps")):
        message("A", struct.pack("<BH", 0, msg_id) + name)
    for i in range(11):
        t = 1_000_000 * i
        message("D", struct.pack("<H", 1) + struct.pack("<Qfff", t, 16.4 - 0.1 * i, 12.0, 1 - 0.05 * i))   # no pad
        message("D", struct.pack("<H", 2) + struct.pack("<Qfff", t, -2.0 * i, 3.0, 4.0))
        message("D", struct.pack("<H", 3) + struct.pack("<Qiii", t, 450_000_000 + 1000 * i, 90_000_000,
                                                         100_000 + 2000 * i))
    message("L", bytes([ord("3")]) + struct.pack("<Q", 5_000_000) + b"Battery failsafe activated")
    message("L", bytes([ord("6")]) + struct.pack("<Q", 6_000_000) + b"Takeoff detected")
    message("O", struct.pack("<H", 40))
    return bytes(out)


def dataflash_bytes() -> bytes:
    out = bytearray()

    def fmt(type_id: int, name: str, form: str, columns: str):
        length = 3 + struct.calcsize("<" + "".join({"Q": "Q", "B": "B", "L": "i", "f": "f", "Z": "64s"}[c]
                                                   for c in form))
        out.extend(b"\xa3\x95\x80" + struct.pack("<BB4s16s64s", type_id, length, name.encode(), form.encode(),
                                                 columns.encode()))

    fmt(130, "GPS", "QBLLf", "TimeUS,Status,Lat,Lng,Alt")
    fmt(131, "BAT", "Qff", "TimeUS,Volt,Curr")
    fmt(132, "MSG", "QZ", "TimeUS,Message")
    fmt(133, "VIBE", "Qfff", "TimeUS,VibeX,VibeY,VibeZ")
    for i in range(6):
        t = 2_000_000 * i
        out.extend(b"\xa3\x95\x82" + struct.pack("<QBiif", t, 3, 450_000_000, 90_000_000 + 2000 * i, 50.0 + i))
        out.extend(b"\xa3\x95\x83" + struct.pack("<Qff", t, 12.6 - 0.1 * i, 8.0))
        out.extend(b"\xa3\x95\x85" + struct.pack("<Qfff", t, 5.0, 7.0, 35.0 if i == 3 else 10.0))
    out.extend(b"\xa3\x95\x84" + struct.pack("<Q64s", 1_000_000, b"ArduCopter V4.5.0"))
    out.extend(b"\x00\x01\x02\x03")                               # junk the reader skips
    return bytes(out)


def test_ulog_reader_and_summary(tmp_path):
    from engine.domains.engineering.aeronautics import logs

    path = tmp_path / "flight.ulg"
    path.write_bytes(ulog_bytes())
    log = logs.read_log(path)
    assert log.kind == "PX4 ULog" and log.info["sys_name"] == "PX4_SIM"
    assert log.parameters["MPC_XY_VEL_MAX"] == pytest.approx(12.0)
    assert len(log.topics["battery_status"].rows) == 11 and log.dropouts_ms == [40]
    summary = logs.summary(log)
    figures = summary["figures"]
    assert summary["duration_s"] == pytest.approx(10.0)
    assert figures["battery_voltage_v"]["min"] == pytest.approx(15.4, abs=1e-4)
    assert figures["max_height_above_home_m"] == pytest.approx(20.0)
    assert figures["max_horizontal_speed_m_s"] == pytest.approx(5.0)
    track = figures["gps_track"]
    assert track["points"] == 11 and track["distance_m"] == pytest.approx(0.001 * 111_195, rel=0.003)
    assert track["max_altitude_m"] == pytest.approx(120.0)
    assert [m["text"] for m in summary["problem_messages"]] == ["Battery failsafe activated"]
    table = logs.table(log, "battery_status", ["voltage_v"])
    assert table["columns"] == ["timestamp", "voltage_v"] and len(table["rows"]) == 11
    with pytest.raises(logs.AeroError):
        logs.table(log, "nope")


def test_dataflash_reader_and_summary(tmp_path):
    from engine.domains.engineering.aeronautics import logs

    path = tmp_path / "00000012.BIN"
    path.write_bytes(dataflash_bytes())
    log = logs.read_log(path)
    assert log.kind == "ArduPilot DataFlash" and log.messages[0]["text"] == "ArduCopter V4.5.0"
    summary = logs.summary(log)
    assert summary["figures"]["battery_Volt"]["min"] == pytest.approx(12.1, abs=1e-4)
    assert summary["figures"]["max_vibration_m_s2"] == pytest.approx(35.0)
    assert "vibration above 30" in summary["note"]
    track = logs.track(log)
    assert track[0]["lat"] == pytest.approx(45.0) and track[-1]["lon"] == pytest.approx(9.001)
    assert any("skipped" in note for note in log.notes)
    with pytest.raises(logs.AeroError):
        logs.read_log(tmp_path.joinpath("x.txt") if tmp_path.joinpath("x.txt").write_text("hello") else path)


# --------------------------------------------------------------------------- #
# Navigation, weather text, tracks, airspace, missions
# --------------------------------------------------------------------------- #

def test_wind_triangle_crosswind_route_descent():
    from engine.domains.engineering.aeronautics import navigation

    triangle = navigation.wind_triangle(90, "100 kt", 360, "20 kt")
    assert triangle["ground_speed_kt"] == pytest.approx(math.sqrt(100 ** 2 - 20 ** 2))
    assert triangle["wind_correction_angle_deg"] == pytest.approx(-math.degrees(math.asin(0.2)))
    assert triangle["check"]["agrees"]
    cross = navigation.crosswind(270, 300, "20 kt")
    assert cross["crosswind_kt"] == pytest.approx(10.0) and cross["headwind_kt"] == pytest.approx(20 * math.cos(
        math.radians(30)))
    route = navigation.route([[45.0, 9.0], [46.0, 9.0]], ground_speed="100 kt", fuel_flow="30 l/h")
    assert route["total_km"] == pytest.approx(111.14, abs=0.1) and route["fuel"].endswith(" l")
    descent = navigation.descent("3000 ft", "120 kt")
    assert descent["distance_NM"] == pytest.approx(3000 * 0.3048 / math.tan(math.radians(3)) / 1852)


def test_metar_and_taf_decoding():
    from engine.domains.engineering.aeronautics import navigation

    metar = navigation.decode_metar("METAR LIRF 101250Z 24012G25KT 200V280 9999 -SHRA FEW025CB BKN040 18/12 Q1012 "
                                    "NOSIG")
    assert metar["station"] == "LIRF" and metar["wind"]["gust_kt"] == 25 and metar["wind"]["varying_between_deg"] == [
        200, 280]
    assert metar["ceiling_ft"] == 4000 and metar["flight_category_faa"] == "VFR" and metar["qnh_hpa"] == 1012
    assert metar["weather"] == ["light showers rain"] and metar["clouds"][0]["type"] == "CB"
    us = navigation.decode_metar("KJFK 101251Z 31015KT 1 1/2SM BR OVC008 M02/M03 A2992 RMK AO2")
    assert us["visibility_m"] == round(1.5 * 1609.344) and us["flight_category_faa"] == "IFR"
    assert us["temperature_c"] == -2 and us["qnh_hpa"] == pytest.approx(1013.2, abs=0.1)
    taf = navigation.decode_taf("TAF LIRF 101100Z 1012/1118 24010KT 9999 SCT030 TEMPO 1014/1018 4000 TSRA BKN020CB "
                                "PROB30 TEMPO 1104/1108 0800 FG")
    periods = taf["periods"]
    assert [p["change"] for p in periods] == ["base", "tempo", "tempo"] and periods[2]["probability_pct"] == 30
    assert periods[2]["flight_category_faa"] == "LIFR" and periods[1]["weather"] == ["thunderstorm rain"]
    with pytest.raises(navigation.AeroError):
        navigation.decode_metar("hello world")


IGC = """AXCSAAA
HFDTE100826
HFPLTPILOTINCHARGE: Mario Rossi
HFGTYGLIDERTYPE: ASK 21
B1200004545000N00915000EA0050000600
B1200304545100N00915100EA0051000610
B1201004545300N00915300EA0053000630
B1202004545500N00915500EA0056000660
B1203004545700N00915700EA0055000650
GABCDEF
"""
OPENAIR = """* test airspace
AC D
AN CTR TEST
AL GND
AH 2000ft AMSL
DP 45:44:00 N 009:14:00 E
DP 45:47:00 N 009:14:00 E
DP 45:47:00 N 009:17:00 E
DP 45:44:00 N 009:17:00 E
AC C
AN TMA CIRCLE
AL FL65
AH FL195
V X=45:45:00 N 009:15:00 E
DC 5
"""


def test_igc_openair_and_airspace_check():
    from engine.domains.engineering.aeronautics import navigation

    flight = navigation.read_igc(IGC)
    assert flight["header"]["pilot"] == "Mario Rossi" and flight["header"]["date"] == "2026-08-10"
    assert flight["duration_min"] == 3 and flight["max_altitude_m"] == 560 and flight["altitude_gain_m"] == 60
    assert flight["max_climb_rate_20s_m_s"] == pytest.approx(30 / 50, abs=0.2)
    assert flight["security_record"].startswith("present")
    spaces = navigation.read_openair(OPENAIR)
    assert spaces["airspaces"] == 2 and spaces["list"][1]["floor_m"]["value_m"] == pytest.approx(6500 * 0.3048)
    circle = spaces["_spaces"][1]["polygon"]
    from engine.domains.humanities.geography.coords import great_circle_m

    assert all(great_circle_m(45.75, 9.25, lat, lon) == pytest.approx(5 * 1852, rel=0.01) for lat, lon in circle)
    points = [{"lat": f["lat"], "lon": f["lon"], "alt": f["pressure_alt"], "t": f["t"]} for f in flight["_fixes"]]
    check = navigation.airspace_check(spaces["_spaces"], points)
    assert [e["airspace"] for e in check["entered"]] == ["CTR TEST"]          # the TMA starts at FL65
    high = [dict(p, alt=3000.0) for p in points]
    assert {e["airspace"] for e in navigation.airspace_check(spaces["_spaces"], high)["entered"]} == {"TMA CIRCLE"}


def test_missions_written_and_read_back():
    from engine.domains.engineering.aeronautics import navigation

    plan = navigation.write_mission([[45.0, 9.0], [45.001, 9.002, 60]], altitude="130 m")
    data = json.loads(plan)
    assert data["fileType"] == "Plan" and [i["command"] for i in data["mission"]["items"]] == [22, 16, 16, 20]
    stats = navigation.mission_stats(navigation.read_mission(plan), power="150 W", battery_energy="70 Wh")
    assert "120 m" in stats["warning"] and stats["route_distance_m"] > 0
    waypoints = navigation.write_mission([[45.0, 9.0], [45.001, 9.002]], fmt="waypoints")
    read = navigation.read_mission(waypoints)
    assert waypoints.startswith("QGC WPL 110") and read["home"]["lat"] == 45.0 and len(read["items"]) == 4
    with pytest.raises(navigation.AeroError):
        navigation.write_mission([[95.0, 9.0]])


# --------------------------------------------------------------------------- #
# Rules, wind tunnel, file kinds
# --------------------------------------------------------------------------- #

def test_drone_rules_with_sources():
    from engine.domains.engineering.aeronautics import rules

    mini = rules.drone_category("249 g", "C0")
    assert mini["subcategories"] == ["A1", "A3"] and "REQUIRED" in mini["operator_registration"]
    assert any("eur-lex.europa.eu" in url for url in mini["sources"].values()) and mini["italy"]
    assert rules.drone_category("200 g", "", camera=False)["operator_registration"].startswith("not required")
    assert rules.drone_category("3 kg", "C2")["subcategories"] == ["A2", "A3"]
    assert rules.drone_category("1.2 kg")["subcategories"] == ["A3"]
    assert rules.drone_category("30 kg")["category"] == "specific"
    assert "disagree" in rules.drone_category("1.2 kg", "C0")["warning"]
    assert "Part-FCL" in json.dumps(rules.topic("pilot_licences"))


def test_wind_tunnel_corrections_and_polar_analysis():
    from engine.domains.engineering.aeronautics import windtunnel

    section = windtunnel.test_section(manometer_height="25 mm", temperature="20 °C", chord="0.15 m")
    rho = 101325 / (287.05287 * 293.15)
    assert section["speed_m_s"] == pytest.approx(math.sqrt(2 * 1000 * G0 * 0.025 / rho))
    corrected = windtunnel.corrections_2d("0.25 m", "1 m", [4.0], [0.6], [0.01], [-0.05], shape_factor=0.25)
    sigma = math.pi ** 2 / 48 * 0.25 ** 2
    eps = 0.25 * sigma + 0.25 / 4 * 0.01
    row = corrected["rows"][0]
    assert corrected["sigma"] == pytest.approx(sigma) and row["cl"] == pytest.approx(0.6 * (1 - sigma - 2 * eps))
    assert row["alpha_deg"] == pytest.approx(4 + 57.3 * sigma / (2 * math.pi) * (0.6 - 0.2))
    rng = np.random.default_rng(1)
    alpha = np.arange(-6, 13, 1.0)
    cl = 0.09 * (alpha + 1.5) + rng.normal(0, 0.005, alpha.size)
    analysis = windtunnel.analyse_polar(alpha, cl, 0.01 + 0.012 * cl ** 2, aspect_ratio=6)
    slope = analysis["summary"]["lift_slope_per_deg"]
    assert slope == pytest.approx(0.09, abs=3 * analysis["summary"]["lift_slope_uncertainty"] + 1e-4)
    assert analysis["drag_polar_fit"]["CD0"] == pytest.approx(0.01, abs=1e-6)
    assert "compatibility" in analysis["lift_slope_vs_theory"]


def test_file_kind_detection_and_summaries(tmp_path):
    from engine.domains.engineering.aeronautics import formats

    cases = {"a.ulg": ulog_bytes()[:64], "00000001.bin": dataflash_bytes()[:64], "track.igc": IGC.encode(),
             "zones.txt": OPENAIR.encode(), "polar.txt": xfoil_polar_text().encode(),
             "m.plan": b'{"fileType": "Plan"}', "w.txt": b"QGC WPL 110\n",
             "metar.txt": b"LIRF 101250Z 24012KT 9999 FEW025 18/12 Q1012\n", "naca.dat": b"NACA\n1 0\n0.5 0.1\n"}
    expected = {"a.ulg": "ulog", "00000001.bin": "dataflash", "track.igc": "igc", "zones.txt": "openair",
                "polar.txt": "xfoil_polar", "m.plan": "mission", "w.txt": "mission", "metar.txt": "metar",
                "naca.dat": "airfoil"}
    for name, head in cases.items():
        assert formats.detect(tmp_path / name, head) == expected[name], name
    aircraft = formats.jsbsim_summary("<fdm_config name='c172' release='BETA'><metrics><wingarea unit='FT2'>174"
                                      "</wingarea><wingspan unit='FT'>35.8</wingspan></metrics><mass_balance>"
                                      "<emptywt unit='LBS'>1500</emptywt></mass_balance><propulsion><engine "
                                      "file='eng_io320'><thruster file='prop_75in2f'/></engine></propulsion>"
                                      "</fdm_config>")
    assert aircraft["metrics"]["wingarea"] == "174 FT2" and aircraft["engines"][0]["file"] == "eng_io320"
    with pytest.raises(formats.AeroError):
        formats.jsbsim_summary("<!DOCTYPE x [<!ENTITY a 'b'>]><fdm_config/>")
