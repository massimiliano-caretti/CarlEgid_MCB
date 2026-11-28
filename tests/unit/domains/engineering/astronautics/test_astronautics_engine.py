"""
The computations and file formats of the Astronautics agent (engine/domains/engineering/astronautics), checked against published
textbook examples and values computed independently in the test (closed forms, other libraries):

  - orbits: Vallado example 2-5 (elements from a state), Curtis example 5.2 (Lambert), Hohmann LEO -> GEO from the
    closed form, GEO radius, sun-synchronous inclination, repeat ground track, eclipse, coverage geometry, CW
    rendezvous reaching the target, Walker phasing, drag lifetime ordering, J2 rates;
  - interplanetary: planet positions against astropy's built-in ephemeris, Earth -> Mars Hohmann (Curtis example
    8.4: 3.590 km/s from a 300 km parking orbit), the 2026 Mars porkchop optimum, flyby turn angle, Moon transfer;
  - rockets: rocket equation, staging, optimal staging reaching the target Δv, isentropic nozzle (M = 2 at area
    ratio 1.6875 for γ = 1.4), Barrowman nose CP, a C6 model-rocket flight with its half-step check;
  - spacecraft: budgets and margins, Δv budget propellant, link budget free-space loss, solar array, battery,
    thermal balance, CubeSat limits, life support, artificial gravity, re-entry (Allen-Eggers, skip-out);
  - formats: TLE checksums and an exact round trip of the ISS element set, OMM (KVN / JSON), OEM / OPM round trips,
    RASP .eng, OpenRocket .ork and RockSim .rkt (synthetic files), GMAT scripts, Capella XML, SysML v2, CZML / KML;
  - units: bare numbers read in km / degrees and said so, wrong units refused.
"""

from __future__ import annotations

import io
import json
import math
import zipfile

import numpy as np
import pytest

ISS_TLE = """ISS (ZARYA)
1 25544U 98067A   08264.51782528 -.00002182  00000-0 -11606-4 0  2927
2 25544  51.6416 247.4627 0006703 130.5360 325.0288 15.72125391563537
"""
MU = 398600.4418e9
RE = 6378.137e3
C6_ENG = """; Estes C6 (sample thrust curve)
C6 18 70 0-3-5-7 0.0108 0.0231 Estes
0.031 0.946
0.092 4.826
0.139 9.936
0.192 14.090
0.209 11.446
0.231 7.381
0.248 6.151
0.292 5.489
0.370 4.921
0.475 4.448
0.671 4.258
0.702 4.542
0.723 4.164
0.850 4.448
1.063 4.353
1.211 4.353
1.242 4.069
1.303 1.325
1.468 0.000
;
"""


# --------------------------------------------------------------------------- #
# Orbits
# --------------------------------------------------------------------------- #

def test_elements_from_state_vallado_example_2_5():
    from engine.domains.engineering.astronautics.orbits import elements_from_state

    data = elements_from_state(r=[6524.834, 6862.875, 6448.296], v=[4.901327, 5.533756, -1.976341])
    assert data["a_km"] == pytest.approx(36127.343, abs=0.5)
    assert data["e"] == pytest.approx(0.832853, abs=1e-5)
    assert data["i_deg"] == pytest.approx(87.870, abs=0.01)
    assert data["raan_deg"] == pytest.approx(227.89, abs=0.02)
    assert data["argp_deg"] == pytest.approx(53.38, abs=0.02)
    assert data["nu_deg"] == pytest.approx(92.335, abs=0.01)
    assert data["check"]["agrees"] and data["warnings"]           # periapsis below the surface (textbook case)


def test_lambert_curtis_example_5_2_and_propagation_check():
    from engine.domains.engineering.astronautics.orbits import lambert

    data = lambert(r1=[5000, 10000, 2100], r2=[-14600, 2500, 7000], tof="3600 s")
    assert data["v1_km_s"] == pytest.approx([-5.9925, 1.9254, 3.2456], abs=1e-3)
    assert data["v2_km_s"] == pytest.approx([-3.3125, -4.1966, -0.38529], abs=1e-3)
    assert data["check"]["agrees"] and data["check"]["miss_distance_m"] < 1.0


def test_hohmann_leo_to_geo_matches_the_closed_form():
    from engine.domains.engineering.astronautics.orbits import hohmann, synchronous

    r1, r2 = RE + 300e3, RE + 35786e3
    v1, v2 = math.sqrt(MU / r1), math.sqrt(MU / r2)
    expected = v1 * (math.sqrt(2 * r2 / (r1 + r2)) - 1) + v2 * (1 - math.sqrt(2 * r1 / (r1 + r2)))
    data = hohmann(altitude_1=300, altitude_2="35786 km")
    assert data["dv_total_km_s"] == pytest.approx(expected / 1e3, rel=1e-9)
    assert data["dv_total_km_s"] == pytest.approx(3.893, abs=0.002)
    assert data["transfer_time_h"] == pytest.approx(5.275, abs=0.01)
    geo = synchronous("earth")
    assert geo["radius_km"] == pytest.approx(42164.2, abs=0.5) and geo["check"]["agrees"]


def test_sun_synchronous_repeat_track_j2_and_molniya():
    from engine.domains.engineering.astronautics.orbits import j2, molniya, repeat_ground_track, sun_synchronous

    sso = sun_synchronous(altitude=700)
    assert sso["inclination_deg"] == pytest.approx(98.19, abs=0.02) and sso["check"]["agrees"]
    repeat = repeat_ground_track(15, 1, sun_synchronous=True)
    assert 540 < repeat["altitude_km"] < 580 and repeat["check"]["agrees"]
    critical = j2(altitude=500, inclination="63.4349 deg", e=0.7)
    assert abs(critical["argp_drift_deg_day"]) < 1e-4
    iss = j2(altitude=400, inclination=51.6)
    assert iss["raan_drift_deg_day"] == pytest.approx(-5.0, abs=0.1)
    m = molniya(perigee_altitude=500)
    assert m["period_min"] == pytest.approx(718.03, abs=0.05) and m["inclination_deg"] == 63.4349


def test_eclipse_coverage_and_walker_geometry():
    from engine.domains.engineering.astronautics.orbits import coverage, eclipse, walker

    ecl = eclipse(altitude=400)
    r = RE + 400e3
    beta_star = math.degrees(math.asin(RE / r))
    assert ecl["beta_no_eclipse_deg"] == pytest.approx(beta_star)
    assert ecl["max_eclipse_min"] == pytest.approx(36.1, abs=0.2)
    assert eclipse(altitude=400, beta=75)["eclipse_fraction"] == 0.0
    cov = coverage(altitude=700, min_elevation=10)
    rho = math.asin(RE / (RE + 700e3))
    eta = math.asin(math.cos(math.radians(10)) * math.sin(rho))
    assert cov["earth_central_angle_deg"] == pytest.approx(90 - 10 - math.degrees(eta))
    assert cov["check"]["agrees"]
    gps = walker(24, 6, 1, 55, 20180)
    assert gps["satellites_per_plane"] == 4 and gps["inter_plane_phase_deg"] == 15
    assert {s["raan_deg"] for s in gps["satellites"]} == {0, 60, 120, 180, 240, 300}
    with pytest.raises(Exception):
        walker(25, 6, 1, 55, 20180)


def test_cw_rendezvous_reaches_the_target_and_phasing():
    from engine.domains.engineering.astronautics.orbits import cw_rendezvous, phasing

    data = cw_rendezvous(target_altitude=400, position=[0, -1000, 0], time="1800 s")
    assert data["check"]["agrees"] and data["dv_total_m_s"] > 0
    assert data["free_drift_position_after_m"] == pytest.approx([0, -1000, 0])   # at rest along-track: stays
    ph = phasing(altitude=400, phase_angle=30, revolutions=3)
    assert ph["phasing_period_min"] < 92.6 and ph["dv_total_km_s"] > 0


def test_decay_and_station_keeping_order_of_magnitude():
    from engine.domains.engineering.astronautics.orbits import decay, station_keeping

    low = decay(altitude=300, mass=4, area="0.03 m2")
    high = decay(altitude=450, mass=4, area="0.03 m2")
    assert low["reenters"] and high["reenters"] and low["lifetime_days"] < high["lifetime_days"]
    assert "ORDER-OF-MAGNITUDE" in low["method"]
    iss = decay(altitude=400, mass="420 t", area="1500 m2")
    assert 0.3 < iss["lifetime_years"] < 5
    far = decay(altitude=900, mass=100, area=1, max_years=50)
    assert not far["reenters"] and "still above" in far["note"]
    sk = station_keeping(altitude=400, mass="420 t", area="1500 m2", isp="300 s")
    assert sk["dv_per_year_m_s"] > 0 and sk["propellant_kg"] > 0


def test_propagation_and_ground_track():
    from engine.domains.engineering.astronautics.orbits import ground_track, propagate

    p = propagate(altitude=400, i=51.6, duration="5560 s", step="60 s", j2=False)
    radii = [np.linalg.norm(r) for r, _v in p["_states"]]
    assert max(radii) - min(radii) < 1e-3 and radii[0] == pytest.approx(RE + 400e3)     # circular stays circular
    k = 90                                                                  # 5400 s = 0.9723 of the period
    angle = math.degrees(math.acos(np.dot(p["_states"][0][0], p["_states"][k][0]) / radii[0] ** 2))
    assert angle == pytest.approx(360 - 360 * 5400 / (p["period_min"] * 60), abs=1e-6)
    gt = ground_track(tle=ISS_TLE, duration="5400 s", step="60 s")
    assert gt["max_latitude_deg"] == pytest.approx(51.6, abs=0.5)
    assert gt["westward_shift_per_orbit_deg"] == pytest.approx(22.9, abs=0.3)
    assert "SGP4" in gt["method"]


# --------------------------------------------------------------------------- #
# Interplanetary
# --------------------------------------------------------------------------- #

def test_planet_positions_agree_with_astropy():
    from engine.domains.engineering.astronautics.interplanetary import planet_position

    for planet in ("mars", "venus", "jupiter", "earth"):
        data = planet_position(planet, "2026-10-10")
        assert data["check"]["agrees"] and data["check"]["angle_difference_deg"] < 0.1, planet


def test_earth_mars_hohmann_curtis_example_8_4_and_window():
    from engine.domains.engineering.astronautics.interplanetary import transfer

    data = transfer("earth", "mars", parking_altitude=300, capture_altitude=300, date="2026-06-01")
    assert data["dv_departure_from_parking_km_s"] == pytest.approx(3.59, abs=0.01)
    assert data["transfer_time_days"] == pytest.approx(259, abs=1)
    assert data["synodic_period_days"] == pytest.approx(780, abs=1)
    assert data["next_window"]["launch_date"].startswith("2026-1")


def test_porkchop_2026_mars_window_minimum():
    from engine.domains.engineering.astronautics.interplanetary import porkchop

    data = porkchop("earth", "mars", "2026-09-01", "2027-01-15", "150 d", "350 d", steps=30)
    best = data["min_c3"]
    assert 7 < best["c3_km2_s2"] < 12
    assert best["departure_date"][:7] in ("2026-10", "2026-11", "2026-12")
    assert data["_c3"].shape == (30, 30)


def test_flyby_soi_escape_and_moon_transfer():
    from engine.domains.engineering.astronautics.interplanetary import escape, flyby, moon_transfer, sphere_of_influence

    fb = flyby("jupiter", 6, 200000)
    mu, rp, vinf = 1.26686531900e17, 71492e3 + 200000e3, 6000.0
    assert fb["turn_angle_deg"] == pytest.approx(math.degrees(2 * math.asin(1 / (1 + rp * vinf ** 2 / mu))))
    assert sphere_of_influence("earth")["soi_km"] == pytest.approx(924_600, rel=0.01)
    esc = escape(altitude=300, c3=0)
    assert esc["dv_km_s"] == pytest.approx(esc["v_escape_km_s"] - esc["v_circular_km_s"])
    moon = moon_transfer()
    assert 3.0 < moon["tli_dv_km_s"] < 3.2 and 4.5 < moon["flight_time_days"] < 5.5


# --------------------------------------------------------------------------- #
# Rockets
# --------------------------------------------------------------------------- #

def test_rocket_equation_and_staging():
    from engine.domains.engineering.astronautics.rockets import optimal_staging, rocket_equation, staging

    data = rocket_equation(isp=300, m0="100 t", mf="25 t")
    assert data["dv_km_s"] == pytest.approx(300 * 9.80665 * math.log(4) / 1e3)
    back = rocket_equation(dv="4 km/s", isp=300, mf=1000)
    assert back["m0_kg"] == pytest.approx(1000 * math.exp(4000 / (300 * 9.80665)))
    stack = staging([{"propellant_mass": "395 t", "dry_mass": "25.6 t", "isp": 311, "thrust": "7607 kN"},
                     {"propellant_mass": "92.67 t", "dry_mass": "3.9 t", "isp": 348, "thrust": "981 kN"}],
                    payload="15 t")
    assert stack["stages"][0]["thrust_to_weight_ignition"] == pytest.approx(7607e3 / (532170 * 9.80665))
    assert stack["dv_total_km_s"] == pytest.approx(sum(s["dv_km_s"] for s in stack["stages"]))
    weak = staging([{"propellant_mass": 100, "dry_mass": 10, "isp": 250, "thrust": 1000}])
    assert any("does not lift off" in w for w in weak["warnings"])
    best = optimal_staging("9.3 km/s", [300, 350], [0.08, 0.1], payload="5 t")
    assert best["check"]["agrees"] and 0 < best["payload_fraction"] < 0.1


def test_nozzle_isentropic_table_and_separation_warning():
    from engine.domains.engineering.astronautics.rockets import nozzle

    data = nozzle(chamber_pressure="7 MPa", chamber_temperature="3000 K", gamma=1.4, molar_mass=29,
                  area_ratio=1.6875)
    assert data["exit_mach"] == pytest.approx(2.0, abs=1e-3)
    assert data["exit_pressure_kPa"] == pytest.approx(7000 / 7.824, rel=1e-3)       # p0/p at M = 2: 7.824
    assert data["check"]["status"] == "unverified"
    over = nozzle(chamber_pressure="1 MPa", chamber_temperature="3000 K", gamma=1.2, molar_mass=22,
                  area_ratio=40, ambient_pressure="101325 Pa")
    assert over["warnings"] and "separation" in over["warnings"][0]


def test_barrowman_and_model_rocket_flight():
    from engine.domains.engineering.astronautics.formats import parse_eng
    from engine.domains.engineering.astronautics.rockets import barrowman, model_rocket_flight, motor_class

    nose = barrowman(diameter=25, nose_length=100, nose_shape="ogive")
    assert nose["cp_from_nose_mm"] == pytest.approx(46.6)
    stable = barrowman(diameter=25, nose_length=70, fin_root_chord=60, fin_tip_chord=30, fin_semi_span=45,
                       fin_sweep=30, fin_count=3, fin_position=380, cg=330)
    assert 1 <= stable["stability_margin_calibers"] <= 3 and "warnings" not in stable
    unstable = barrowman(diameter=25, nose_length=70, fin_root_chord=60, fin_tip_chord=30, fin_semi_span=45,
                         fin_sweep=30, fin_count=3, fin_position=380, cg=400)
    assert "UNSTABLE" in unstable["warnings"][0]
    motor = parse_eng(C6_ENG)[0]
    points = [[0.0, 0.0]] + motor["points"]
    impulse = sum((b[0] - a[0]) * (a[1] + b[1]) / 2 for a, b in zip(points, points[1:]))
    assert motor["total_impulse_Ns"] == pytest.approx(impulse) and motor["class"] == "C" == motor_class(impulse)
    flight = model_rocket_flight(mass="60 g", diameter=25, eng=C6_ENG, parachute_diameter=300)
    assert flight["check"]["agrees"] and 100 < flight["apogee_m"] < 300
    assert flight["best_ejection_delay_s"] > 3 and "ENAC" in flight["safety"]
    assert motor_class(2.5) == "A" and motor_class(5) == "B" and motor_class(640) == "I" and motor_class(641) == "J"


# --------------------------------------------------------------------------- #
# Spacecraft design
# --------------------------------------------------------------------------- #

def test_budget_margins_and_limit():
    from engine.domains.engineering.astronautics.spacecraft import budget, delta_v_budget

    data = budget([{"name": "OBC", "value": "0.1 kg", "maturity": "off_the_shelf", "subsystem": "OBDH"},
                   {"name": "Camera", "value": "1.2 kg", "maturity": "new", "subsystem": "payload"},
                   {"name": "Wheel", "value": "0.2 kg", "quantity": 3, "maturity": "15 %", "subsystem": "ADCS"}],
                  limit="2 kg")
    with_margin = 0.1 * 1.05 + 1.2 * 1.2 + 0.6 * 1.15
    assert data["total_with_maturity_margins"] == pytest.approx(with_margin)
    assert data["total_with_system_margin"] == pytest.approx(with_margin * 1.2)
    assert data["check"]["agrees"] and "EXCEEDS" in data["warnings"][0]
    dv = delta_v_budget([{"name": "raise", "dv": 50}, {"name": "deorbit", "dv": 120}], dry_mass="150 kg", isp=220)
    assert dv["check"]["agrees"]
    assert dv["propellant_kg"] == pytest.approx(150 * (math.exp(170 * 1.05 * 1.05 / (220 * 9.80665)) - 1))


def test_link_power_thermal_and_adcs():
    from engine.domains.engineering.astronautics.spacecraft import adcs, battery, link_budget, solar_array, thermal_balance

    link = link_budget(frequency="2.2 GHz", data_rate="1 Mbps", tx_power="2 W", distance="2000 km", tx_gain_dbi=3,
                       rx_gain_dbi=35, system_noise_temperature="300 K")
    assert link["free_space_loss_dB"] == pytest.approx(92.45 + 20 * math.log10(2.2) + 20 * math.log10(2000),
                                                       abs=0.01)
    assert link["check"]["agrees"] and link["margin_dB"] > 3
    weak = link_budget(frequency="8 GHz", data_rate="100 Mbps", tx_power="1 W", distance="40000 km")
    assert weak["warnings"]
    array = solar_array(daylight_load="60 W", eclipse_load="40 W", daylight_min=60, eclipse_min=35)
    expected = (40 * 35 / 0.65 + 60 * 60 / 0.85) / 60
    assert array["array_power_required_W"] == pytest.approx(expected) and array["check"]["agrees"]
    cells = battery(eclipse_load="40 W", eclipse_min=35, depth_of_discharge=0.25)
    assert cells["capacity_Wh"] == pytest.approx(40 * 35 / 60 / (0.25 * 0.9))
    thermal = thermal_balance(area="1 m2", absorptivity=0.5, emissivity=0.5, sun_area="0.25 m2")
    expected_t = (1361 * 0.25 / 5.670374419e-8) ** 0.25
    assert thermal["hot_case_K"] == pytest.approx(expected_t) and thermal["check"]["agrees"]
    att = adcs(altitude=500, inertia=[10, 12, 8], slew_angle=30, slew_time="60 s")
    assert att["worst_disturbance_Nm"] == max(att["torques_Nm"].values()) and att["slew_torque_Nm"] > 0


def test_cubesat_life_support_gravity_and_reentry():
    from engine.domains.engineering.astronautics.spacecraft import artificial_gravity, cubesat, life_support, reentry

    assert cubesat("3U", mass="4.5 kg")["fits"] and not cubesat("1U", mass=2.5)["fits"]
    assert "deployer" in cubesat("6U")["note"]
    ls = life_support(crew=4, days=100)
    assert ls["oxygen_kg"] == pytest.approx(0.82 * 400) and ls["water_to_supply_kg"] == pytest.approx(2.9 * 400)
    closed = life_support(crew=4, days=100, water_recovery=0.9, oxygen_from_water=True)
    assert closed["total_resupply_kg"] < ls["total_resupply_kg"] and closed["oxygen_to_supply_kg"] == 0
    spin = artificial_gravity(g_level=1, rpm=2)
    assert spin["radius_m"] == pytest.approx(9.80665 / (2 * 2 * math.pi / 60) ** 2)
    assert artificial_gravity(g_level=1, radius="20 m")["warnings"]
    steep = reentry(entry_speed="7 km/s", entry_angle=45, ballistic_coefficient=400)
    assert steep["check"]["agrees"]
    assert steep["peak_deceleration_g"] == pytest.approx(steep["allen_eggers_peak_g"], rel=0.2)
    skip = reentry(entry_speed="11 km/s", entry_angle=2, ballistic_coefficient=400)
    assert "SKIPS OUT" in skip["warnings"][0]


# --------------------------------------------------------------------------- #
# File formats
# --------------------------------------------------------------------------- #

def test_tle_checksums_and_exact_round_trip():
    from engine.domains.engineering.astronautics.formats import FormatError, format_tle, parse_tle

    sat = parse_tle(ISS_TLE)[0]
    assert sat["checksums_ok"] and sat["norad"] == 25544 and sat["name"] == "ISS (ZARYA)"
    assert sat["epoch"].startswith("2008-09-20T12:25:40") and sat["bstar"] == pytest.approx(-1.1606e-5)
    text = format_tle("ISS (ZARYA)", 25544, sat["epoch"], 51.6416, 247.4627, 0.0006703, 130.5360, 325.0288,
                      15.72125391, bstar=-1.1606e-5, mean_motion_dot=-0.00002182, international_designator="98067A",
                      revolution=56353, element_set=292)
    assert text.splitlines()[1:] == ISS_TLE.splitlines()[1:]
    broken = ISS_TLE.replace("2927", "2928")
    assert not parse_tle(broken)[0]["checksums_ok"]
    with pytest.raises(FormatError):
        parse_tle("nothing here")


def test_omm_kvn_and_json():
    from engine.domains.engineering.astronautics.formats import parse_omm

    kvn = ("CCSDS_OMM_VERS = 2.0\nOBJECT_NAME = ISS (ZARYA)\nNORAD_CAT_ID = 25544\nEPOCH = 2024-01-01T00:00:00.000\n"
           "MEAN_MOTION = 15.5\nECCENTRICITY = .0005\nINCLINATION = 51.64\nRA_OF_ASC_NODE = 10\n"
           "ARG_OF_PERICENTER = 20\nMEAN_ANOMALY = 30\n")
    sat = parse_omm(kvn)[0]
    assert sat["norad"] == 25544 and sat["i_deg"] == 51.64 and sat["period_min"] == pytest.approx(1440 / 15.5)
    js = json.dumps([{"OBJECT_NAME": "X", "NORAD_CAT_ID": 1, "EPOCH": "2024-01-01T00:00:00", "MEAN_MOTION": 14.0,
                      "ECCENTRICITY": 0.001, "INCLINATION": 98, "RA_OF_ASC_NODE": 0, "ARG_OF_PERICENTER": 0,
                      "MEAN_ANOMALY": 0}])
    assert parse_omm(js)[0]["mean_motion_rev_day"] == 14.0


def test_oem_opm_round_trips():
    from engine.domains.engineering.astronautics.formats import parse_oem, parse_opm, write_oem, write_opm

    states = [{"time": "2026-01-01T00:00:00Z", "r_km": [7000.0, 0.0, 0.0], "v_km_s": [0.0, 7.5, 1.0]},
              {"time": "2026-01-01T00:01:00Z", "r_km": [6990.0, 450.0, 60.0], "v_km_s": [-0.5, 7.48, 1.0]}]
    data = parse_oem(write_oem(states, "SAT", "2026-001A"))
    assert data["states"] == 2 and data["segments"][0]["meta"]["OBJECT_NAME"] == "SAT"
    assert data["segments"][0]["states"][1]["r_km"] == [6990.0, 450.0, 60.0]
    opm = parse_opm(write_opm("2026-01-01T00:00:00Z", [7000, 0, 0], [0, 7.5, 1], mass_kg=120))
    assert opm["r_km"] == [7000.0, 0.0, 0.0] and opm["v_km_s"] == [0.0, 7.5, 1.0] and opm["mass_kg"] == 120


def test_eng_round_trip_and_rocket_files(tmp_path):
    from engine.domains.engineering.astronautics.formats import FormatError, parse_eng, read_any, write_eng

    text = write_eng("Z10", 29, 100, "6", 0.02, 0.05, "Test", [[0.1, 20], [0.5, 15], [1.0, 0]])
    motor = parse_eng(text)[0]
    assert motor["designation"] == "Z10" and motor["burn_time_s"] == 1.0
    with pytest.raises(FormatError):
        write_eng("Z", 29, 100, "6", 0.02, 0.05, "T", [[0.1, 20]])
    ork_xml = ("<?xml version='1.0'?><openrocket version='1.9'><rocket><name>Test</name><subcomponents><stage>"
               "<subcomponents><nosecone><name>Nose</name><length>0.1</length></nosecone><bodytube><name>Body"
               "</name><length>0.4</length><subcomponents><trapezoidfinset><name>Fins</name><fincount>3"
               "</fincount><rootchord>0.06</rootchord></trapezoidfinset><innertube><motormount><motor>"
               "<designation>C6</designation><manufacturer>Estes</manufacturer><delay>5</delay></motor>"
               "</motormount></innertube></subcomponents></bodytube></subcomponents></stage></subcomponents>"
               "</rocket><simulations><simulation><name>Sim 1</name><flightdata maxaltitude='190.5' "
               "maxvelocity='60.1'/></simulation></simulations></openrocket>")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("rocket.ork", ork_xml)
    ork = tmp_path / "test.ork"
    ork.write_bytes(buffer.getvalue())
    data = read_any(ork)
    assert data["format"] == "OpenRocket .ork" and data["outer_length_m"] == pytest.approx(0.5)
    assert data["motors"][0]["designation"] == "C6" and data["simulations"][0]["maxaltitude"] == 190.5
    rkt = tmp_path / "test.rkt"
    rkt.write_text("<RockSimDocument><DesignInformation><RocketDesign><Name>R</Name><NoseCone><Name>N</Name>"
                   "<Len>100</Len></NoseCone></RocketDesign></DesignInformation></RockSimDocument>")
    assert {"type": "NoseCone", "name": "N", "Len": 100.0} in read_any(rkt)["components"]


def test_gmat_capella_sysml_czml(tmp_path):
    from engine.domains.engineering.astronautics.formats import (czml_track, gmat_script, read_any, summarise_gmat, sysml_requirements,
                                             track_geodata)

    script = gmat_script(name="Demo Sat", epoch="2026-01-01T00:00:00Z", a_km=7000, duration_days=2)
    summary = summarise_gmat(script)
    assert summary["objects"]["Spacecraft"] == ["DemoSat"] and "01 Jan 2026 00:00:00.000" in script
    assert any(c.startswith("Propagate Prop(DemoSat)") for c in summary["mission_sequence"])
    capella = tmp_path / "model.capella"
    capella.write_text('<?xml version="1.0"?><capellamodeller:Project xmlns:capellamodeller="http://x" '
                       'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" name="P"><ownedModelRoots '
                       'xsi:type="la:LogicalComponent" name="Power subsystem"/><ownedModelRoots '
                       'xsi:type="la:LogicalComponent" name="ADCS"/></capellamodeller:Project>')
    model = read_any(capella)
    assert model["element_types"]["LogicalComponent"] == 2 and "ADCS" in model["named_elements"]["LogicalComponent"]
    text = sysml_requirements([{"id": "MIS-001", "name": "mass limit", "text": "Wet mass shall not exceed 6 kg.",
                                "verification": "test"}])
    assert "requirement <'MIS-001'> massLimit" in text and "doc /* Wet mass shall not exceed 6 kg. */" in text
    sysml = tmp_path / "req.sysml"
    sysml.write_text(text)
    assert read_any(sysml)["elements"]["requirement"] == ["massLimit"]
    points = [{"t_s": 0, "lat_deg": 0, "lon_deg": 170, "altitude_km": 400},
              {"t_s": 60, "lat_deg": 3, "lon_deg": 175, "altitude_km": 400},
              {"t_s": 120, "lat_deg": 6, "lon_deg": -179, "altitude_km": 400},
              {"t_s": 180, "lat_deg": 9, "lon_deg": -174, "altitude_km": 400}]
    doc = json.loads(czml_track(points, "Sat", "2026-01-01T00:00:00Z"))
    assert doc[1]["position"]["cartographicDegrees"][:4] == [0, 170, 0, 400000]
    assert len(track_geodata(points).tracks[0].segments) == 2               # split at the antimeridian


def test_units_bare_numbers_and_refusals():
    from engine.domains.engineering.astronautics.orbits import orbit
    from engine.domains.engineering.mechanics import units

    with units.recording() as inputs:
        data = orbit(altitude=400)
    assert data["perigee_altitude_km"] == pytest.approx(400)
    assert any("bare number: km assumed" in entry for entry in inputs)
    assert orbit(altitude="400000 m")["perigee_altitude_km"] == pytest.approx(400)
    with pytest.raises(units.UnitError):
        orbit(altitude="400 kg")
