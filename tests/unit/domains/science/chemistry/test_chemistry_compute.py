"""
The computations of the Chemistry agent (engine/domains/science/chemistry), checked against textbook answers and printed tables (the
test set of exercises with known answers): molar masses, balancing, oxidation states, stoichiometry, exact masses and
isotope patterns, pH of acids / bases / salts / buffers, solubility, titrations and end points, statistics tables
(t, F, Grubbs, Dixon), calibration, uncertainty, gases, thermochemistry, kinetics, electrochemistry, Beer-Lambert,
lab helpers, chromatograms, spectra and library matching. Each expected value was computed independently.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from engine.domains.science.chemistry import equilibria as eq
from engine.domains.science.chemistry import formula as fm
from engine.domains.science.chemistry import physical as ph
from engine.domains.science.chemistry import signals as sg
from engine.domains.science.chemistry import stats as st
from engine.domains.science.chemistry.elements import ELEMENTS, element


# --------------------------------------------------------------------------- #
# Periodic table and formulas
# --------------------------------------------------------------------------- #

def test_periodic_table_groups_periods_blocks():
    assert len(ELEMENTS) == 118
    assert (element("Fe").group, element("Fe").period, element("Fe").block) == (8, 4, "d")
    assert (element("Hf").group, element("Rn").group, element("B").group, element("He").group) == (4, 18, 13, 18)
    assert element("Ce").series == "lanthanide" and element("Ce").group is None and element("U").block == "f"
    assert element("Tc").radioactive and not element("U").radioactive and element("oxygen").symbol == "O"
    assert element(79).symbol == "Au"


@pytest.mark.parametrize("text, expected", [
    ("H2O", 18.015), ("C6H12O6", 180.156), ("CuSO4·5H2O", 249.677), ("CaCl2.2H2O", 147.01), ("Ca(OH)2", 74.092),
    ("K4[Fe(CN)6]", 368.35), ("NaCl", 58.44), ("(NH4)2SO4", 132.134),
])
def test_molar_masses(text, expected):
    result = fm.molar_mass(text)
    assert result["molar_mass_g_per_mol"] == pytest.approx(expected, abs=0.01)
    assert result["check"]["agrees"]


def test_charges_are_read_and_reported():
    assert (fm.parse("SO42-").counts, fm.parse("SO42-").charge) == ({"S": 1, "O": 4}, -2)
    assert (fm.parse("Fe3+").counts, fm.parse("Fe3+").charge) == ({"Fe": 1}, 3)
    assert (fm.parse("NH4+").counts, fm.parse("NH4+").charge) == ({"N": 1, "H": 4}, 1)
    assert fm.parse("Fe(CN)6^4-").charge == -4 and fm.parse("Fe+3").charge == 3 and fm.parse("Cu[2+]").charge == 2
    with pytest.raises(fm.FormulaError, match="unknown element"):
        fm.parse("Xy2O")
    with pytest.raises(fm.FormulaError, match="brackets"):
        fm.parse("Ca(OH2")


@pytest.mark.parametrize("equation, expected", [
    ("Fe + O2 -> Fe2O3", "4Fe + 3O2 -> 2Fe2O3"),
    ("C3H8 + O2 -> CO2 + H2O", "C3H8 + 5O2 -> 3CO2 + 4H2O"),
    ("KMnO4 + HCl -> KCl + MnCl2 + H2O + Cl2", "2KMnO4 + 16HCl -> 2KCl + 2MnCl2 + 8H2O + 5Cl2"),
    ("Cr2O72- + Fe2+ + H+ -> Cr3+ + Fe3+ + H2O", "Cr2O72- + 6Fe2+ + 14H+ -> 2Cr3+ + 6Fe3+ + 7H2O"),
    ("Cu + e- -> Cu+", None),
])
def test_balancing_is_checked(equation, expected):
    if expected is None:
        with pytest.raises(fm.FormulaError):
            fm.balance(equation)
        return
    result = fm.balance(equation)
    assert result["balanced"] == expected and result["check"]["agrees"]


def test_balancing_refuses_ambiguous_or_impossible():
    with pytest.raises(fm.FormulaError, match="independent"):
        fm.balance("H2 + O2 -> H2O + H2O2")
    with pytest.raises(fm.FormulaError, match="cannot be balanced"):
        fm.balance("NaCl -> KCl")


@pytest.mark.parametrize("text, expected", [
    ("MnO4-", {"Mn": "7"}), ("Cr2O72-", {"Cr": "6"}), ("H2O2", {"O": "-1"}), ("NaH", {"H": "-1"}),
    ("Fe3O4", {"Fe": "8/3"}), ("OF2", {"O": "2"}), ("NaClO", {"Cl": "1"}), ("NH4+", {"N": "-3"}),
    ("KO2", {"O": "-1/2"}),
])
def test_oxidation_states(text, expected):
    result = fm.oxidation_states(text)
    assert {k: result["states"][k] for k in expected} == expected and result["check"]["agrees"]


def test_limiting_reagent_and_yield():
    result = fm.limiting_reagent("N2 + H2 -> NH3", {"N2": 28.0, "H2": {"mol": 6}}, actual_yield={"NH3": 17.0})
    assert result["limiting_reagent"] == "N2"
    assert result["theoretical_yield"]["NH3"]["g"] == pytest.approx(34.04, abs=0.05)
    assert result["percent_yield"]["NH3"] == pytest.approx(49.9, abs=0.2)
    assert result["check"]["agrees"]


def test_exact_masses_isotopes_and_formula_search():
    glucose = fm.exact_mass("C6H12O6", "M+H")
    assert glucose["monoisotopic_mass_u"] == pytest.approx(180.063388, abs=1e-5)
    assert glucose["mz"] == pytest.approx(181.070665, abs=1e-5)
    assert fm.exact_mass("C6H12O6", "[M-H]-")["mz"] == pytest.approx(179.056112, abs=1e-5)
    pattern = fm.isotope_pattern("C6H5Cl")
    peaks = {p["offset"]: p["relative_percent"] for p in pattern["peaks"]}
    assert peaks[2] == pytest.approx(32.2, abs=0.3) and peaks[1] == pytest.approx(6.5, abs=0.2)
    assert pattern["check"]["agrees"]
    candidates = fm.formulas_from_mass(181.070665, 3, "M+H")["candidates"]
    assert candidates[0]["formula"] == "C6H12O6"


# --------------------------------------------------------------------------- #
# Equilibria
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("systems, cations, anions, expected", [
    ([{"system": "acetic", "conc": 0.1}], 0, 0, 2.88),
    ([{"system": "ammonia", "conc": 0.1}], 0, 0, 11.12),
    ([{"system": "ammonium", "conc": 0.1}], 0, 0.1, 5.12),
    ([], 0, 1e-8, 6.98),                                     # very dilute HCl: water counts
    ([], 0.01, 0, 12.00),                                    # 0.01 M NaOH
    ([{"system": "phosphoric", "conc": 0.1}], 0.1, 0, 4.69),  # NaH2PO4
    ([{"system": "acetic", "conc": 0.2}], 0.1, 0, 4.76),     # equimolar buffer
    ([{"system": "sulfuric", "conc": 0.01}], 0, 0, 1.85),
])
def test_ph_textbook_values(systems, cations, anions, expected):
    result = eq.solve_ph(systems, cations=cations, anions=anions)
    assert result["pH"] == pytest.approx(expected, abs=0.01) and result["check"]["agrees"]


def test_activities_and_temperature_change_the_answer_and_are_stated():
    ideal = eq.solve_ph([{"system": "acetic", "conc": 0.2}], cations=0.1)
    real = eq.solve_ph([{"system": "acetic", "conc": 0.2}], cations=0.1, activity=True)
    assert real["pH"] < ideal["pH"] - 0.08 and real["check"]["agrees"]
    assert any("Davies" in n for n in real["notes"]) and any("ideal" in n for n in ideal["notes"])
    hot = eq.solve_ph([], temperature=50)
    assert hot["pH"] == pytest.approx(13.262 / 2, abs=0.001)
    with pytest.raises(eq.EquilibriumError, match="unknown acid-base"):
        eq.system({"system": "unobtainium", "conc": 0.1})


def test_speciation_solubility_buffer():
    spec = eq.speciation("phosphoric", 0, 14, 0.5)
    assert spec["check"]["fractions_sum_to_one"] and spec["species"][0] == "H3PO4"
    assert eq.alpha_at("acetic", 4.756, 0) == pytest.approx(0.5, abs=1e-6)
    assert eq.solubility(1.8e-10)["molar_solubility"] == pytest.approx(1.342e-5, rel=1e-3)
    assert eq.solubility(1.1e-12, 2, 1)["molar_solubility"] == pytest.approx(6.50e-5, rel=1e-3)
    common = eq.solubility(1.8e-10, common_anion=0.01)
    assert common["molar_solubility"] == pytest.approx(1.8e-8, rel=1e-3) and common["check"]["agrees"]
    buffer = eq.buffer_recipe("acetic", 0.1, 5.0)
    assert buffer["strong_base_conc"] == pytest.approx(0.0637, abs=2e-4) and buffer["check"]["agrees"]


def test_titrations_simulated():
    weak = eq.titration_acid_base([{"system": "acetic", "conc": 0.1}], 25, {"strong_base": 0.1}, 50, 0.5)
    assert weak["equivalence_points"][0]["volume"] == pytest.approx(25.0)
    assert weak["equivalence_points"][0]["pH"] == pytest.approx(8.72, abs=0.02) and weak["check"]["agrees"]
    phosphoric = eq.titration_acid_base([{"system": "phosphoric", "conc": 0.1}], 25, {"strong_base": 0.1}, 80, 0.5)
    assert [round(e["volume"], 2) for e in phosphoric["equivalence_points"]] == [25.0, 50.0, 75.0]
    assert len(phosphoric["inflections"]) == 2 and any("no inflection" in n for n in phosphoric["notes"])
    redox = eq.titration_redox({"e0": 0.68, "n": 1, "conc": 0.05}, {"e0": 1.44, "n": 1, "conc": 0.1}, 50, 40, 1)
    assert redox["equivalence_volume_ml"] == 25 and redox["E_at_equivalence"] == pytest.approx(1.06, abs=1e-4)
    assert redox["check"]["agrees"]
    silver = eq.titration_precipitation(0.05, 0.1, 1.8e-10, 50, 40, 1)
    assert silver["pX"][25] == pytest.approx(4.872, abs=0.002)
    edta = eq.titration_complexometric(0.05, 0.05, 50, 80, 8.79, ph=10, step=1)
    assert edta["conditional_log_kf"] == pytest.approx(8.79 + math.log10(eq.alpha_at("edta", 10)), abs=1e-9)
    assert edta["check"]["agrees"]


def test_end_point_of_a_measured_curve():
    curve = eq.titration_acid_base([{"system": "acetic", "conc": 0.1}], 25, {"strong_base": 0.1}, 40, 0.2)
    rng = np.random.default_rng(0)
    noisy = np.asarray(curve["pH"]) + rng.normal(0, 0.002, len(curve["pH"]))
    result = eq.end_point(curve["volumes_ml"], noisy, gran="weak_acid")
    assert result["first_derivative_max"] == pytest.approx(25.0, abs=0.2)
    assert result["gran"]["end_point"] == pytest.approx(25.0, abs=0.2)
    assert result["gran"]["ka_estimate"] == pytest.approx(10 ** -4.756, rel=0.1)
    titre = eq.titre(25.0, 0.1, 25.0, u_end_point=0.02, u_titrant_conc=0.0002, u_aliquot=0.03)
    assert titre["concentration"] == pytest.approx(0.1) and 0.1 < titre["relative_uncertainty_percent"] < 0.3


# --------------------------------------------------------------------------- #
# Statistics
# --------------------------------------------------------------------------- #

def test_distribution_quantiles_match_the_tables():
    assert st.t_ppf(0.975, 5) == pytest.approx(2.571, abs=1e-3)
    assert st.t_ppf(0.975, 10) == pytest.approx(2.228, abs=1e-3)
    assert st.f_ppf(0.975, 4, 4) == pytest.approx(9.605, abs=1e-3)
    assert st.f_ppf(0.95, 1, 3) == pytest.approx(10.13, abs=1e-2)
    assert st.normal_ppf(0.975) == pytest.approx(1.95996, abs=1e-4)


def test_outlier_tests():
    data = [10.1, 10.2, 10.0, 10.3, 10.1, 12.0, 10.2, 10.1, 10.0, 10.2]
    grubbs = st.grubbs(data)
    assert grubbs["G_critical"] == pytest.approx(2.290, abs=2e-3) and grubbs["outlier"]
    dixon = st.dixon([0.403, 0.410, 0.401, 0.380, 0.400])
    assert dixon["suspect"] == 0.380 and dixon["Q"] == pytest.approx(0.02 / 0.03, abs=1e-9) and dixon["Q_critical"] == 0.710
    assert not dixon["outlier"]
    cochran = st.cochran([[1, 2, 3], [1.1, 1.2, 1.3], [2, 2.1, 2.2], [5, 9, 13]])
    assert cochran["suspect_group"] == 4 and cochran["outlier"]


def test_tests_anova_and_charts():
    assert st.t_test([10.2, 10.4, 10.3, 10.5], reference=10.0)["significant"]
    paired = st.t_test([1, 2, 3, 4], [1.1, 2.1, 2.9, 4.2], paired=True)
    assert not paired["significant"] and paired["df"] == 3
    anova = st.anova([[10.1, 10.2, 10.0], [10.4, 10.5, 10.3], [10.0, 10.1, 9.9]])
    assert anova["repeatability_sd"] == pytest.approx(0.1, abs=1e-9) and anova["significant"]
    assert anova["intermediate_precision_sd"] > anova["repeatability_sd"]
    chart = st.control_chart([0, 0.1, -0.1, 0.2, 3.5, 0, 0.1], mean=0, sd=1)
    assert not chart["in_control"] and chart["violations"][0]["index"] == 4
    assert st.bland_altman([1, 2, 3, 4], [1.1, 2.1, 3.2, 4.1])["bias"] == pytest.approx(-0.125)
    assert st.bland_altman([1, 2, 3], [1.5, 2.5, 3.5])["paired_t"] is None


def test_calibration_lod_loq_unknown_and_linearity():
    x = [0, 2, 4, 6, 8, 10, 12]
    y = [2.1, 5.0, 9.0, 12.6, 17.3, 21.0, 24.7]                  # Miller & Miller fluorescence example
    result = st.calibration(x, y, unknowns=[[13.5]])
    assert result["slope"] == pytest.approx(1.93, abs=0.005) and result["intercept"] == pytest.approx(1.52, abs=0.01)
    assert result["s_y_x"] == pytest.approx(0.4329, abs=1e-3) and result["check"]["agrees"]
    assert result["lod"] == pytest.approx(3.3 * 0.4329 / 1.93, rel=2e-3) and result["loq"] > result["lod"]
    unknown = result["unknowns"][0]
    assert unknown["x0"] == pytest.approx(6.21, abs=0.01) and unknown["sd_x0"] == pytest.approx(0.24, abs=0.01)
    assert "linearity" in result
    addition = st.standard_addition([0, 5, 10, 15, 20, 25, 30], [0.32, 0.41, 0.52, 0.60, 0.70, 0.77, 0.89])
    assert addition["concentration_in_measured_solution"] == pytest.approx(17.3, abs=0.1)
    assert addition["sd"] == pytest.approx(0.749, abs=0.01)
    curved = st.mandel_test([1, 2, 3, 4, 5, 6, 7], [1, 4.1, 8.9, 16.2, 24.8, 36.1, 49.0])
    assert "NOT linear" in curved["conclusion"]


def test_uncertainty_budget_and_rounding():
    budget = st.uncertainty_budget("m / V", {"m": {"value": 100.0, "u": 0.1}, "V": {"value": 50.0, "half_width":
                                   0.05, "distribution": "rectangular"}})
    expected = 2.0 * math.sqrt((0.1 / 100) ** 2 + (0.05 / math.sqrt(3) / 50) ** 2)
    assert budget["combined_standard_uncertainty"] == pytest.approx(expected, rel=1e-6)
    assert budget["check"]["agrees"] and budget["coverage_factor"] == pytest.approx(1.96, abs=0.01)
    assert sum(r["share_percent"] for r in budget["budget"]) == pytest.approx(100)
    with pytest.raises(st.StatsError):
        st.compile_expression("__import__('os').system('x')")
    assert st.round_to_uncertainty(12.34567, 0.0234) == {"value": "12.346", "uncertainty": "0.023", "decimals": 3}
    assert st.round_to_uncertainty(1234.5, 0.0996)["uncertainty"] == "0.10"


# --------------------------------------------------------------------------- #
# Physical chemistry and lab helpers
# --------------------------------------------------------------------------- #

def test_gases_thermo_kinetics_electrochemistry():
    assert ph.ideal_gas(pressure="1 atm", amount=1, temperature="0 °C")["volume"]["L"] == pytest.approx(22.414, abs=1e-3)
    assert ph.combined_gas(p1="1 atm", v1="2 L", t1="300 K", p2="2 atm", t2="600 K")["value"]["L"] == pytest.approx(2)
    haber = ph.gibbs(-92.2, -198.7, 298.15)
    assert haber["delta_g_kj_per_mol"] == pytest.approx(-32.96, abs=0.01) and haber["check"]["agrees"]
    assert haber["check"]["dH_from_dG_kj"] == pytest.approx(-92.2, abs=1e-4)      # Gibbs-Helmholtz, independent
    first = ph.rate_law([0, 10, 20, 30, 40], [1, 0.5, 0.25, 0.125, 0.0625])
    assert first["best_order"] == 1 and first["half_life"] == pytest.approx(10.0) and first["check"]["agrees"]
    arrhenius = ph.arrhenius([300, 310, 320], [1e-3, 2.2e-3, 4.6e-3])
    assert arrhenius["activation_energy_kj_per_mol"] == pytest.approx(60.9, abs=0.1) and arrhenius["check"]["agrees"]
    daniell = ph.cell("Cu2+/Cu", "Zn2+/Zn")
    assert daniell["E0_cell_V"] == pytest.approx(1.1037) and daniell["n"] == 2
    assert daniell["delta_g0_kj"] == pytest.approx(-213.0, abs=0.1)
    assert ph.nernst(0.771, 1, 10)["E_V"] == pytest.approx(0.771 - 0.05916, abs=1e-4)
    assert ph.colligative(molality=1.0)["freezing_point_depression_K"] == pytest.approx(1.86)


def test_spectrophotometry_and_lab_helpers():
    assert ph.beer_lambert(absorbance=0.5, epsilon=5000)["concentration"] == pytest.approx(1e-4)
    assert ph.beer_lambert(transmittance_percent=10, epsilon=1000)["absorbance"] == pytest.approx(1.0)
    mix = ph.multicomponent([[1000, 200], [300, 1500]], [0.6, 0.8])
    assert mix["check"]["agrees"]
    assert ph.prepare_solution(0.1, "250 mL", 58.44)["mass_to_weigh_g"] == pytest.approx(1.461)
    hcl = ph.prepare_solution(1, "1 L", 36.46, stock_percent_w_w=37, stock_density_g_ml=1.19)
    assert hcl["stock_volume_mL"] == pytest.approx(82.8, abs=0.1) and hcl["check"]["agrees"]
    assert ph.dilution(c1=1.0, c2=0.1, v2=100)["v1"] == pytest.approx(10)
    assert ph.convert_concentration(0.001, "mol/L", "mg/L", molar_mass=58.44)["value"] == pytest.approx(58.44)
    hardness = ph.water_hardness(80, 20)
    assert hardness["mg_per_l_CaCO3"] == pytest.approx(282.1, abs=0.2)
    limits = ph.drinking_water_limits(["nitrate", "arsenic"], {"nitrate": 62})
    assert limits["limits"][0]["exceeds"] and "2020/2184" in limits["source"]


# --------------------------------------------------------------------------- #
# Signals
# --------------------------------------------------------------------------- #

def _gauss(t, centre, sigma, height):
    return height * np.exp(-((t - centre) / sigma) ** 2 / 2)


def test_chromatogram_figures_of_merit():
    t = np.linspace(0, 10, 4001)
    y = _gauss(t, 3, 0.1, 1000) + _gauss(t, 3.6, 0.12, 600) + 5 + 0.2 * t
    result = sg.chromatogram(t, y, t0=1.0)
    first, second = result["peaks"]
    assert first["plates_N"] == pytest.approx(900, rel=0.01) and first["asymmetry_As_10"] == pytest.approx(1, abs=0.03)
    assert second["resolution_Rs"] == pytest.approx(0.6 / (2 * 0.22), rel=0.02)
    assert second["retention_factor_k"] == pytest.approx(2.6) and second["selectivity_alpha"] == pytest.approx(1.3)
    assert any("Rs" in h for h in result["hints"]) and result["check"]["agrees"]


def test_tables_spectra_and_library_matching(tmp_path):
    x = np.linspace(400, 4000, 1200)
    ester = _gauss(x, 1740, 15, 1.0) + _gauss(x, 1200, 25, 0.6)
    alcohol = _gauss(x, 3350, 120, 0.8) + _gauss(x, 1050, 20, 0.7)
    library = tmp_path / "lib"
    library.mkdir()
    for name, values in (("ethyl_acetate", ester), ("ethanol", alcohol)):
        (library / f"{name}.csv").write_text("wavenumber;absorbance\n" + "\n".join(
            f"{a:.3f};{b:.6f}".replace(".", ",") for a, b in zip(x, values)), encoding="utf-8")
    query = tmp_path / "unknown.csv"
    query.write_text("\n".join(f"{a},{b}" for a, b in zip(x, ester * 0.9 + 0.01)), encoding="utf-8")
    table = sg.read_xy(library / "ethanol.csv")
    assert table["decimal_comma"] and table["x_label"] == "wavenumber" and table["x"].size == 1200
    match = sg.library_match(query, library)
    assert match["hits"][0]["name"] == "ethyl_acetate" and match["hits"][0]["correlation"] > 0.99
    assert match["check"]["agrees"]
    peaks = sg.peak_list(x, ester)
    assert [round(p["x"]) for p in peaks["peaks"]] == pytest.approx([1200, 1740], abs=3)


def test_ir_spectrum_uses_the_existing_ftir_analysis(tmp_path):
    x = np.linspace(4000, 600, 1701)
    transmittance = 100 - 60 * np.exp(-((x - 1715) / 10) ** 2) - 40 * np.exp(-((x - 2950) / 20) ** 2)
    path = tmp_path / "ketone.jdx"
    lines = ["##TITLE=ketone", "##JCAMP-DX=4.24", "##DATA TYPE=INFRARED SPECTRUM", "##XUNITS=1/CM",
             "##YUNITS=TRANSMITTANCE", f"##FIRSTX={x[0]}", f"##LASTX={x[-1]}", f"##NPOINTS={x.size}",
             "##XFACTOR=1", "##YFACTOR=1", "##XYDATA=(X++(Y..Y))"]
    lines += [f"{a:.2f} {b:.4f}" for a, b in zip(x, transmittance)]
    path.write_text("\n".join(lines + ["##END="]) + "\n", encoding="utf-8")
    result = sg.ir_spectrum(path)
    positions = [round(p["position"]) for p in result["peaks"]]
    assert any(abs(p - 1715) <= 3 for p in positions) and result["y_kind"] == "transmittance"
    carbonyl = next(p for p in result["peaks"] if abs(p["position"] - 1715) <= 3)
    assert any("C=O" in a for a in carbonyl["tentative_assignments"])


def test_msms_cosine_matching(tmp_path):
    library = tmp_path / "lib.msp"
    library.write_text("NAME: caffeine\nPRECURSORMZ: 195.0877\nNum Peaks: 3\n138.066 100\n110.071 20\n195.088 50\n\n"
                       "NAME: other\nPRECURSORMZ: 195.0900\nNum Peaks: 3\n100.0 100\n120.0 50\n150.0 10\n\n",
                       encoding="utf-8")
    result = sg.msms_match([[138.0662, 95], [110.0712, 25], [195.0877, 40]], library, precursor_mz=195.088)
    assert result["hits"][0]["name"] == "caffeine" and result["hits"][0]["cosine"] > 0.98
    assert result["compared"] == 2 and result["check"]["agrees"]
    mgf = tmp_path / "q.mgf"
    mgf.write_text("BEGIN IONS\nTITLE=q1\nPEPMASS=195.0877\n138.066 100\n110.071 20\nEND IONS\n", encoding="utf-8")
    assert next(iter(sg.spectra_of(mgf)))["precursormz"] == "195.0877"
