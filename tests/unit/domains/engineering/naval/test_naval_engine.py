"""
The computations of the Naval Architecture agent (engine/domains/engineering/naval), each against a value known independently:

  - hydrostatics of a box barge and of the Wigley hull in closed form, a catamaran by the parallel-axis theorem,
    trim equilibrium (LCB under LCG, trim by the stern when the weight moves aft);
  - GZ of a box against the wall-sided formula, the initial-slope check, IMO criteria passing and failing;
    lost-buoyancy damage of a box in closed form; free-surface moment of a rectangular tank;
  - Holtrop & Mennen 1982 against the worked example of the paper; ITTC-57; Savitsky equilibrium; Froude scaling;
  - Roark plate and stiffener formulas, the rule of mixtures and classical laminate theory (isotropic and cross-ply);
  - wave spectrum moment, anchor catenary, ITC 1969 tonnage, sailing ratios and polygon centroids;
  - plate development of a cone (an exactly developable surface) and a twisted panel (not developable), nesting
    without overlaps; offsets CSV round trip; sea trial runs from a synthetic NMEA log.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from engine.domains.engineering.naval import NavalError
from engine.domains.engineering.naval import develop, hull as hulls, hydrostatics as hs, practice, resistance, sailing, stability, structure
from engine.domains.engineering.naval import trials


def _box(**extra):
    return hulls.build({"type": "box", "length": "20 m", "beam": "6 m", "depth": "3 m", "waterlines": 61, **extra})


# --------------------------------------------------------------------------- #
# Hydrostatics
# --------------------------------------------------------------------------- #

def test_box_hydrostatics_exact():
    data = hs.hydrostatics(_box(), 1.5)
    exact = hs.check_box(20, 6, 1.5)
    for key in ("volume_m3", "KB_m", "BMt_m", "BMl_m", "displacement_t"):
        assert data[key] == pytest.approx(exact[key], rel=1e-9), key
    assert data["waterplane_area_m2"] == pytest.approx(120)
    assert data["wetted_surface_m2"] == pytest.approx(20 * (6 + 2 * 1.5))
    assert data["Cb"] == pytest.approx(1.0) and data["TPC_t_per_cm"] == pytest.approx(1.23)


def test_wigley_hull_matches_closed_form():
    hull = hulls.build({"type": "wigley", "length": 100, "beam": 10, "draft": 6.25, "depth": 10, "stations": 41,
                        "waterlines": 81})
    data = hs.hydrostatics(hull, 6.25)
    exact = hs.check_wigley(100, 10, 6.25)
    for key in ("volume_m3", "KB_m", "BMt_m", "waterplane_area_m2"):
        assert data[key] == pytest.approx(exact[key], rel=2e-3), key
    assert data["Cb"] == pytest.approx(4 / 9, rel=2e-3) and data["Cwp"] == pytest.approx(2 / 3, rel=1e-3)
    assert data["LCB_m"] == pytest.approx(50) and data["Lwl_m"] == pytest.approx(100)


def test_catamaran_parallel_axis():
    single = hs.hydrostatics(hulls.build({"type": "box", "length": 10, "beam": 1, "depth": 1}), 0.5)
    cat = hs.hydrostatics(hulls.build({"type": "box", "length": 10, "beam": 1, "depth": 1, "demihulls": 2,
                                       "spacing": "4 m"}), 0.5)
    assert cat["volume_m3"] == pytest.approx(2 * single["volume_m3"])
    inertia = 2 * (10 * 1 ** 3 / 12 + 10 * 1 * 2 ** 2)
    assert cat["BMt_m"] == pytest.approx(inertia / cat["volume_m3"])
    assert cat["overall_beam_m"] == pytest.approx(5)
    with pytest.raises(NavalError):
        hulls.build({"type": "box", "length": 10, "beam": 1, "depth": 1, "demihulls": 3, "spacing": 4})


def test_equilibrium_trim_by_the_stern():
    hull = hulls.build({"type": "wigley", "length": 60, "beam": 6, "draft": 3, "depth": 6})
    volume = hs.hydrostatics(hull, 3)["volume_m3"]
    level = hs.equilibrium(hull, volume * 1025, 30.0)
    assert level["trim_m"] == pytest.approx(0, abs=1e-6) and level["draft_mid_m"] == pytest.approx(3, rel=1e-6)
    aft = hs.equilibrium(hull, volume * 1025, 28.5)
    assert aft["trim_m"] > 0 and aft["LCB_m"] == pytest.approx(28.5, abs=1e-3)
    assert aft["volume_m3"] == pytest.approx(volume, rel=1e-6)
    with pytest.raises(NavalError):
        hs.draft_for_volume(hull, 1e6)                          # sinks


def test_bonjean_and_curves():
    box = _box()
    table = hs.bonjean(box, [1.0, 2.0])
    assert table["stations"][0]["areas_m2"] == pytest.approx([6.0, 12.0])
    rows = hs.curves(box, [1.0, 2.0])
    assert rows[1]["displacement_t"] == pytest.approx(2 * rows[0]["displacement_t"])
    assert hs.density("fresh") == 1000 and hs.density("1.02 g/cm3") == pytest.approx(1020)
    with pytest.raises(NavalError):
        hs.density(800)


def test_chine_hull_and_offsets_round_trip():
    hull = hulls.build({"type": "chine", "length": "8 m", "chine_beam": "2.6 m", "depth": "1.4 m"})
    assert hull.y.max() == pytest.approx(1.3) and hull.y[-1].max() == 0         # sharp stem without flare
    again = hulls.read_offsets_csv(hulls.write_offsets_csv(hull))
    assert np.allclose(again.y, hull.y, atol=1e-4) and np.allclose(again.x, hull.x, atol=1e-4)
    long_form = "x,z,y\n0,0,1\n0,1,1\n10,0,1\n10,1,1\n5,0,1\n5,1,1\n"
    box = hulls.read_offsets_csv(long_form)
    assert hs.hydrostatics(box, 0.5)["volume_m3"] == pytest.approx(10)
    semicolon = "z\\x;0;5;10\n0;1000;1000;1000\n1000;1000;1000;1000\n"
    in_mm = hulls.read_offsets_csv(semicolon, unit="mm")
    assert in_mm.length == pytest.approx(0.01) and in_mm.y.max() == pytest.approx(1)
    with pytest.raises(NavalError):
        hulls.build({"type": "submarine"})


# --------------------------------------------------------------------------- #
# Stability
# --------------------------------------------------------------------------- #

def test_box_gz_matches_wall_sided_formula_and_imo():
    mass = 20 * 6 * 1.5 * 1025
    curve = stability.gz_curve(_box(), mass, 10.0, 2.0, angles_deg=list(range(0, 91, 5)))
    for row in curve["curve"]:
        if row["heel_deg"] <= 25:                       # deck edge immerses at atan(1.5 / 3) = 26.6 deg
            assert row["GZ_m"] == pytest.approx(stability.check_wall_sided(0.75, 2.0, row["heel_deg"]), abs=1e-5)
    assert curve["GM0_m"] == pytest.approx(0.75) and curve["check"]["agrees"]
    imo = stability.imo_check(curve)
    assert imo["all_pass"]
    unstable = stability.gz_curve(_box(), mass, 10.0, 2.9, angles_deg=list(range(0, 61, 5)))
    assert unstable["GM0_m"] < 0 and unstable["warnings"]
    assert not stability.imo_check(unstable)["all_pass"]


def test_damage_lost_buoyancy_box():
    mass = 20 * 6 * 1.5 * 1025
    result = stability.damage(_box(), mass, 10.0, 2.0, [{"from": "8 m", "to": "12 m", "permeability": 1.0}])
    damaged = result["damaged"]
    assert damaged["draft_mid_m"] == pytest.approx(1.875, rel=1e-6)
    assert damaged["KB_m"] == pytest.approx(0.9375, rel=1e-6)
    assert damaged["BMt_m"] == pytest.approx(16 * 6 ** 3 / 12 / 180, rel=1e-6)
    assert damaged["trim_m"] == pytest.approx(0, abs=1e-6)
    deep = stability.damage(_box(), 20 * 6 * 2.4 * 1025, 10.0, 2.0, [{"from": 8, "to": 12, "permeability": 0.95}])
    assert any("margin line" in w for w in deep["warnings"])
    sunk = stability.damage(_box(), 20 * 6 * 2.4 * 1025, 10.0, 2.0, [{"from": 2, "to": 12, "permeability": 0.95}])
    assert sunk["damaged"]["survives"] is False and "NOT survive" in sunk["warnings"][0]
    with pytest.raises(NavalError):
        stability.damage(_box(), mass, 10.0, 2.0, [{"from": 8, "to": 30}])


def test_loading_condition_free_surface():
    items = [{"name": "lightship", "mass": "150 t", "lcg": 10, "vcg": 1.8},
             {"name": "fuel", "mass": "34.5 t", "lcg": 10, "vcg": 0.5, "tcg": 0.2,
              "tank": {"length": 5, "breadth": 4, "density": "850 kg/m3"}}]
    result = stability.loading_condition(_box(), items, gz=False)
    fsm = 850 * 5 * 4 ** 3 / 12 / 1000
    assert result["weights"]["FSM_t_m"] == pytest.approx(fsm)
    assert result["KG_fluid_m"] == pytest.approx(result["weights"]["KG_m"] + fsm / 184.5)
    assert result["GM_fluid_m"] == pytest.approx(2.75 - result["KG_fluid_m"], rel=1e-6)
    assert result["heel_from_TCG_deg"] > 0


# --------------------------------------------------------------------------- #
# Resistance and power
# --------------------------------------------------------------------------- #

def test_holtrop_mennen_published_example():
    """Holtrop & Mennen (1982): L 205 m, B 32 m, T 10 m, 37500 m³, 25 kn -> 1+k1 1.156, RF 869.63 kN, RW 557.11
    kN, S 7381.45 m², CA 0.000352, total about 1793 kN."""
    data = resistance.holtrop(205, 32, 10, 37500, "25 kn", lcb=-0.75, cm=0.98, cwp=0.75, abt=20, hb=4,
                              transom_area=16, appendage_area=50, k2=1.5, c_stern=10)
    row = data["speeds"][0]
    assert data["wetted_surface_m2"] == pytest.approx(7381.45, rel=1e-4)
    assert data["one_plus_k1"] == pytest.approx(1.156, abs=1e-3)
    assert data["CA"] == pytest.approx(0.000352, abs=1e-6)
    assert row["RF_kN"] == pytest.approx(869.63, rel=1e-3)
    assert row["Rapp_kN"] == pytest.approx(8.83, rel=5e-3)
    assert row["RW_kN"] == pytest.approx(557.11, rel=5e-3)
    assert row["RT_kN"] == pytest.approx(1793, rel=5e-3)
    assert not data["warnings"]
    with pytest.raises(NavalError):
        resistance.holtrop(205, 32, 10, 37500, "25 kn")         # cwp required


def test_ittc_savitsky_froude_crouch():
    assert resistance.ittc57(1e9) == pytest.approx(0.075 / 49)
    data = resistance.savitsky("10 t", "3 m", "4 m", 15, ["30 kn", "40 kn"])
    for row in data["speeds"]:
        assert 2 < row["trim_deg"] < 15 and row["mean_wetted_length_m"] > 4
        assert row["resistance_to_weight"] < 0.3
    slow = resistance.savitsky("10 t", "3 m", "4 m", 15, ["8 kn"])
    assert slow["warnings"]
    scaled = resistance.froude_scale(25, model_speed="2 m/s", model_length="4 m", model_resistance="30 N",
                                     model_wetted_surface="3 m2")
    assert scaled["ship_speed_m_s"] == pytest.approx(10) and scaled["factors"]["power (same water)"] == 25 ** 3.5
    assert scaled["CTs"] < scaled["CTm"]
    quick = resistance.crouch("2 t", power="150 kW")
    back = resistance.crouch("2 t", speed=f"{quick['speed_kn']} kn")
    assert back["shaft_power_kW"] == pytest.approx(150, rel=1e-9)
    speed = resistance.hull_speed("30 ft")
    assert speed["hull_speed_kn"] == pytest.approx(1.34 * math.sqrt(30))
    chain = resistance.power_chain(effective_power="100 kW", eta_hull=1.0, eta_open_water=0.6)
    assert chain["PB_kW"] == pytest.approx(100 / 0.6 / 0.97)
    assert "missing" in resistance.power_chain(effective_power="100 kW")


def test_electric_boat():
    data = resistance.electric("4 kW", speed="5 kn", battery_capacity="20 kWh", depth_of_discharge=0.8,
                               efficiency=0.9, solar_area="2 m2", sun_hours=5)
    assert data["endurance_h"] == pytest.approx(20 * 0.8 * 0.9 / 4)
    assert data["range_nm"] == pytest.approx(5 * data["endurance_h"])
    assert data["solar_kWh_per_day"] == pytest.approx(2 * 0.2 * 5 * 0.85)


# --------------------------------------------------------------------------- #
# Structures
# --------------------------------------------------------------------------- #

def test_plate_and_stiffener():
    data = structure.plate("20 kPa", "500 mm", "500 mm", "100 MPa")
    assert data["beta_roark"] == pytest.approx(0.3078)
    assert data["required_thickness_mm"] == pytest.approx(500 * math.sqrt(0.3078 * 20e3 / 100e6))
    assert data["check"]["agrees"]
    thin = structure.plate("20 kPa", "500 mm", "1500 mm", "100 MPa", thickness="3 mm")
    assert thin["warnings"] and thin["utilisation"] > 1
    assert structure.roark_beta(10, "clamped") < 0.5 and structure.roark_beta(1.5, "simple") > 0.45
    stiff = structure.stiffener("20 kPa", "0.5 m", "2 m", "100 MPa", design_shear="60 MPa")
    assert stiff["max_moment_kNm"] == pytest.approx(20 * 0.5 * 4 / 12)
    assert stiff["required_section_modulus_cm3"] == pytest.approx(20e3 * 0.5 * 4 / 12 / 100e6 * 1e6)


def test_rule_of_mixtures_and_laminate_theory():
    ply = structure.ply("e-glass", "polyester", fibre_volume=0.3, fibre_weight="600 g/m2", layers=4)
    assert ply["E1_GPa"] == pytest.approx(72 * 0.3 + 3.2 * 0.7)
    assert ply["ply_thickness_mm"] == pytest.approx(0.6 / (2560 * 0.3) * 1e3)
    assert ply["laminate_mass_kg_m2"] == pytest.approx(2.4 / ply["fibre_mass_fraction"])
    iso = structure.laminate([{"angle": 0, "thickness": "2 mm", "E1": 70, "E2": 70, "G12": 70 / 2.6,
                               "nu12": 0.3}])
    assert iso["A_N_per_m"][0][0] == pytest.approx(70e9 * 0.002 / (1 - 0.09), rel=1e-9)
    assert iso["Ex_GPa"] == pytest.approx(70, rel=1e-9) and iso["symmetric"]
    ply_props = {"E1": 40, "E2": 10, "G12": 4, "nu12": 0.3, "thickness": "0.5 mm",
                 "strengths": {"Xt": "800 MPa", "Xc": "600 MPa", "Yt": "40 MPa", "Yc": "120 MPa", "S": "60 MPa"}}
    cross = structure.laminate([{**ply_props, "angle": a} for a in (0, 90, 90, 0)], loads={"Nx": "100 kN/m"})
    assert cross["symmetric"] and cross["Ex_GPa"] == pytest.approx(cross["Ey_GPa"], rel=1e-9)
    assert cross["worst_failure_index"] > 0
    unsym = structure.laminate([{**ply_props, "angle": a} for a in (0, 90)])
    assert not unsym["symmetric"] and unsym["warnings"]
    overload = structure.laminate([{**ply_props, "angle": a} for a in (0, 90, 90, 0)], loads={"Ny": "2000 kN/m"})
    assert any("FAILURE" in w for w in overload["warnings"])


# --------------------------------------------------------------------------- #
# Seakeeping, practice, sailing
# --------------------------------------------------------------------------- #

def test_spectrum_encounter_periods_accelerations():
    for kind in ("pm", "jonswap"):
        spectrum = practice.wave_spectrum("2 m", "8 s", kind)
        assert spectrum["check"]["agrees"], kind
    meet = practice.encounter("8 s", "10 kn", 180)
    assert meet["encounter_frequency_rad_s"] > meet["wave_frequency_rad_s"]
    periods = practice.natural_periods("1 m", radius_of_gyration="2 m")
    assert periods["roll_period_s"] == pytest.approx(2 * math.pi * 2 / math.sqrt(9.80665))
    acc = practice.accelerations([0, 2, 0], heave="1 m", heave_period="6 s")
    assert acc["vertical"]["sum_m_s2"] == pytest.approx((2 * math.pi / 6) ** 2)


def test_anchor_tonnage_categories_weights():
    data = practice.anchor("10 m", "7.9 kg/m", horizontal_load="2 kN")
    w = 7.9 * 9.80665 * (1 - 1025 / 7850)
    a = 2000 / w
    assert data["minimum_chain_length_m"] == pytest.approx(math.sqrt(100 + 2 * a * 10))
    assert data["check"]["agrees"]
    held = practice.anchor("10 m", "7.9 kg/m", chain_length=f"{data['minimum_chain_length_m']} m")
    assert held["max_horizontal_load_kN"] == pytest.approx(2.0, rel=1e-9)
    gt = practice.tonnage("10000 m3")
    assert gt["GT"] == 2800
    nt = practice.tonnage("10000 m3", "6000 m3", "10 m", "7.5 m")
    assert nt["NT"] >= 0.3 * 2800
    assert set(practice.rcd_category()["categories"]) == {"A", "B", "C", "D"}
    with pytest.raises(NavalError):
        practice.rcd_category("E")
    table = practice.weights([{"name": "hull", "mass": "1 t", "vcg": 0.5, "group": "structure"},
                              {"name": "engine", "mass": "300 kg", "vcg": 0.3, "group": "machinery"}], margin=0.1)
    assert table["total_kg"] == 1300 and table["with_margin_kg"] == pytest.approx(1430)
    assert table["VCG_m"] == pytest.approx((500 + 90) / 1300)


def test_sailing_ratios_and_balance():
    data = sailing.ratios("5000 kg", "9 m", sail_area="50 m2", loa="10.5 m", beam="3.4 m", ballast="1800 kg")
    assert data["check"]["agrees"] and data["ballast_ratio"] == pytest.approx(0.36)
    assert data["sail_area_displacement_ratio"] == pytest.approx(50 / (5000 / 1025) ** (2 / 3))
    rig = sailing.rig("12 m", "4 m", "11 m", "4 m")
    assert rig["sail_area_100pct_foretriangle_m2"] == pytest.approx(24 + 22)
    area, cx, cz = sailing.polygon_centroid([[0, 0], [3, 0], [0, 6]])
    assert (area, cx, cz) == pytest.approx((9, 1, 2))
    balanced = sailing.balance([{"name": "main", "points": [[4, 1], [8, 1], [4, 12]]}],
                               [{"name": "keel", "points": [[5, 0], [6, 0], [6, -2], [5, -2]]}], "9 m")
    assert balanced["lead_m"] == pytest.approx(5.5 - 16 / 3)


# --------------------------------------------------------------------------- #
# Plates, nesting, sea trials
# --------------------------------------------------------------------------- #

def test_cone_panel_develops_exactly_and_twisted_panel_is_flagged():
    apex_height, r1, r2, h = 2.0, 1.0, 0.5, 1.0
    angles = np.linspace(0, math.pi / 2, 30)
    edge_a = [[r1 * math.cos(t), r1 * math.sin(t), 0.0] for t in angles]
    edge_b = [[r2 * math.cos(t), r2 * math.sin(t), h] for t in angles]
    flat = develop.develop(edge_a, edge_b, points=60)
    assert flat["max_twist_deg"] < 0.01 and flat["check"]["agrees"]
    assert flat["flat_area_m2"] == pytest.approx(flat["surface_area_3d_m2"], rel=1e-9)
    slant = math.hypot(r1, apex_height)
    outline = np.asarray(flat["outline_m"])[:60]
    # edge A lies on a circle of radius = slant distance to the apex: fit the centre and compare
    centre = np.linalg.lstsq(np.column_stack([2 * outline, np.ones(len(outline))]),
                             (outline ** 2).sum(axis=1), rcond=None)[0][:2]
    radii = np.linalg.norm(outline - centre, axis=1)
    assert radii.std() < 1e-3 * slant and radii.mean() == pytest.approx(slant, rel=2e-3)
    twisted = develop.develop([[0, 0, 0], [1, 0, 0]], [[0, 1, 0], [1, 1, 1]], points=10)
    assert twisted["warnings"] and not twisted["check"]["agrees"]


def test_nesting_has_no_overlaps_and_stays_on_the_sheet():
    square = [[0, 0], [0.5, 0], [0.5, 0.5], [0, 0.5]]
    strip = [[0, 0], [1.8, 0], [1.8, 0.3], [0, 0.3]]
    nested = develop.nest([{"name": "sq", "outline": square, "count": 5}, {"name": "strip", "outline": strip}],
                          2.44, 1.22, gap=0.01)
    boxes = []
    for sheet in nested["sheets"]:
        for part in sheet["parts"]:
            points = np.asarray(part["outline_m"])
            assert points.min() >= -1e-9 and points[:, 0].max() <= 2.44 + 1e-9 and points[:, 1].max() <= 1.22
            boxes.append((sheet["index"], points.min(axis=0), points.max(axis=0)))
    for i, (s1, lo1, hi1) in enumerate(boxes):
        for s2, lo2, hi2 in boxes[i + 1:]:
            if s1 == s2:
                assert (hi1 <= lo2 + 1e-9).any() or (hi2 <= lo1 + 1e-9).any()
    assert len(boxes) == 6 and 0 < nested["material_use"] <= 1
    with pytest.raises(NavalError):
        develop.nest([{"name": "big", "outline": [[0, 0], [5, 0], [5, 5], [0, 5]]}], 2.44, 1.22)
    entities = develop.dxf_entities(nested["sheets"][0], nested["sheet_size_m"])
    assert any(e["layer"] == "CUT" and e["closed"] for e in entities if e["type"] == "polyline")
    assert develop.svg(nested["sheets"][0], nested["sheet_size_m"]).startswith("<svg")


def _sentence(body: str) -> str:
    value = 0
    for char in body:
        value ^= ord(char)
    return f"${body}*{value:02X}"


def nmea_log() -> str:
    lines = []
    second = 0
    for course, speed, count in ((90.0, 6.5, 120), (180.0, 6.0, 10), (270.0, 5.5, 120)):
        for _ in range(count):
            hh, mm, ss = 10 + second // 3600, (second // 60) % 60, second % 60
            lines.append(_sentence(f"GPRMC,{hh:02d}{mm:02d}{ss:02d}.00,A,4351.000,N,01018.000,E,{speed:.1f},"
                                   f"{course:.1f},101026,,,A"))
            lines.append(_sentence("IIRPM,E,1,2400.0,,A"))
            second += 1
    lines.append("$GPRMC,103000.00,A,4351.000,N,01018.000,E,9.9,90.0,101026,,,A*00")
    return "\n".join(lines) + "\n"


def test_sea_trial_runs_and_reciprocal_pairs():
    parsed = trials.parse_nmea(nmea_log())
    assert parsed["stats"]["bad_checksum"] == 1 and parsed["start"].startswith("2026-10-10T10:00")
    result = trials.runs(parsed["samples"])
    courses = sorted(round(r["course_deg"]) for r in result["runs"])
    assert courses == [90, 270]
    pair = result["reciprocal_pairs"][0]
    assert pair["speed_through_water_kn"] == pytest.approx(6.0) and pair["current_along_course_kn"] == \
        pytest.approx(0.5)
    assert pair["mean_rpm"] == pytest.approx(2400)
    with pytest.raises(NavalError):
        trials.parse_nmea("hello\n")


def test_wetted_girth_ignores_the_centreline_below_a_rising_keel():
    # station 2 has no hull below z = 1 (keel rising forward): its girth at the 1.5 m waterline is the two
    # slanted sides (0, 1) -> (0.5, 1.5) only, not the empty centreline from the baseline to the keel
    hull = hulls.Hull([0.0, 1.0, 2.0], [0.0, 1.0, 2.0], [[1, 1, 1], [1, 1, 1], [0, 0, 1]])
    parts = hs.sections(hull, 0.0, 1.0, np.full(3, 1.5))
    assert parts["girth"][2] == pytest.approx(2 * math.sqrt(0.5))
    assert parts["girth"][0] == pytest.approx(2 + 2 * 1.5)
    assert parts["area"][2] == pytest.approx(0.25)


def test_nesting_svg_escapes_part_names():
    sheet = {"parts": [{"name": 'side "A" <1>', "outline_m": [[0, 0], [1, 0], [1, 1]]}]}
    text = develop.svg(sheet, [2, 2])
    assert 'id="side &quot;A&quot; &lt;1>"' in text
