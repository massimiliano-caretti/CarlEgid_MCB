"""
The computations of the Mechanics agent (engine/domains/engineering/mechanics) against problems with KNOWN answers (closed forms of the
textbooks, values of the standards' tables), computed independently here: this is also the agent's test set of
problems. Units are read as quantities: wrong units are refused.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from engine.domains.engineering.mechanics import (dynamics, elements, fits, fluids, materials, mechanisms, practice, sections, strength,
                              structures, thermo, units)

E = 210e9


# --------------------------------------------------------------------------- #
# Units
# --------------------------------------------------------------------------- #

def test_units_are_checked_and_recorded():
    assert units.q("12,5 kN", "force") == pytest.approx(12_500)
    assert units.q("300 N/mm²", "stress") == pytest.approx(3e8)
    assert units.q("1500 rpm", "angular_velocity") == pytest.approx(157.0796, rel=1e-6)
    assert units.q("20 °C", "temperature") == pytest.approx(293.15)
    with pytest.raises(units.UnitError, match="expected a force"):
        units.q("25 kg", "force")
    with pytest.raises(units.UnitError, match="give the unit"):
        units.q(20, "temperature")
    with units.recording() as seen:
        units.q(3, "length", "L")
        units.q("5 mm", "length", "b")
    assert "L = 3 m (bare number: SI unit assumed)" in seen and any(s.startswith("b = 0.005 m") for s in seen)
    assert units.convert("1 kgf", "N")["value"] == pytest.approx(9.80665)
    assert units.convert("100 °C", "°F")["value"] == pytest.approx(212)


# --------------------------------------------------------------------------- #
# Sections and structures
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("profile, size, area_cm2, iy_cm4", [("IPE", 200, 28.5, 1943), ("HEB", 200, 78.1, 5696),
                                                            ("HEA", 200, 53.8, 3692), ("IPE", 300, 53.8, 8356)])
def test_rolled_profiles_match_the_catalogue(profile, size, area_cm2, iy_cm4):
    result = sections.section(profile, size=size)
    assert result["A_mm2"] / 100 == pytest.approx(area_cm2, rel=0.005)
    assert result["Ix_cm4"] == pytest.approx(iy_cm4, rel=0.002)
    assert result["check"]["agrees"]


def test_simple_sections_two_ways():
    rect = sections.section("rectangle", b="20 mm", h="40 mm")
    assert rect["Ix_cm4"] == pytest.approx(20 * 40 ** 3 / 12 / 1e4) and rect["check"]["agrees"]
    tube = sections.section("tube", d="60 mm", t="5 mm")
    assert tube["Ip_cm4"] == pytest.approx(math.pi * (60 ** 4 - 50 ** 4) / 32 / 1e4) and tube["check"]["agrees"]


def test_simply_supported_beam_udl():
    w, span, inertia = 10e3, 4.0, 1e-5
    r = structures.beam("4 m", [{"at": 0, "type": "pin"}, {"at": "4 m", "type": "roller"}],
                        [{"type": "udl", "w": "10 kN/m"}], I="1e-5 m4")
    assert r["M_max_kNm"] == pytest.approx(w * span ** 2 / 8 / 1e3, rel=1e-6)
    assert abs(r["deflection_max_mm"]) == pytest.approx(5 * w * span ** 4 / (384 * E * inertia) * 1e3, rel=1e-6)
    assert r["deflection_max_at_m"] == pytest.approx(2.0)
    assert r["check"]["agrees"] and r["static_indeterminacy"] == 0


def test_cantilever_and_propped_cantilever():
    cantilever = structures.beam(2, [{"at": 0, "type": "fixed"}], [{"type": "point", "at": 2, "F": "1 kN"}],
                                 I="1e-6 m4")
    assert abs(cantilever["deflection_max_mm"]) == pytest.approx(1000 * 8 / (3 * E * 1e-6) * 1e3, rel=1e-6)
    assert cantilever["reactions"][0]["M_kNm"] == pytest.approx(2.0, rel=1e-6)
    propped = structures.beam(4, [{"at": 0, "type": "fixed"}, {"at": 4, "type": "roller"}],
                              [{"type": "udl", "w": "10 kN/m"}], I="1e-5 m4")
    assert propped["reactions"][0]["R_kN (up +)"] == pytest.approx(25.0, rel=1e-6)       # 5wL/8
    assert propped["reactions"][1]["R_kN (up +)"] == pytest.approx(15.0, rel=1e-6)       # 3wL/8
    assert propped["static_indeterminacy"] == 1


def test_continuous_beam_and_triangular_load_with_moment():
    two_spans = structures.beam(8, [{"at": 0}, {"at": 4}, {"at": 8}], [{"type": "udl", "w": "10 kN/m"}], I=1e-5)
    middle = two_spans["reactions"][1]["R_kN (up +)"]
    assert middle == pytest.approx(1.25 * 10 * 4, rel=1e-6)
    tri = structures.beam(6, [{"at": 0}, {"at": 6}], [{"type": "linear", "w1": 0, "w2": "12 kN/m"},
                                                      {"type": "moment", "at": 3, "M": "5 kNm"}],
                          section={"shape": "IPE", "size": 200}, yield_strength="235 MPa")
    assert [r["R_kN (up +)"] for r in tri["reactions"]] == pytest.approx([12 + 5 / 6, 24 - 5 / 6], rel=1e-6)
    assert tri["check"]["agrees"] and tri["safety_factor_yield"] > 1


def test_mechanism_is_refused():
    with pytest.raises(structures.StructureError, match="mechanism"):
        structures.beam(4, [{"at": 0, "type": "roller"}], [{"type": "udl", "w": 1000}], I=1e-5)


def test_truss_and_frame_equilibrium():
    t = structures.truss([[0, 0], [4, 0], [2, 3]], [[0, 1], [1, 2], [0, 2]], {0: "pin", 1: "roller"},
                         [{"node": 2, "Fy": "-10 kN"}])
    forces = {tuple(m["member"]): m["N_kN"] for m in t["members"]}
    diagonal = math.hypot(2, 3)
    assert forces[(0, 2)] == pytest.approx(-5 * diagonal / 3, rel=1e-9)          # compression
    assert forces[(0, 1)] == pytest.approx(5 * 2 / 3, rel=1e-9)                  # tension
    assert t["check"]["agrees"]
    f = structures.frame([[0, 0], [0, 4], [6, 4], [6, 0]], [{"i": 0, "j": 1}, {"i": 1, "j": 2}, {"i": 2, "j": 3}],
                         {0: "fixed", 3: "fixed"}, [{"node": 1, "Fx": "10 kN"}],
                         member_loads=[{"member": 1, "q": "-5 kN/m"}], section={"shape": "IPE", "size": 300})
    assert f["check"]["agrees"] and f["static_indeterminacy"] == 3
    assert sum(r["Ry_kN"] for r in f["reactions"]) == pytest.approx(30.0, rel=1e-9)


def test_buckling_euler_and_ec3():
    r = structures.buckling("3 m", section={"shape": "HEB", "size": 200, "axis": "weak"}, yield_strength="355 MPa",
                            curve="c", load="500 kN")
    inertia = sections.section("HEB", size=200)["Iy_cm4"] * 1e-8
    assert r["P_cr_euler_kN"] == pytest.approx(math.pi ** 2 * E * inertia / 9 / 1e3, rel=1e-9)
    assert 0 < r["EN1993"]["chi"] < 1 and r["check"]["status"] == "unverified"


# --------------------------------------------------------------------------- #
# Strength and machine elements
# --------------------------------------------------------------------------- #

def test_plane_stress_mohr():
    r = strength.stress_state(sx="80 MPa", sy="-40 MPa", txy="30 MPa", yield_strength="250 MPa")
    radius = math.hypot(60, 30)
    assert r["principal_MPa"][0] == pytest.approx(20 + radius) and r["principal_MPa"][2] == pytest.approx(20 - radius)
    assert r["von_mises_MPa"] == pytest.approx(math.sqrt(80 ** 2 + 80 * 40 + 40 ** 2 + 3 * 30 ** 2))
    assert r["check"]["agrees"]


def test_fatigue_marin_and_goodman():
    se = strength.endurance_limit("700 MPa", surface="machined", d="32 mm")
    ka = 4.51 * 700 ** -0.265
    kb = 1.24 * 32 ** -0.107
    assert se["Se_MPa"] == pytest.approx(ka * kb * 350, rel=1e-9)
    r = strength.fatigue("100 MPa", "80 MPa", "700 MPa", "500 MPa", d="32 mm")
    assert r["goodman_n"] == pytest.approx(1 / (100 / se["Se_MPa"] + 80 / 700), rel=1e-9) and r["check"]["status"] == "unverified"
    failing = strength.fatigue("400 MPa", "300 MPa", "700 MPa", "500 MPa")
    assert "warnings" in failing and any("YIELDS" in w for w in failing["warnings"])


def test_lame_shrink_fit_hertz():
    cyl = strength.cylinder(p_inner="20 MPa", d_inner="100 mm", d_outer="140 mm")
    assert cyl["bore"]["hoop_MPa"] == pytest.approx(20 * (70 ** 2 + 50 ** 2) / (70 ** 2 - 50 ** 2))
    fit = strength.shrink_fit("50 mm", "0.05 mm", d_outer="100 mm", length="40 mm")
    assert fit["pressure_MPa"] == pytest.approx(210e3 * 0.05 * (100 ** 2 - 50 ** 2) / (2 * 50 * 100 ** 2))
    assert fit["check"]["status"] == "unverified"
    assert strength.hertz("sphere", "1 kN", "10 mm")["check"]["agrees"]


def test_shaft_bearing_gear_bolt_spring():
    shaft = elements.shaft_diameter(2, M="300 Nm", T="400 Nm", yield_strength="420 MPa")
    expected = (32 * 2 / (math.pi * 420e6) * math.sqrt(300 ** 2 + 0.75 * 400 ** 2)) ** (1 / 3) * 1e3
    assert shaft["static_d_mm"] == pytest.approx(expected) and shaft["static_check"]["status"] == "unverified"
    bearing = elements.bearing_life("30.7 kN", P="3 kN", speed="1500 rpm")
    assert bearing["L10_million_rev"] == pytest.approx((30.7 / 3) ** 3)
    assert bearing["L10h_hours"] == pytest.approx((30.7 / 3) ** 3 * 1e6 / (60 * 1500))
    gear = elements.gear_pair("2 mm", 20, 50, face_width="20 mm", torque="50 Nm", speed="1450 rpm")
    assert gear["centre_distance_mm"] == pytest.approx(70) and gear["tangential_force_N"] == pytest.approx(2500)
    assert 1.5 < gear["transverse_contact_ratio"] < 1.8
    assert elements.planetary(24, 72, sun="1000 rpm", ring=0)["carrier_rpm"] == pytest.approx(250)
    bolt = elements.bolt("M12", "8.8")
    assert bolt["stress_area_mm2"] == pytest.approx(84.3, rel=2e-3) and bolt["check"]["status"] == "unverified"
    spring = elements.spring("3 mm", "24 mm", 10, force="200 N")
    assert spring["rate_N_mm"] == pytest.approx(79.3e3 * 3 ** 4 / (8 * 24 ** 3 * 10)) and spring["check"]["agrees"]


def test_welds_and_belts():
    weld = elements.fillet_weld("4 mm", "100 mm", "S235", force="50 kN")
    assert weld["Fw_Rd_kN"] == pytest.approx(360 / (math.sqrt(3) * 0.8 * 1.25) * 4 * 100 / 1e3)
    belt = elements.belt("200 mm", "100 mm", "500 mm", friction=0.3)
    assert belt["check"]["agrees"]


# --------------------------------------------------------------------------- #
# Fits
# --------------------------------------------------------------------------- #

def test_iso_fits_known_values():
    r = fits.fit("H7/g6", 25)
    assert (r["hole"]["upper_deviation_um"], r["shaft"]["upper_deviation_um"], r["shaft"]["lower_deviation_um"]) == \
        (21, -7, -20)
    assert r["type"] == "clearance fit" and r["max_clearance_um"] == 41 and r["min_clearance_um"] == 7
    assert fits.fit("H7/p6", "50 mm")["type"] == "interference fit"
    assert fits.fit("H7/k6", 40)["type"] == "transition fit"
    with pytest.raises(fits.FitError, match="Δ rule"):
        fits.limits("K7", 20)


def test_iso_tables_agree_with_the_formulas():
    for letter in "defghkmnp":
        for size in (5, 8, 15, 25, 40, 60, 100, 150, 200, 300, 350, 450):
            for grade in (6, 7):
                check = fits.limits(f"{letter}{grade}", size)["check"]
                assert check["IT"]["agrees"] and check["deviation"].get("agrees", True), (letter, grade, size)


def test_stack_up_and_general_tolerances():
    r = fits.stack_up([{"nominal": 50, "tol": 0.1}, {"nominal": 20, "tol": 0.05, "direction": -1}])
    assert r["worst_case"]["max"] == pytest.approx(30.15) and r["rss_3sigma"]["half_range"] == pytest.approx(
        math.hypot(0.1, 0.05))
    assert r["check"]["agrees"]
    assert fits.general_tolerance(45, "m")["deviation_mm"] == "±0.3"


# --------------------------------------------------------------------------- #
# Dynamics, mechanisms
# --------------------------------------------------------------------------- #

def test_vibrations():
    r = dynamics.sdof("10 kg", "40 kN/m", zeta=0.05, F0="100 N", frequency="12 Hz")
    assert r["omega_n_rad_s"] == pytest.approx(math.sqrt(4000)) and r["check"]["agrees"]
    chain = dynamics.modes(masses=["1 kg", "1 kg"], springs=["1000 N/m", "1000 N/m"])
    assert chain["modes"][0]["omega_rad_s"] == pytest.approx(math.sqrt(1000 * (3 - math.sqrt(5)) / 2))
    assert chain["check"]["agrees"]
    critical = dynamics.critical_speed([{"at": "0.5 m", "m": "20 kg"}], "1 m", "40 mm")
    inertia = math.pi * 0.04 ** 4 / 64
    k = 48 * E * inertia                                         # centre load, span 1 m
    assert critical["rayleigh_rpm"] == pytest.approx(math.sqrt(k / 20) * 60 / (2 * math.pi), rel=1e-6)


def test_pendulum_large_amplitude_known_ratio():
    r = dynamics.pendulum("1 m", "90 deg")
    assert r["ratio_to_small_angle"] == pytest.approx(1.18034, rel=1e-5) and r["check"]["agrees"]


def test_inverse_kinematics_round_trip():
    for solution in dynamics.planar_ik("0.5 m", "0.4 m", "0.6 m", "0.3 m")["solutions"]:
        assert solution["check"]["agrees"]


def test_four_bar_and_slider_crank_checked_by_finite_differences():
    for angle in (0, 40, 135, 250):
        r = mechanisms.four_bar("40 mm", "120 mm", "80 mm", "100 mm", crank_angle=angle, omega="10 rad/s")
        assert r["check"]["agrees"], angle
    slider = mechanisms.slider_crank("50 mm", "200 mm", crank_angle=60, omega="3000 rpm")
    assert slider["check"]["agrees"] and slider["stroke_mm"] == pytest.approx(100)
    assert mechanisms.grashof(40, 120, 80, 100)["grashof"]


def test_cam_cycloidal_peaks():
    r = mechanisms.cam("20 mm", 120, "cycloidal", base_radius="40 mm", roller_radius="10 mm")
    assert r["check"]["agrees"] and r["max_pressure_angle_deg"] < 30


# --------------------------------------------------------------------------- #
# Fluids, thermodynamics, materials, practice
# --------------------------------------------------------------------------- #

def test_pipe_flow_and_pump_point():
    r = fluids.pipe("10 m3/h", "50 mm", "100 m")
    v = 10 / 3600 / (math.pi * 0.05 ** 2 / 4)
    assert r["velocity_m_s"] == pytest.approx(v) and r["check"]["agrees"]
    laminar = fluids.friction_factor(1000, 0.001)
    assert laminar["f"] == pytest.approx(0.064)
    point = fluids.pump_point([[0, 40], [10, 38], [20, 33], [30, 25]], static_head="10 m",
                              system_k=r["system_k_s2_m5"])
    assert point["check"]["agrees"] and 10 < point["flow"] < 30


def test_cycles_and_heat_transfer():
    otto = thermo.otto(9, heat_in="1800 kJ/kg")
    assert otto["efficiency"] == pytest.approx(1 - 9 ** -0.4) and otto["check"]["agrees"]
    assert thermo.diesel(18, 2)["check"]["agrees"]
    exch = thermo.exchanger("counterflow", m_hot="0.5 kg/s", Th_in="90 °C", m_cold="0.8 kg/s", Tc_in="15 °C",
                            UA="2 kW/K")
    assert exch["check"]["agrees"]
    wall = thermo.wall([{"thickness": "0.1 m", "k": "0.035 W/mK"}], "20 °C", "0 °C")
    assert wall["heat_flow_W"] == pytest.approx(20 * 0.35) and wall["check"]["status"] == "unverified"
    with pytest.raises(thermo.ThermoError):
        thermo.carnot("300 K", "500 K")


def test_materials_lookup_and_selection():
    assert [m["name"] for m in materials.lookup("AISI 4140")["materials"]] == ["42CrMo4+QT"]
    assert [m["name"] for m in materials.lookup("Fe360")["materials"]] == ["S235JR"]
    chosen = materials.select(min_yield="250 MPa", index="strong_beam")
    assert chosen["materials"][0]["index_relative"] == 1.0
    with pytest.raises(materials.MaterialError):
        materials.lookup("unobtainium")


def test_practice_helpers():
    assert practice.availability("500 h", "4 h")["availability"] == pytest.approx(500 / 504)
    weibull = practice.weibull([120, 190, 250, 310, 380, 460, 560, 700])
    assert 1.5 < weibull["beta"] < 2.5 and weibull["check"]["agrees"]
    chart = practice.xbar_r([[10, 10.2, 9.9], [10.1, 10, 10.3], [9.8, 10, 10.1]])
    rbar = np.mean([0.3, 0.3, 0.3])
    assert chart["limits"]["range"]["UCL"] == pytest.approx(2.574 * rbar)
    bend = practice.bend("2 mm", "2 mm", 90, k_factor=0.33)
    assert bend["bend_allowance_mm"] == pytest.approx(math.pi / 2 * (2 + 0.33 * 2))
    cut = practice.cutting("50 mm", cutting_speed="200 m/min")
    assert cut["rpm"] == pytest.approx(200_000 / (math.pi * 50))
    assert practice.oil_viscosity(46, 6.8, "100 °C")["nu_cSt"] == pytest.approx(6.8)
    assert practice.engine("81 mm", "77.4 mm", 4)["displacement_cc"] == pytest.approx(
        math.pi / 4 * 8.1 ** 2 * 7.74 * 4)


def test_a_bare_rpm_number_is_rpm_not_rad_s():
    """Review 2026-10-29: a bare number for an rpm parameter was read as rad/s (x 9.55 too fast)."""
    assert practice.cutting("50 mm", rpm=1000)["rpm"] == pytest.approx(1000)
    assert practice.cutting("50 mm", rpm=1000) == practice.cutting("50 mm", rpm="1000 rpm")
    bare = practice.engine("81 mm", "77.4 mm", 4, rpm=6000, torque="150 N*m")
    assert bare == practice.engine("81 mm", "77.4 mm", 4, rpm="6000 rpm", torque="150 N*m")
    assert bare["power_kW"] == pytest.approx(150 * 6000 * 2 * math.pi / 60 / 1e3)
    car = practice.vehicle([3.5, 1.0], 4.0, tyre="205/55 R16", rpm=3000)
    assert car == practice.vehicle([3.5, 1.0], 4.0, tyre="205/55 R16", rpm="3000 rpm")


# --------------------------------------------------------------------------- #
# Review fixes
# --------------------------------------------------------------------------- #

def test_shaft_worst_fibre_adds_compression_and_bending():
    r = strength.shaft_stress("20 mm", M="100 Nm", F="-10 kN")
    bending = 32 * 100 / (math.pi * 0.02 ** 3) / 1e6
    axial = 10e3 / (math.pi * 0.02 ** 2 / 4) / 1e6
    assert r["von_mises_MPa"] == pytest.approx(bending + axial)


def test_fatigue_mean_stress_above_uts_is_a_static_failure():
    r = strength.fatigue("50 MPa", "800 MPa", "700 MPa", "500 MPa", Se="200 MPa")
    assert r["life_cycles"].startswith("static failure")
    assert r["sn_curve"]["sigma_rev_equivalent_MPa"] is None


def test_pressure_vessel_thickness_none_when_pressure_exceeds_capacity():
    cyl = strength.cylinder(p_inner="300 MPa", d_inner="100 mm", d_outer="200 mm", allowable="100 MPa")
    assert cyl["required_thickness_mm"]["cylinder_EN13445"] is None
    assert cyl["required_thickness_mm"]["sphere_EN13445"] == pytest.approx(300 * 100 / (4 * 100 - 300))


def test_hertz_checks_use_an_independent_closed_form():
    estar = 1 / (2 * (1 - 0.3 ** 2) / 210e9)
    cylinder = strength.hertz("cylinder", "10 kN", "20 mm", length="30 mm")
    assert cylinder["check"]["p_max_MPa"] == pytest.approx(math.sqrt(10e3 * estar / (math.pi * 0.03 * 0.02)) / 1e6)
    assert cylinder["check"]["agrees"]
    sphere = strength.hertz("sphere", "1 kN", "10 mm")
    assert sphere["p_max_MPa"] == pytest.approx(sphere["check"]["p_max_MPa"])


def test_fine_thread_pitch_is_read_from_the_designation():
    fine = elements.bolt("M10x1.25", "8.8")
    assert fine["thread"] == "M10x1.25"
    assert fine["stress_area_mm2"] == pytest.approx(math.pi / 4 * (10 - 0.9382 * 1.25) ** 2)
    assert elements.bolt("M10", "8.8")["thread"] == "M10x1.5"
    with pytest.raises(elements.ElementError):
        elements.bolt("Mxx", "8.8")


def test_gear_check_is_a_boolean_also_with_profile_shift():
    shifted = elements.gear_pair("2 mm", 14, 30, profile_shift=(0.3, 0.1))
    assert shifted["check"]["agrees"] is True
    assert shifted["centre_distance_mm"] > 44


def test_water_vapour_pressure_interpolates_the_logarithm():
    props = fluids.fluid_properties("water", "25 °C")
    assert props["vapour_pressure_Pa"] == pytest.approx(3169, rel=0.01)          # IAPWS: 3.1699 kPa


def test_profile_area_matches_the_closed_form_with_fillets():
    ipe = sections.section("IPE", size=200)
    assert ipe["check"]["A_mm2_closed_form"] == pytest.approx(2 * 100 * 8.5 + 183 * 5.6 + (4 - math.pi) * 144)
    assert ipe["check"]["agrees"]


def test_truss_zero_length_member_and_projectile_below_ground_are_refused():
    with pytest.raises(structures.StructureError, match="zero length"):
        structures.truss([[0, 0], [0, 0], [1, 0]], [[0, 1], [1, 2]], {0: "pin", 2: "roller"}, [])
    with pytest.raises(dynamics.DynamicsError):
        dynamics.projectile("1 m/s", "0 deg", "-5 m")
