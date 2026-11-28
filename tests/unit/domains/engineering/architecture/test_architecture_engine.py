"""
engine/domains/engineering/architecture computations of the "Architecture & Civil Engineering" agent, each against values computed
independently here (hand formulas, published coefficients, tables) or a property that must hold:

  seismic (NTC 2018 spectrum parameters and ordinates, return periods, TR interpolation, the grid at a point, linear
  static forces, modal periods of known systems), loads (combinations, snow, wind), reinforced concrete (bending by
  hand, shear eq. 4.1.23 and 4.1.27), timber (beam and CLT bounds), geotechnics (EC7 factors, Boussinesq corner
  influence, Rankine / Coulomb / Mononobe-Okabe, wall thrusts, infinite slope, piles), building physics (U, Glaser
  by hand, dew point, zones, Sabine, mass law, dwelling rules), urban / condominium tables, survey (traverses,
  levelling, polar, transverse Mercator against engine/domains/humanities/geography, Gauss-Boaga offsets), computo, SAL, CPM schedules
  and MS Project XML, and the file readers on small fixtures.
"""

from __future__ import annotations

import math
import struct
import xml.etree.ElementTree as ET

import pytest

from engine.domains.engineering.architecture import ArchitectureError

ARGS = {"ag": 0.25, "F0": 2.4, "Tc_star": "0.3 s", "soil": "C", "q_factor": 3.9}


# --------------------------------------------------------------------------- #
# Seismic
# --------------------------------------------------------------------------- #

def test_spectrum_parameters_and_ordinates_soil_c():
    from engine.domains.engineering.architecture.seismic import spectrum

    data = spectrum(**ARGS, periods=[0.0, 0.3, 1.0, 3.0])
    cc = 1.05 * 0.3 ** -0.33
    assert data["SS"] == pytest.approx(1.70 - 0.60 * 2.4 * 0.25)
    assert data["CC"] == pytest.approx(cc) and data["TC"] == pytest.approx(cc * 0.3)
    assert data["TB"] == pytest.approx(cc * 0.1) and data["TD"] == pytest.approx(2.6)
    assert data["plateau_Se_g"] == pytest.approx(0.25 * 1.34 * 2.4)
    rows = {r["T_s"]: r for r in data["ordinates"]}
    assert rows[0.0]["Se_g"] == pytest.approx(0.25 * 1.34)                      # ag·S at T = 0
    assert rows[0.3]["Sd_g"] == pytest.approx(0.804 / 3.9)                      # plateau / q
    assert rows[1.0]["Se_g"] == pytest.approx(0.804 * cc * 0.3 / 1.0)
    assert rows[3.0]["Sd_g"] == pytest.approx(0.2 * 0.25)                       # lower bound 0.2 ag
    assert data["check"]["agrees"]
    vertical = spectrum(0.25, 2.4, "0.3 s", "C", component="vertical")
    assert vertical["Fv"] == pytest.approx(1.35 * 2.4 * 0.5) and vertical["TC"] == 0.15


def test_spectrum_damping_topography_and_refusals():
    from engine.domains.engineering.architecture.seismic import spectrum

    damped = spectrum(0.2, 2.5, 0.3, "A", "T2", damping="10 %")
    assert damped["eta"] == pytest.approx(math.sqrt(10 / 15)) and damped["S"] == pytest.approx(1.2)
    half = spectrum(0.2, 2.5, 0.3, "A", "T4", h_over_H=0.5)
    assert half["ST"] == pytest.approx(1.2)
    assert spectrum(0.2, 2.5, 0.3, damping=5)["eta"] == pytest.approx(1.0)       # bare 5 = 5 %
    for bad in ({"soil": "S1"}, {"topography": "T9"}):
        with pytest.raises(ArchitectureError):
            spectrum(0.2, 2.5, 0.3, **bad)
    with pytest.raises(ArchitectureError):
        spectrum(0.2, 9.0, 0.3)


def test_return_periods_and_interpolation():
    from engine.domains.engineering.architecture.seismic import interpolate_tr, return_period

    rows = return_period(50, "II", ["SLO", "SLD", "SLV", "SLC"])["return_periods"]
    assert [round(r["TR_years"]) for r in rows] == [30, 50, 475, 975]
    strategic = return_period("50 years", "IV", "SLV")
    assert strategic["VR_years"] == 100 and strategic["return_periods"][0]["TR_years"] == pytest.approx(949.1, 0.01)
    assert return_period(10, "I")["VR_years"] == 35                             # VR at least 35 years
    values = {475: {"ag": 0.2, "F0": 2.4, "Tc": 0.3}, 975: {"ag": 0.26, "F0": 2.45, "Tc": 0.32}}
    middle = interpolate_tr(math.sqrt(475 * 975), values)
    assert middle["ag_g"] == pytest.approx(math.sqrt(0.2 * 0.26))               # log-linear: geometric mean
    assert interpolate_tr(475, values)["F0"] == pytest.approx(2.4)


def test_site_parameters_from_a_grid_file(tmp_path):
    from engine.domains.engineering.architecture.seismic import site_parameters

    def row(i, lon, lat, scale):
        values = []
        for tr in (30, 50, 72, 101, 140, 201, 475, 975, 2475):
            values += [scale * tr ** 0.3, 2.4, 0.3]          # ag in g/10 as published
        return " ".join([str(i), str(lon), str(lat)] + [f"{v:.4f}" for v in values])

    grid = tmp_path / "grid.txt"
    grid.write_text("ID LON LAT ...\n" + "\n".join([row(1, 12.40, 41.90, 0.3), row(2, 12.50, 41.90, 0.3),
                                                     row(3, 12.40, 41.95, 0.3), row(4, 12.50, 41.95, 0.3),
                                                     row(5, 14.0, 40.0, 0.9)]))
    data = site_parameters(41.92, 12.45, 475, grid)
    assert data["ag_g"] == pytest.approx(0.03 * 475 ** 0.3, rel=1e-3)
    assert data["F0"] == pytest.approx(2.4) and len(data["nodes"]) == 4
    assert all(n["distance_km"] < 6 for n in data["nodes"])
    with pytest.raises(ArchitectureError):
        site_parameters(45.0, 9.0, 475, grid)                                   # far outside the grid


def test_linear_static_forces():
    from engine.domains.engineering.architecture.seismic import linear_static, spectrum

    data = linear_static(["3000 kN"] * 4, ["3.2 m", "6.4 m", "9.6 m", "12.8 m"], ARGS)
    t1 = 0.075 * 12.8 ** 0.75
    spec = spectrum(**ARGS, periods=[t1])
    sd = next(r["Sd_g"] for r in spec["ordinates"] if abs(r["T_s"] - t1) < 1e-12)
    assert data["T1_s"] == pytest.approx(t1) and data["lambda"] == 0.85
    assert data["Fh_kN"] == pytest.approx(sd * 12000 * 0.85)
    forces = [s["F_kN"] for s in data["storeys"]]
    assert forces[3] / forces[0] == pytest.approx(4.0) and data["check"]["agrees"]
    assert data["storeys"][0]["shear_below_kN"] == pytest.approx(data["Fh_kN"])
    tall = linear_static(["3000 kN"] * 2, ["3 m", "6 m"], ARGS, period="3 s")
    assert "NOT allowed" in tall["warning"]


def test_modal_periods_of_known_systems():
    from engine.domains.engineering.architecture.seismic import modal

    one = modal(["1000 kN"], ["50000 kN/m"], ["3 m"], ARGS)
    mass = 1e6 / 9.80665
    assert one["modes"][0]["T_s"] == pytest.approx(2 * math.pi * math.sqrt(mass / 5e7))
    assert one["base_shear_CQC_kN"] == pytest.approx(one["modes"][0]["Sd_g"] * 1000)
    two = modal(["1000 kN"] * 2, ["50000 kN/m"] * 2, ["3 m", "6 m"], ARGS)
    omega2 = sorted(((3 - math.sqrt(5)) / 2 * 5e7 / mass, (3 + math.sqrt(5)) / 2 * 5e7 / mass))
    assert [m["T_s"] for m in two["modes"]] == pytest.approx([2 * math.pi / math.sqrt(w) for w in omega2])
    assert two["check"]["agrees"] and two["modes_for_85pct_mass"] == 1
    assert two["storeys"][0]["shear_CQC_kN"] >= two["storeys"][1]["shear_CQC_kN"]


# --------------------------------------------------------------------------- #
# Loads, concrete, timber
# --------------------------------------------------------------------------- #

def test_combinations_snow_and_wind():
    from engine.domains.engineering.architecture.loads import combinations, imposed_load, snow_load, wind_pressure

    data = combinations(3, 2, [{"category": "A", "value": 2}, {"category": "snow", "value": 1.2}])["combinations"]
    assert data["ULS_A1"]["value"] == pytest.approx(1.3 * 3 + 1.5 * 2 + 1.5 * 2 + 1.5 * 0.5 * 1.2)
    assert data["SLS_quasi_permanent"]["value"] == pytest.approx(5 + 0.3 * 2)
    assert data["SLS_frequent"]["value"] == pytest.approx(5 + 0.5 * 2)
    assert imposed_load("C2")["qk_kN_m2"] == 4.0
    snow = snow_load("II", "400 m", 25)
    assert snow["qsk_kN_m2"] == pytest.approx(0.85 * (1 + (400 / 481) ** 2)) and snow["mu1"] == 0.8
    assert snow_load("III", "100 m", "45 deg")["mu1"] == pytest.approx(0.8 * 15 / 30)
    wind = wind_pressure(3, "100 m", "10 m", "III", cp=0.8)
    ce = 0.2 ** 2 * math.log(100) * (7 + math.log(100))
    assert wind["ce"] == pytest.approx(ce) and wind["cr"] == pytest.approx(1.0, abs=1e-3)
    assert wind["p_kN_m2"] == pytest.approx(0.5 * 1.25 * (27 * wind["cr"]) ** 2 * ce * 0.8 / 1e3)
    assert wind_pressure(1, "1200 m", "10 m", "II")["ca"] == pytest.approx(1 + 0.40 * (1200 / 1000 - 1))


def test_rc_section_bending_and_shear_by_hand():
    from engine.domains.engineering.architecture.concrete import rc_section

    data = rc_section("30 cm", "50 cm", {"n": 4, "diameter": "16 mm"}, d="460 mm", M_Ed="120 kNm", V_Ed="60 kN")
    as1 = 4 * math.pi * 16 ** 2 / 4
    fyd, fcd = 450 / 1.15, 0.85 * 25 / 1.5
    x = as1 * fyd / (0.8 * 300 * fcd)
    assert data["bending"]["x_mm"] == pytest.approx(x, rel=1e-6)
    assert data["bending"]["M_Rd_kNm"] == pytest.approx(as1 * fyd * (460 - 0.4 * x) / 1e6, rel=1e-6)
    assert data["check"]["agrees"] and data["bending"]["tension_steel_yields"]
    k = 1 + math.sqrt(200 / 460)
    rho = as1 / (300 * 460)
    v = 0.18 * k * (100 * rho * 25) ** (1 / 3) / 1.5 * 300 * 460 / 1e3
    assert data["shear"]["V_Rd_no_stirrups_kN"] == pytest.approx(v, rel=1e-6)
    stirrups = rc_section("30 cm", "50 cm", {"n": 4, "diameter": "16 mm"}, d="460 mm",
                          Asw={"n": 2, "diameter": "8 mm"}, s="20 cm", V_Ed="90 kN")
    asw = 2 * math.pi * 8 ** 2 / 4
    assert stirrups["shear"]["V_Rsd_kN"] == pytest.approx(0.9 * 460 * asw / 200 * fyd * 2.5 / 1e3, rel=1e-3)
    weak = rc_section("30 cm", "50 cm", "2 cm2", d="460 mm", M_Ed="200 kNm")
    assert any("below the minimum" in w for w in weak["warnings"])
    assert any("bending NOT verified" in w for w in weak["warnings"])
    with pytest.raises(ArchitectureError):
        rc_section("30 cm", "50 cm", "8 cm2", concrete="C90/105", d="46 cm")


def test_timber_beam_and_clt_bounds():
    from engine.domains.engineering.architecture.timber import clt_panel, timber_beam

    data = timber_beam("4 m", "10 cm", "20 cm", "C24", G1="0.5 kN/m", G2="1 kN/m", Q="2 kN/m")
    w = 1.3 * 0.5 + 1.5 * 1 + 1.5 * 2
    m = w * 16 / 8
    assert data["ULS"]["M_Ed_kNm"] == pytest.approx(m)
    assert data["ULS"]["sigma_m_d_MPa"] == pytest.approx(m * 1e3 / (0.1 * 0.2 ** 2 / 6) / 1e6)
    assert data["ULS"]["f_m_d_MPa"] == pytest.approx(0.8 * 1.0 * 24 / 1.5)
    inst_q = 5 * 2e3 * 4 ** 4 / (384 * 11000e6 * 0.1 * 0.2 ** 3 / 12) * 1e3
    assert data["SLS"]["w_inst_Q_mm"] == pytest.approx(inst_q)
    assert timber_beam("4 m", "10 cm", "10 cm", "C24")["kh"] == pytest.approx(min(1.5 ** 0.2, 1.3))
    layers = [{"thickness": "40 mm", "orientation": 0}, {"thickness": "20 mm", "orientation": 90},
              {"thickness": "40 mm", "orientation": 0}]
    short, long_ = clt_panel(layers, "2 m"), clt_panel(layers, "200 m")
    assert short["check"]["ratio"] < long_["check"]["ratio"] <= 1.0
    assert long_["check"]["ratio"] == pytest.approx(1.0, abs=1e-4)
    solid = clt_panel([{"thickness": "100 mm", "orientation": 0}], "4 m")
    assert solid["EI_eff_kNm2_per_width"] == pytest.approx(11000e6 * 0.1 ** 3 / 12 / 1e3)


# --------------------------------------------------------------------------- #
# Geotechnics
# --------------------------------------------------------------------------- #

def test_bearing_capacity_factors_and_undrained():
    from engine.domains.engineering.architecture.geotech import bearing_capacity

    drained = bearing_capacity("2 m", D="1 m", phi=30, gamma=19, V="400 kN")["cases"]["drained"]
    assert drained["Nq"] == pytest.approx(18.401, abs=1e-3) and drained["Ngamma"] == pytest.approx(20.093, abs=1e-3)
    assert drained["Nc"] == pytest.approx(30.140, abs=1e-3)
    assert drained["q_ult_kPa"] == pytest.approx(19 * 18.401 + 0.5 * 19 * 2 * 20.093, rel=1e-4)
    undrained = bearing_capacity("2 m", "2 m", D="1 m", cu="50 kPa", V="300 kN")
    case = undrained["cases"]["undrained"]
    assert case["q_ult_kPa"] == pytest.approx((math.pi + 2) * 50 * 1.2 + 19)
    assert undrained["R_d_kN"] == pytest.approx(case["q_ult_kPa"] * 4 / 2.3)
    eccentric = bearing_capacity("2 m", phi=30, e_B="0.2 m", V="100 kN")
    assert eccentric["B_eff_m"] == pytest.approx(1.6)
    with pytest.raises(ArchitectureError):
        bearing_capacity("2 m", phi=30, e_B="1.2 m")


def test_boussinesq_corner_and_settlement():
    from engine.domains.engineering.architecture.geotech import _corner, settlement

    assert _corner(1.0, 1.0, 1.0, 1.0) == pytest.approx(0.1752, abs=2e-4)      # Fadum chart m = n = 1
    assert _corner(1.0, 2.0, 2.0, 1.0) == pytest.approx(0.2325, abs=3e-4)      # m = n = 2
    data = settlement("100 kPa", "2 m", "2 m", [{"thickness": "1 m", "gamma": 19, "Eoed": "10 MPa"}],
                      sublayer="1 m")
    delta = 4 * _corner(1e5, 1.0, 1.0, 0.5)
    assert data["settlement_mm"] == pytest.approx(delta / 1e7 * 1.0 * 1e3) and data["check"]["agrees"]
    clay = settlement("100 kPa", "2 m", "2 m", [{"thickness": "2 m", "gamma": 18, "Cc": 0.3, "e0": 0.9}],
                      water_depth="0 m")
    assert clay["settlement_mm"] > 0


def test_earth_pressures():
    from engine.domains.engineering.architecture.geotech import earth_pressure, mononobe_okabe

    data = earth_pressure(30)
    assert data["Ka_Rankine"] == pytest.approx(1 / 3) and data["Kp_Rankine"] == pytest.approx(3.0)
    assert data["K0"] == pytest.approx(0.5) and data["check"]["agrees"]
    assert mononobe_okabe(30, 10, 0, 0, 0, 0) == pytest.approx(earth_pressure(30, 10)["Ka_Coulomb"])
    seismic = earth_pressure(30, 0, kh=0.1, kv=0.05, gamma=19, height="4 m")
    assert seismic["KAE_Mononobe_Okabe_kv_down"] > data["Ka_Rankine"]
    with pytest.raises(ArchitectureError):
        mononobe_okabe(20, 0, 15, 0, 0.3, 0)


def test_retaining_wall_thrusts_and_checks():
    from engine.domains.engineering.architecture.geotech import retaining_wall

    data = retaining_wall("4 m", "30 cm", "50 cm", "50 cm", "0.8 m", "1.7 m", 30, surcharge="10 kPa")
    assert data["base_width_m"] == pytest.approx(3.0) and data["check"]["agrees"]
    assert data["sum_weights_kN_m"] == pytest.approx(25 * (3 * 0.5 + 0.4 * 4) + 19 * 1.7 * 4)
    ka = 1 / 3
    assert data["sliding"]["H_d_kN_m"] == pytest.approx(1.3 * 0.5 * ka * 19 * 4.5 ** 2 + 1.5 * ka * 10 * 4.5)
    assert data["overturning"]["ratio"] < 1
    seismic = retaining_wall("4 m", "30 cm", "50 cm", "50 cm", "0.8 m", "1.7 m", 30, kh=0.1, kv=0.05)
    assert seismic["seismic"]["thrust_kN_m"] > 0.5 * ka * 19 * 4.5 ** 2


def test_slope_matches_the_infinite_slope_and_m2_is_lower():
    from engine.domains.engineering.architecture.geotech import slope_stability

    data = slope_stability([[0, 0], [10, 0], [30, 10], [45, 10]], 30, c=0, gamma=19)
    infinite = math.tan(math.radians(30)) / 0.5
    assert data["infinite_slope_FS"] == pytest.approx(infinite)
    assert data["FS_min"] == pytest.approx(infinite, rel=0.05)
    assert data["design_M2"]["FS"] < data["FS_min"] and data["check"]["agrees"]
    cohesive = slope_stability([[0, 0], [10, 0], [30, 10], [45, 10]], 30, c="10 kPa", gamma=19)
    assert cohesive["FS_min"] > data["FS_min"]


def test_pile_capacity_clay_by_hand():
    from engine.domains.engineering.architecture.geotech import pile_capacity

    data = pile_capacity("0.5 m", "10 m", [{"thickness": "12 m", "soil": "clay", "cu": "60 kPa", "gamma": 19}])
    shaft = 0.45 * 60 * math.pi * 0.5 * 10
    base = 9 * 60 * math.pi * 0.25 ** 2
    assert data["R_shaft_cal_kN"] == pytest.approx(shaft) and data["base"]["Rb_kN"] == pytest.approx(base)
    assert data["R_c_d_kN"] == pytest.approx((base / 1.35 + shaft / 1.15) / 1.70)
    assert pile_capacity("0.5 m", "10 m", [{"thickness": "12 m", "soil": "clay", "cu": "60 kPa"}],
                         verticals=10)["xi_used"] == pytest.approx(1.40)
    with pytest.raises(ArchitectureError):
        pile_capacity("0.5 m", "10 m", [{"thickness": "5 m", "soil": "clay", "cu": "60 kPa"}])


# --------------------------------------------------------------------------- #
# Building physics and dwelling rules
# --------------------------------------------------------------------------- #

WALL = [{"name": "plaster", "thickness": "1.5 cm", "conductivity": "0.7 W/mK", "mu": 10},
        {"name": "mineral wool", "thickness": "10 cm", "conductivity": "0.04 W/mK", "mu": 1},
        {"name": "concrete", "thickness": "15 cm", "conductivity": "2.0 W/mK", "mu": 80}]


def test_u_value_and_reference_values():
    from engine.domains.engineering.architecture.physics import u_value

    data = u_value(WALL, climate_zone="E")
    total = 0.13 + 0.015 / 0.7 + 0.1 / 0.04 + 0.15 / 2.0 + 0.04
    assert data["U_W_m2K"] == pytest.approx(1 / total)
    assert data["DM_26_6_2015"]["reference_building_U"] == 0.26 and not data["DM_26_6_2015"]["meets_reference"]
    roof = u_value([{"thickness": "20 cm", "conductivity": "0.035 W/mK"}], direction="up", element="roof",
                   climate_zone="B")
    assert roof["Rsi"] == 0.10 and roof["DM_26_6_2015"]["reference_building_U"] == 0.35


def test_glaser_by_hand_and_a_safe_wall():
    from engine.domains.engineering.architecture.physics import glaser, psat

    data = glaser(WALL, "20 °C", "50 %", "-5 °C", "80 %")["design_condition"]
    assert data["condensation"] and data["condensing_interfaces"][0]["interface"] == "after mineral wool"
    rows = data["interfaces"]
    pi, pe, pc = 0.5 * psat(20), 0.8 * psat(-5), rows[2]["psat_Pa"]
    rate = 2e-10 * ((pi - pc) / 0.25 - (pc - pe) / 12.0) * 86400 * 1e3
    assert data["condensing_interfaces"][0]["rate_g_m2_day"] == pytest.approx(rate)
    assert psat(20) == pytest.approx(2337, abs=2)
    safe = glaser(list(reversed(WALL)), "20 °C", "50 %", "-5 °C", "80 %")["design_condition"]
    assert not safe["condensation"]


def test_glaser_yearly_cycle_and_surface():
    from engine.domains.engineering.architecture.physics import glaser, surface_condensation

    mild = [{"T_out": f"{t} °C", "RH_out": 70} for t in (5, 6, 9, 13, 17, 21, 24, 24, 20, 15, 10, 6)]
    year = glaser(WALL, "20 °C", "50 %", months=mild)["yearly"]
    assert year["dries_out_in_the_year"] and year["max_accumulated_g_m2"] > 0
    surface = surface_condensation("20 °C", "65 %", "-5 °C", U="1.8 W/m2K")
    assert surface["dew_point_C"] == pytest.approx(13.2, abs=0.1) and surface["mould_risk"]
    good = surface_condensation("20 °C", "50 %", "0 °C", U="0.25 W/m2K")
    assert not good["mould_risk"]


def test_zones_energy_acoustics_daylight():
    from engine.domains.engineering.architecture.physics import (acoustic_requirements, climate_zone, daylight, heating_energy,
                                             mass_law, reverberation)

    assert [climate_zone(g)["zone"] for g in (600, 601, 900, 1400, 2100, 3000, 3001)] == list("ABBCDEF")
    energy = heating_energy([{"U": "0.3 W/m2K", "area": "120 m2"}], "300 m3", 2404)
    assert energy["Q_need_kWh"] == pytest.approx(0.024 * (36 + 0.34 * 0.5 * 300) * 2404)
    room = reverberation("200 m3", [{"area": "80 m2", "alpha": 0.05}, {"area": "100 m2", "alpha": 0.3}])
    assert room["bands"][0]["T_Sabine_s"] == pytest.approx(0.161 * 200 / 34) and room["check"]["agrees"]
    assert mass_law("300 kg/m2")["Rw_dB"] == pytest.approx(37.5 * math.log10(300) - 42)
    assert acoustic_requirements("E")["D2m_nT_w_min_dB"] == 48
    light = daylight("2.2 m2", "14 m2", "60 m2")
    assert light["FLDm_pct"] == pytest.approx(100 * 2.2 * 0.75 * 0.5 / (60 * 0.4)) and light["one_eighth_verified"]


def test_dwelling_check_rules():
    from engine.domains.engineering.architecture.physics import dwelling_check

    data = dwelling_check([{"name": "camera", "use": "bedroom_double", "area": "13 m2", "height": "2.7 m",
                            "window_area": "1.5 m2"},
                           {"name": "soggiorno", "use": "living", "area": "20 m2", "height": "2.6 m",
                            "window_area": "3 m2"},
                           {"name": "bagno", "use": "bathroom", "area": "5 m2", "height": "2.4 m"}], occupants=3)
    text = " ".join(data["warnings"])
    assert not data["verified"] and "below 14 m²" in text and "1/8" in text and "2.60 m" in text
    assert data["area_needed_for_occupants_m2"] == 42
    ok = dwelling_check([{"use": "living", "area": "28 m2", "height": "2.7 m", "window_area": "4 m2"}],
                        occupants=1, studio_flat=True)
    assert ok["verified"]


# --------------------------------------------------------------------------- #
# Urban planning, condominium, valuation
# --------------------------------------------------------------------------- #

def test_areas_split_and_indices():
    from engine.domains.engineering.architecture.urban import polygon_area, split_area, urban_indices

    lot = [[0, 0], [30, 0], [30, 20], [0, 20]]
    assert polygon_area(lot)["area_m2"] == 600 and polygon_area(lot)["check"]["agrees"]
    concave = polygon_area([[0, 0], [10, 0], [10, 10], [5, 5], [0, 10]])
    assert concave["area_m2"] == pytest.approx(75)
    split = split_area(lot, "200 m2", side=1)
    assert split["offset_from_side_m"] == pytest.approx(20 / 3) and split["check"]["agrees"]
    assert split["remaining_part"]["area_m2"] == pytest.approx(400)
    data = urban_indices("1000 m2", [{"area": 200, "height": 3}] * 2, footprint="200 m2",
                         limits={"IF": 1.0, "RC": 0.3}, distances=[{"to": "north", "distance": 8}])
    assert data["IF_m3_m2"] == pytest.approx(1.2) and len(data["warnings"]) == 2


def test_condominium_tables_and_values():
    from engine.domains.engineering.architecture.urban import (cadastral_value, commercial_area, expense_split, millesimal,
                                           stair_table, valuation)

    table = millesimal([{"name": "A", "area": 80}, {"name": "B", "area": 95, "coefficients": {"floor": 1.05}},
                        {"name": "C", "virtual_area": 60}])
    assert sum(u["thousandths"] for u in table["units"]) == pytest.approx(1000)
    assert table["units"][0]["thousandths"] == pytest.approx(1000 * 80 / 239.75, abs=0.01)
    stairs = stair_table([{"name": "A", "thousandths": 400, "floor": 0}, {"name": "B", "thousandths": 600, "floor": 2}])
    assert stairs["units"][0]["stair_thousandths"] == pytest.approx(500 * 0.4 + 500 * 1 / 4)
    split = expense_split(100, {"A": 1, "B": 1, "C": 1})
    assert sorted(split["shares"].values()) == [33.33, 33.33, 33.34]
    area = commercial_area("90 m2", balconies="30 m2", annexes_separate="10 m2", garden="120 m2")
    assert area["commercial_area_m2"] == pytest.approx(90 + 7.5 + 0.5 + 2.5 + 9 + 0.6)
    assert cadastral_value(800, "A/2")["value"] == pytest.approx(800 * 1.05 * 160)
    assert cadastral_value(800, "A/3", "registro", first_home=True)["coefficient"] == 110
    value = valuation("90 m2", [{"price": 200000, "area": 100}, {"price": 180000, "area": 90,
                                                                  "adjustments": {"floor": -5}}], 1800, 2200)
    assert value["mean_unit_price"] == pytest.approx((2000 + 1900) / 2) and value["OMI"]["inside"]


# --------------------------------------------------------------------------- #
# Survey and coordinate systems
# --------------------------------------------------------------------------- #

def test_closed_and_linked_traverses():
    from engine.domains.engineering.architecture.survey import traverse

    closed = traverse([0, 0], 100, [100.001, 100, 99.999, 100.002], [100, 100.01, 100, 99.99])
    assert closed["angular_misclosure"] == pytest.approx(0.002) and closed["check"]["agrees"]
    assert closed["linear_misclosure_m"] == pytest.approx(0.0169, abs=5e-4)
    linked = traverse({"E": 0, "N": 0}, 0, [100, 100, 100.003], [100, 100], closed=False, end=[100.02, 100],
                      end_azimuth=300)
    assert linked["angular_misclosure"] == pytest.approx(0.003)
    assert linked["points"][-1]["E"] == pytest.approx(100.02) and linked["points"][-1]["N"] == pytest.approx(100)
    gon = math.pi / 200
    end_e = 100 * math.sin(99.999 * gon) + 100 * math.sin(399.998 * gon)       # azimuths after the correction
    end_n = 100 * math.cos(99.999 * gon) + 100 * math.cos(399.998 * gon)
    assert linked["linear_misclosure_m"] == pytest.approx(math.hypot(end_e - 100.02, end_n - 100))


def test_levelling_polar_and_setting_out():
    from engine.domains.engineering.architecture.survey import levelling, polar, setting_out

    line = levelling("100 m", [{"backsight": 1.5, "foresight": 1.2, "distance": 50},
                               {"backsight": 1.1, "foresight": 1.6, "distance": 60}], end_height="99.805 m")
    assert line["misclosure_mm"] == pytest.approx(-5) and line["points"][-1]["height_m"] == pytest.approx(99.805)
    shot = polar({"E": 0, "N": 0, "H": 10}, [{"hz": 50, "v": 100, "slope_distance": 100, "target_height": 1.5}],
                 orientation=0, instrument_height="1.5 m")["points"][0]
    assert shot["E"] == pytest.approx(100 / math.sqrt(2)) and shot["H"] == pytest.approx(10 + 0.87 * 1e4 / 12742000)
    oriented = polar({"E": 0, "N": 0}, [{"hz": 0, "slope_distance": 10}], backsight={"E": 10, "N": 0},
                     backsight_hz=0)
    assert oriented["orientation"] == pytest.approx(100)
    out = setting_out({"E": 0, "N": 0}, [{"name": "P", "E": 10, "N": 10}], backsight={"E": 0, "N": 50})
    assert out["points"][0]["angle_from_backsight"] == pytest.approx(50)


def test_transverse_mercator_and_gauss_boaga():
    from engine.domains.engineering.architecture.survey import tm_forward, tm_inverse, transform
    from engine.domains.humanities.geography import coords

    e, n = tm_forward(45.4642, 9.19, 9.0)
    utm = coords.to_utm(45.4642, 9.19)
    assert e == pytest.approx(utm["easting"], abs=1e-3) and n == pytest.approx(utm["northing"], abs=1e-3)
    assert tm_inverse(e, n, 9.0) == pytest.approx((45.4642, 9.19), abs=1e-8)
    gb = transform([[45.4642, 9.19]], "WGS84", "GB_W", use_pyproj=False)
    ge, gn = gb["points"][0]["out"][:2]
    assert ge - e == pytest.approx(1_000_000, abs=150) and gn - n == pytest.approx(0, abs=150)
    assert gb["check"]["agrees"] and "METRE" in gb["warning"]
    east = transform([[41.9, 12.5]], "WGS84", "GB_E", use_pyproj=False)["points"][0]["out"]
    assert 2_200_000 < east[0] < 2_400_000
    with pytest.raises(ArchitectureError):
        transform([[0, 0]], "WGS84", "CASSINI")


# --------------------------------------------------------------------------- #
# Quantities, SAL, schedule
# --------------------------------------------------------------------------- #

def test_bill_of_quantities_and_progress():
    from engine.domains.engineering.architecture.quantities import bill_of_quantities, progress

    data = bill_of_quantities([
        {"code": "A.01", "description": "masonry", "unit": "m2", "price": 45.5, "category": "walls",
         "measures": [{"label": "wall 1", "parts": 2, "length": 5.0, "height": 3.0},
                      {"label": "door", "parts": -1, "length": 0.9, "height": 2.1}]},
        {"code": "B.02", "description": "plaster", "unit": "m2", "price": 18.0, "quantity": 100}],
        safety_costs=500, discount_pct=10, vat_pct=10)
    q1 = round(30 - 1.89, 2)
    works = 1279.01 + 1800                                  # 28.11 x 45.5 = 1279.005, rounded half up
    assert data["items"][0]["quantity"] == pytest.approx(q1) and data["works_total"] == pytest.approx(works)
    assert data["net_total"] == pytest.approx(round(works - round(works * 0.1, 2), 2) + 500)
    assert data["check"]["agrees"] and data["total_with_vat"] == pytest.approx(round(data["net_total"] * 1.1, 2))
    with pytest.raises(ArchitectureError):
        bill_of_quantities([{"code": "X", "quantity": 1}])                      # no price: never invented
    sal = progress([{"code": "A.01", "price": 100, "done": 10}], discount_pct=10, previous=200)
    assert sal["net_works_to_date"] == 900 and sal["retention"] == 4.5
    assert sal["certificate_amount"] == pytest.approx(900 - 4.5 - 200) and sal["check"]["agrees"]


def test_cpm_schedule_and_ms_project_xml():
    from engine.domains.engineering.architecture.quantities import ms_project_xml, schedule

    tasks = [{"id": "A", "duration": 3}, {"id": "B", "duration": 2, "after": ["A"]},
             {"id": "C", "duration": 4, "after": ["A"]}, {"id": "D", "duration": 1, "after": ["B", "C"]}]
    plan = schedule(tasks, start_date="2026-10-12")
    assert plan["duration_days"] == 8 and plan["critical_path"] == ["A", "C", "D"]
    floats = {t["id"]: t["float"] for t in plan["tasks"]}
    assert floats["B"] == 2 and plan["check"]["agrees"]
    assert plan["tasks"][0]["start"] == "2026-10-12" and plan["finish_date"] == "2026-10-21"   # 8 working days
    root = ET.fromstring(ms_project_xml(plan, "Casa"))
    ns = {"p": "http://schemas.microsoft.com/project"}
    assert len(root.findall("p:Tasks/p:Task", ns)) == 4
    assert len(root.findall("p:Tasks/p:Task/p:PredecessorLink", ns)) == 4
    with pytest.raises(ArchitectureError):
        schedule([{"id": "A", "duration": 1, "after": ["B"]}, {"id": "B", "duration": 1, "after": ["A"]}])


# --------------------------------------------------------------------------- #
# Readers
# --------------------------------------------------------------------------- #

def test_gsi_landxml_and_rinex(tmp_path):
    from engine.domains.engineering.architecture.readers import read_gsi, read_landxml, read_rinex

    gsi = tmp_path / "job.gsi"
    gsi.write_text("110001+00000101 21.322+05000000 22.322+10000000 31..00+00012345 87..10+00001500\n"
                   "*110002+0000000000000102 21.322+0000000020000000 31..06+0000000000123456\n")
    data = read_gsi(gsi)
    first, second = data["observations"]
    assert first["point"] == "101" and first["hz"] == pytest.approx(50.0) and first["v"] == pytest.approx(100.0)
    assert first["slope_distance"] == pytest.approx(12.345) and first["target_height"] == pytest.approx(1.5)
    assert second["point"] == "102" and second["hz"] == pytest.approx(200.0)
    assert second["slope_distance"] == pytest.approx(12.3456)
    xml = tmp_path / "points.xml"
    xml.write_text('<?xml version="1.0"?><LandXML xmlns="http://www.landxml.org/schema/LandXML-1.2">'
                   '<Units><Metric linearUnit="meter"/></Units><CgPoints>'
                   '<CgPoint name="P1">5034000.123 514000.456 120.5</CgPoint></CgPoints></LandXML>')
    point = read_landxml(xml)["points"][0]
    assert point["E"] == pytest.approx(514000.456) and point["N"] == pytest.approx(5034000.123)
    bomb = tmp_path / "bomb.xml"
    bomb.write_text('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><LandXML>&a;</LandXML>')
    with pytest.raises(ArchitectureError):
        read_landxml(bomb)
    rinex = tmp_path / "base.26o"
    lines = [("     3.04           OBSERVATION DATA    M                   ", "RINEX VERSION / TYPE"),
             ("MILA                                                        ", "MARKER NAME"),
             ("  4398306.1960   704149.9210  4550154.6520                  ", "APPROX POSITION XYZ"),
             ("G    4 C1C L1C C2W L2W                                      ", "SYS / # / OBS TYPES"),
             ("    30.000                                                  ", "INTERVAL"),
             ("                                                            ", "END OF HEADER")]
    rinex.write_text("".join(f"{a:<60}{b}\n" for a, b in lines) + "> 2026 10 10 00 00  0.0000000  0  8\n" * 3)
    header = read_rinex(rinex)
    assert header["marker"] == "MILA" and header["epochs"] == 3 and header["interval_s"] == 30
    lat, lon, _h = header["approx_lat_lon_h"]
    assert lat == pytest.approx(45.8, abs=0.3) and lon == pytest.approx(9.1, abs=0.3)
    assert {"C1C", "L1C", "C2W", "L2W"} <= set(header["observation_types"])


def test_las_header_ifc_text_and_price_lists(tmp_path):
    from engine.domains.engineering.architecture.readers import ifc_summary, read_las, read_price_list

    head = bytearray(375)
    head[:4] = b"LASF"
    head[24], head[25] = 1, 2
    struct.pack_into("<H", head, 94, 227)
    struct.pack_into("<I", head, 96, 227)
    struct.pack_into("<B", head, 104, 1)
    struct.pack_into("<H", head, 105, 28)
    struct.pack_into("<I", head, 107, 123456)
    struct.pack_into("<3d", head, 131, 0.001, 0.001, 0.001)
    struct.pack_into("<6d", head, 179, 110.0, 100.0, 220.0, 200.0, 15.0, 5.0)
    las = tmp_path / "scan.las"
    las.write_bytes(bytes(head[:227]))
    data = read_las(las)
    assert data["points"] == 123456 and data["version"] == "1.2" and data["extent_m"] == [10.0, 20.0, 10.0]
    ifc = tmp_path / "house.ifc"
    ifc.write_text("ISO-10303-21;\nHEADER;\nFILE_SCHEMA(('IFC4'));\nENDSEC;\nDATA;\n"
                   "#1=IFCPROJECT('0a',$,'Casa Rossi',$,$,$,$,$,$);\n"
                   "#2=IFCBUILDINGSTOREY('0b',$,'Piano terra',$,$,$,$,$,.ELEMENT.,0.);\n"
                   "#3=IFCBUILDINGSTOREY('0c',$,'Primo piano',$,$,$,$,$,.ELEMENT.,3.2);\n"
                   "#4=IFCWALL('0d',$,'Muro, esterno',$,$,$,$,$,$);\n#5=IFCWALL('0e',$,'M2',$,$,$,$,$,$);\n"
                   "#6=IFCSPACE('0f',$,'1',$,$,$,$,'Soggiorno',.ELEMENT.,$,$);\nENDSEC;\nEND-ISO-10303-21;\n")
    summary = ifc_summary(ifc, use_ifcopenshell=False)
    assert summary["schema"] == "IFC4" and summary["project"] == "Casa Rossi"
    assert summary["building_elements"]["IFCWALL"] == 2
    assert summary["storeys"] == [{"name": "Piano terra", "elevation": 0.0}, {"name": "Primo piano", "elevation": 3.2}]
    assert summary["spaces"][0]["long_name"] == "Soggiorno"
    csv_file = tmp_path / "prezzario.csv"
    csv_file.write_text("Prezzario 2026\nCodice;Descrizione;U.M.;Prezzo\nE.01.010;Scavo a sezione obbligata;m3;"
                        "12,50\nE.02.020;Muratura in blocchi;m2;1.045,30\n", encoding="utf-8")
    found = read_price_list(csv_file, "muratura")
    assert found["rows"] == 2 and found["matches"] == [{"code": "E.02.020", "description": "Muratura in blocchi",
                                                        "unit": "m2", "price": 1045.3}]
    import openpyxl

    book = openpyxl.Workbook()
    book.active.append(["Codice", "Descrizione", "UM", "Prezzo"])
    book.active.append(["A.1", "Intonaco civile", "m2", 21.4])
    xlsx = tmp_path / "prezzi.xlsx"
    book.save(xlsx)
    assert read_price_list(xlsx)["matches"][0]["price"] == 21.4
    with pytest.raises(ArchitectureError):
        read_las(csv_file)
