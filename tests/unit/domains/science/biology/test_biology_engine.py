"""
The computations, readers and writers of the Biology agent (engine/domains/science/biology), on small fixtures with expected values
computed independently (closed forms, brute-force enumerations, published textbook numbers):

  - special functions (chi-square, Student's t) against tabulated values; least squares recovers known parameters;
  - enzyme kinetics, inhibition model choice, growth curve / generation time / CFU, antibiogram categories with
    censored MICs, MIC of a dilution series with skipped wells;
  - genetics (dihybrid cross, chi-square, Hardy-Weinberg exact test vs brute force, map functions, drift seeded,
    selection equilibrium), population / epidemic models vs closed forms, epidemiological measures;
  - diversity indices, buffers, standard curves, densitometry;
  - FCS write / read round trip, a hand-made big-endian integer FCS 3.0, gating and compensation; SBML write / read /
    simulate vs exp(-kt), unsupported models refused, entity declarations refused;
  - Sea-Bird .cnv, RDML, Darwin Core Archive, food tables, offline NCBI taxonomy, SVG charts escaped;
  - the image helper in the agent's Python when that environment exists (skipped otherwise).
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import zipfile
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest

from engine.domains.science.biology import (antibiogram, assays, buffers, charts, diversity, fcs, fieldfiles, genetics, growth,
                            kinetics, models, sbml, taxonomy)
from engine.domains.science.biology.numeric import BiologyError, chi2_sf, fit_curve, integrate, t_ppf, t_sf2


# --------------------------------------------------------------------------- #
# Numeric core
# --------------------------------------------------------------------------- #

def test_special_functions_match_tables():
    assert chi2_sf(3.841458820694124, 1) == pytest.approx(0.05, abs=1e-12)
    assert chi2_sf(11.070497693516351, 5) == pytest.approx(0.05, abs=1e-12)
    assert chi2_sf(0.0, 3) == 1.0
    assert t_ppf(0.975, 10) == pytest.approx(2.2281388519649385, abs=1e-9)
    assert t_ppf(0.025, 4) == pytest.approx(-2.7764451051977987, abs=1e-9)
    assert t_sf2(1.959963984540054, 1e7) == pytest.approx(0.05, abs=1e-6)


def test_fit_recovers_parameters_and_integration_matches_exponential():
    x = np.linspace(0, 5, 30)
    y = 3.0 * np.exp(-0.7 * x) + 0.5
    fit = fit_curve(lambda x, p: p[0] * np.exp(-p[1] * x) + p[2], x, y, [1, 1, 0], ["a", "k", "c"])
    assert fit.values == pytest.approx([3.0, 0.7, 0.5], rel=1e-6) and fit.r2 == pytest.approx(1.0)
    times, states = integrate(lambda t, s: -0.5 * s, [1.0], 4.0, 0.01, points=5)
    assert states[-1, 0] == pytest.approx(math.exp(-2.0), rel=1e-9)
    with pytest.raises(BiologyError):
        fit_curve(lambda x, p: p[0] * x, np.array([1.0]), np.array([2.0]), [1, 1], ["a", "b"])


# --------------------------------------------------------------------------- #
# Biochemistry and microbiology
# --------------------------------------------------------------------------- #

def test_michaelis_menten_and_kcat():
    s = [0.25, 0.5, 1, 2, 4, 8, 16, 32]
    v = [12 * x / (2.5 + x) for x in s]
    report = kinetics.michaelis_menten(s, v, enzyme_conc=0.002)
    text = report.text()
    assert "Vmax = 12 " in text and "Km = 2.5 " in text and "kcat = Vmax / [E] = 6000" in text
    assert "Lineweaver-Burk" in text and len(report.rows) == len(s) and report.series


def test_inhibition_picks_the_generating_model():
    rng = np.random.default_rng(4)
    s, i, v = [], [], []
    for level in (0, 2, 6):
        for x in (0.5, 1, 2, 4, 8, 16):
            s.append(x)
            i.append(level)
            v.append(10 * x / (3 + x * (1 + level / 2.0)) * (1 + rng.normal(0, 0.005)))
    report = kinetics.inhibition(s, i, v)
    assert "Best model by AICc: uncompetitive" in report.text()
    with pytest.raises(BiologyError):
        kinetics.inhibition([1, 2, 3], [0, 0, 0], [1, 2, 3])


def test_growth_curve_generation_and_cfu():
    t = np.arange(0, 10, 0.5)
    od = np.minimum(0.01 * np.exp(0.693 * np.clip(t - 1.5, 0, None)), 2.0)
    text = growth.growth_curve(t.tolist(), od.tolist()).text()
    assert "mu_max = 0.693 per h" in text and "doubling (generation) time = ln2 / mu_max = 1 h (60.01 min)" in text
    assert "lag time (tangent method) = 1.5 h" in text
    text = growth.generation(1e3, 1.6e4, 2.0).text()
    assert "generations n = log2(N/N0) = 4" in text and "generation time g = t / n = 0.5 h" in text
    plates = [{"colonies": 250, "dilution": "10^-6", "volume_ml": 0.1},
              {"colonies": 30, "dilution": 1e-7, "volume_ml": 0.1},
              {"colonies": "TNTC", "dilution": "1:100000", "volume_ml": 0.1}]
    report = growth.cfu(plates)
    expected = (250 + 30) / (0.1 * 1e-6 + 0.1 * 1e-7)          # weighted mean over dilutions (ISO 7218)
    assert f"{expected:.3g}" in report.text() and report.rows[2]["used"] == "no (TNTC)"
    assert "ESTIMATED" in growth.cfu([{"colonies": 12, "dilution": 1e-3, "volume_ml": 1}]).text()


def test_antibiogram_categories_and_censored_values():
    table = antibiogram.read_breakpoints(
        "organism,antibiotic,mic_s,mic_r,zone_s,zone_r,version\n"
        "Enterobacterales,ciprofloxacin,0.25,0.5,25,22,EUCAST v15.0\n"
        "Staphylococcus,ciprofloxacin,0.001,4,50,17,EUCAST v15.0\n")
    report = antibiogram.interpret("Escherichia coli", [
        {"antibiotic": "Ciprofloxacin", "mic": "0.125"}, {"antibiotic": "ciprofloxacin", "mic": "0.5"},
        {"antibiotic": "ciprofloxacin", "mic": "1"}, {"antibiotic": "ciprofloxacin", "zone_mm": 23},
        {"antibiotic": "ciprofloxacin", "mic": "<=0.5"}, {"antibiotic": "ciprofloxacin", "mic": ">1"},
        {"antibiotic": "gentamicin", "mic": "1"}], table)
    assert [row["category"] for row in report.rows] == ["S", "I", "R", "I", "?", "R", ""]
    assert "EUCAST v15.0" in report.lines[0] and "not a therapy" in report.text()
    assert antibiogram.categorise_mic("<=0.25", 0.25, 0.5) == "S"
    series = antibiogram.mic_from_series([8, 0.5, 1, 2, 4], [False, True, True, False, False]).text()
    assert "MIC = 2 mg/L" in series and "skipped" not in series
    assert "skipped wells" in antibiogram.mic_from_series([1, 2, 4, 8], [True, False, True, False]).text()


# --------------------------------------------------------------------------- #
# Genetics
# --------------------------------------------------------------------------- #

def test_dihybrid_and_incomplete_dominance():
    report = genetics.cross("AaBb", "AaBb")
    phenotypes = {r["class"]: Fraction(r["fraction"]) for r in report.rows if r["kind"] == "phenotype"}
    assert phenotypes == {"A_B_": Fraction(9, 16), "A_bb": Fraction(3, 16), "aaB_": Fraction(3, 16),
                          "aabb": Fraction(1, 16)}
    assert "Phenotypic ratio 9:3:3:1" in report.text()
    pink = genetics.cross("Rr", "Rr", "incomplete")
    assert {r["class"]: r["fraction"] for r in pink.rows if r["kind"] == "phenotype"} == \
        {"Rr": "1/2", "RR": "1/4", "rr": "1/4"}
    with pytest.raises(BiologyError):
        genetics.cross("Ab", "Aa")


def test_chi_square_mendel_data():
    text = genetics.chi_square([315, 108, 101, 32], "9:3:3:1").text()      # Mendel's peas
    assert "X² = 0.4700, df = 3, p = 0.9254" in text


def _hwe_brute_force(het: int, hom1: int, hom2: int) -> float:
    n = het + hom1 + hom2
    n_a = 2 * hom1 + het
    n_b = 2 * n - n_a

    def probability(h):
        aa = (n_a - h) // 2
        bb = n - aa - h
        return math.exp(math.lgamma(n + 1) - math.lgamma(aa + 1) - math.lgamma(h + 1) - math.lgamma(bb + 1)
                        + h * math.log(2) + math.lgamma(n_a + 1) + math.lgamma(n_b + 1) - math.lgamma(2 * n + 1))
    possible = [h for h in range(n_a % 2, min(n_a, n_b) + 1, 2)]
    observed = probability(het)
    return sum(probability(h) for h in possible if probability(h) <= observed * (1 + 1e-9))


@pytest.mark.parametrize("counts", [(10, 30, 5), (57, 14, 929), (0, 20, 30), (40, 20, 40), (1, 2, 3)])
def test_hardy_weinberg_exact_matches_enumeration(counts):
    het, hom1, hom2 = counts
    assert genetics.hwe_exact_p(het, hom1, hom2) == pytest.approx(_hwe_brute_force(het, hom1, hom2), rel=1e-9)


def test_hardy_weinberg_report_and_map_functions():
    text = genetics.hardy_weinberg(298, 489, 213).text()
    assert "p(A) = 0.5425" in text and "chi-square test (1 df)" in text and "exact test" in text
    text = genetics.map_distance(recombinants=20, total=100).text()
    assert f"{-50 * math.log(1 - 0.4):.3f} cM" in text and f"{25 * math.log(1.4 / 0.6):.3f} cM" in text
    assert "independently" in genetics.map_distance(0.5).text()


def test_drift_is_reproducible_and_selection_reaches_equilibrium():
    first = genetics.drift(20, 0.5, 50, 4, seed=7)
    second = genetics.drift(20, 0.5, 50, 4, seed=7)
    assert first.rows == second.rows and "random seed 7" in first.text()
    report = genetics.selection(0.05, 0.8, 1.0, 0.6, 400)
    s, t = 0.2, 0.4
    assert report.rows[-1]["p"] == pytest.approx(t / (s + t), abs=1e-6)


# --------------------------------------------------------------------------- #
# Ecology, epidemiology
# --------------------------------------------------------------------------- #

def test_models_against_closed_forms():
    text = models.simulate("logistic", {"N0": 5, "r": 0.4, "K": 500}, 40).text()
    assert "max difference" in text and "e-" in text.split("max difference")[1].split("\n")[0]
    report = models.simulate("sir", {"S0": 9999, "I0": 1, "R0": 0, "beta": 0.5, "gamma": 0.25}, 400)
    final = report.rows[-1]["R"] / 10000
    z = 0.5
    for _ in range(200):
        z = 1 - math.exp(-2 * z)                               # final-size equation, R0 = 2
    assert final == pytest.approx(z, abs=2e-3) and "R0 = beta/gamma = 2" in report.text()
    seir = models.simulate("seir", {"S0": 990, "E0": 0, "I0": 10, "R0": 0, "beta": 0.3, "sigma": 0.2,
                                    "gamma": 0.1}, 300)
    assert set(seir.rows[0]) == {"time", "S", "E", "I", "R"}
    assert "stable coexistence" in models.simulate("competition", {"N1": 10, "N2": 10, "r1": 1, "r2": 1, "K1": 100,
                                                                    "K2": 100, "a12": 0.5, "a21": 0.5}, 20).text()
    with pytest.raises(BiologyError):
        models.simulate("sir", {"S0": 1}, 10)


def test_epidemiological_measures():
    text = models.epi_measures({"new_cases": 50, "population": 10000, "deaths": 5, "r0": 4}).text()
    assert "0.5000%" in text and "500 per 100,000" in text and "10.0000%" in text and "75.00%" in text


def test_diversity_indices():
    even = diversity.alpha({"a": 10, "b": 10, "c": 10, "d": 10})
    assert even["shannon_H"] == pytest.approx(math.log(4)) and even["pielou_J"] == pytest.approx(1.0)
    assert even["simpson_D"] == pytest.approx(0.25) and even["chao1"] == 4
    uneven = diversity.alpha({"a": 1, "b": 1, "c": 2, "d": 6}, rarefy_to=10)
    assert uneven["rarefied_richness_10"] == pytest.approx(4.0)
    assert diversity.bray_curtis({"a": 6, "b": 4}, {"a": 4, "c": 6}) == pytest.approx(1 - 2 * 4 / 20)
    assert diversity.jaccard({"a": 1, "b": 1}, {"b": 2, "c": 1}) == pytest.approx(2 / 3)
    samples = diversity.from_table("scientificName,individualCount,locality\nParus major,2,A\nParus major,,B\n"
                                   "Erithacus rubecula,3,A\n", "locality")
    assert samples == {"A": {"Parus major": 2.0, "Erithacus rubecula": 3.0}, "B": {"Parus major": 1.0}}


def test_chao1_formula():
    values = diversity.alpha({"a": 1, "b": 1, "c": 2, "d": 6})
    assert values["chao1"] == pytest.approx(4 + 2 * 1 / (2 * (1 + 1)))


def test_darwin_core_archive(tmp_path):
    archive = tmp_path / "dwca-birds.zip"
    meta = ('<archive xmlns="http://rs.tdwg.org/dwc/text/"><core rowType="http://rs.tdwg.org/dwc/terms/Occurrence" '
            'fieldsTerminatedBy="\\t" ignoreHeaderLines="1"><files><location>occurrence.txt</location></files>'
            '<id index="0"/><field index="1" term="http://rs.tdwg.org/dwc/terms/scientificName"/>'
            '<field index="2" term="http://rs.tdwg.org/dwc/terms/locality"/></core></archive>')
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("meta.xml", meta)
        handle.writestr("occurrence.txt", "id\tname\tplace\n1\tPica pica\tPark\n2\tPica pica\tPark\n3\tCorvus corax\tHill\n")
    assert diversity.from_dwca(archive, "locality") == {"Park": {"Pica pica": 2.0}, "Hill": {"Corvus corax": 1.0}}


# --------------------------------------------------------------------------- #
# Lab calculations
# --------------------------------------------------------------------------- #

def test_buffer_recipes():
    report = buffers.recipe("HEPES", 7.55, 20, 1000)
    assert report.rows[0]["base_fraction"] == pytest.approx(0.5) and "4766 mg" in report.text()
    cold = buffers.recipe("tris", 8.0, 50, 100, temperature_c=4)
    assert cold.rows[0]["pKa_T"] == pytest.approx(8.10 + 0.028 * 21)
    phosphate = buffers.recipe("PBS", 7.2, 100, 1000)
    assert "NaH2PO4" in phosphate.text() and "5999 mg" in phosphate.text()
    assert "WARNING" in buffers.recipe("MES", 8.5, 10, 100).text()
    custom = buffers.recipe("mybuffer", 5.0, 10, 100, pka=5.0, molar_mass=100)
    assert "100 mg" in custom.text()
    with pytest.raises(BiologyError):
        buffers.recipe("unknown-buffer", 7, 10, 10)


def test_standard_curves_and_densitometry():
    x = [0, 0.25, 0.5, 1.0, 1.5, 2.0]
    y = [0.05 + 0.6 * c for c in x]
    report = assays.standard_curve(x, y, [0.65, 2.0], dilution=5, unit="mg/mL")
    assert report.rows[0]["on_curve"] == pytest.approx(1.0) and report.rows[0]["with_dilution"] == pytest.approx(5.0)
    assert "OUTSIDE the standards" in report.rows[1]["note"]
    conc = [0.1, 0.3, 1, 3, 10, 30, 100, 300]
    signal = [0.1 + (2.5 - 0.1) / (1 + (c / 8.0) ** -1.1) for c in conc]
    four = assays.standard_curve(conc, signal, [1.3], model="4pl")
    expected = 8.0 * ((2.5 - 0.1) / (1.3 - 0.1) - 1) ** (1 / -1.1)
    assert four.rows[0]["on_curve"] == pytest.approx(expected, rel=1e-4)
    blot = assays.densitometry([{"lane": "ctrl", "target": 100, "loading": 200},
                                {"lane": "drug", "target": 300, "loading": 200}], "ctrl")
    assert blot.rows[1]["fold_change"] == pytest.approx(3.0)


# --------------------------------------------------------------------------- #
# Files
# --------------------------------------------------------------------------- #

def test_fcs_round_trip_gates_and_export(tmp_path):
    rng = np.random.default_rng(1)
    data = np.column_stack([rng.uniform(0, 100, 500), rng.uniform(0, 10, 500)])
    target = tmp_path / "sample.fcs"
    fcs.write_fcs(target, ["FSC-A", "FL1-A"], data, ["", "CD3"])
    read = fcs.read_fcs(target)
    assert read.version == "FCS3.1" and np.allclose(read.data, data.astype("float32"))
    assert read.channel("cd3") == 1
    report, mask = fcs.apply_gates(read, [{"name": "big", "channel": "FSC-A", "min": 50},
                                          {"name": "CD3+", "channel": "CD3", "min": 5}])
    expected = int(((data[:, 0] >= 50) & (data[:, 1] >= 5)).sum())
    assert report.rows[-1]["events"] == expected == int(mask.sum())
    with pytest.raises(FileExistsError):
        fcs.write_fcs(target, ["A"], data[:, :1])                  # never overwrites


def test_fcs_big_endian_integers_and_spillover(tmp_path):
    values = np.array([[100, 200], [300, 400], [500, 600]], dtype=">u2")
    text = ("/$BYTEORD/4,3,2,1/$DATATYPE/I/$MODE/L/$PAR/2/$TOT/3/$P1N/FL1/$P1B/16/$P1R/1024/$P2N/FL2/$P2B/16/"
            "$P2R/1024/$SPILLOVER/2,FL1,FL2,1,0.1,0,1/")
    body = values.tobytes()
    text_start = 58
    data_start = text_start + len(text)
    header = b"FCS3.0    " + b"".join(f"{v:>8}".encode() for v in (text_start, data_start - 1, data_start,
                                                                       data_start + len(body) - 1, 0, 0))
    path = tmp_path / "old.fcs"
    path.write_bytes(header + text.encode() + body)
    read = fcs.read_fcs(path)
    assert read.data.tolist() == [[100, 200], [300, 400], [500, 600]] and read.notes
    compensated = fcs.compensate(read)
    assert compensated.data[0].tolist() == pytest.approx([100, 200 - 0.1 * 100])
    (tmp_path / "x.fcs").write_bytes(b"NOTFCS" + b" " * 60)
    with pytest.raises(BiologyError, match="not an FCS file"):
        fcs.read_fcs(tmp_path / "x.fcs")


def test_sbml_write_read_simulate(tmp_path):
    target = tmp_path / "decay.sbml"
    sbml.write_mass_action(target, "decay", {"A": 2.0, "B": 0.0}, {"k": 0.3},
                           [{"id": "r1", "reactants": {"A": 1}, "products": {"B": 1}, "k": "k"}], volume=3.0)
    model = sbml.read_sbml(target)
    assert "rate = k*cell*A" in sbml.describe(model).text()
    report = sbml.simulate(model, 5.0)
    assert report.rows[-1]["A"] == pytest.approx(2.0 * math.exp(-1.5), rel=1e-8)
    assert report.rows[-1]["A"] + report.rows[-1]["B"] == pytest.approx(2.0)
    dimer = tmp_path / "dimer.sbml"
    sbml.write_mass_action(dimer, "dimer", {"M": 1.0, "D": 0.0}, {"kd": 1.0},
                           [{"id": "r", "reactants": {"M": 2}, "products": {"D": 1}, "k": "kd"}])
    rows = sbml.simulate(sbml.read_sbml(dimer), 1.0).rows        # dM/dt = -2 kd M^2 -> M = 1 / (1 + 2 t)
    assert rows[-1]["M"] == pytest.approx(1 / 3, rel=1e-6)


def test_sbml_unsupported_and_unsafe(tmp_path):
    rules = tmp_path / "rules.xml"
    rules.write_text('<sbml xmlns="http://www.sbml.org/sbml/level2/version4" level="2" version="4"><model id="m">'
                     '<listOfSpecies><species id="A" compartment="c" initialConcentration="1"/></listOfSpecies>'
                     '<listOfRules><assignmentRule variable="A"/></listOfRules><listOfReactions>'
                     '<reaction id="r"><listOfReactants><speciesReference species="A"/></listOfReactants>'
                     '<kineticLaw><math xmlns="http://www.w3.org/1998/Math/MathML"><apply><times/><cn>2</cn>'
                     '<ci>A</ci></apply></math></kineticLaw></reaction></listOfReactions></model></sbml>')
    model = sbml.read_sbml(rules)
    assert model.unsupported == ["1 rules"]
    with pytest.raises(BiologyError, match="libRoadRunner"):
        sbml.simulate(model, 1.0)
    evil = tmp_path / "evil.xml"
    evil.write_text('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><sbml/>')
    with pytest.raises(BiologyError, match="entities"):
        sbml.read_sbml(evil)


CNV = """* Sea-Bird SBE 9 Data File:
* FileName = test.hex
# nquan = 3
# name 0 = prDM: Pressure, Digiquartz [db]
# name 1 = t090C: Temperature [ITS-90, deg C]
# name 2 = sal00: Salinity, Practical [PSU]
# start_time = Jun 01 2024 10:00:00
# bad_flag = -9.990e-29
*END*
      2.000    18.0000    38.0000
     10.000    18.0000    38.0500
     20.000    17.9000    38.1000
     30.000    16.5000    38.2000
     40.000    15.0000 -9.990e-29
"""


def test_cnv_profile(tmp_path):
    path = tmp_path / "cast01.cnv"
    path.write_text(CNV, encoding="latin-1")
    columns, rows, facts = fieldfiles.read_cnv(path)
    assert [c["short"] for c in columns] == ["prDM", "t090C", "sal00"] and math.isnan(rows[-1][2])
    text = fieldfiles.describe_cnv(path).text()
    assert "mixed-layer depth" in text and "30.0 db" in text and "Jun 01 2024" in text


def test_rdml(tmp_path):
    xml = ('<rdml xmlns="http://www.rdml.org" version="1.2"><sample id="ctrl"><type>unkn</type></sample>'
           '<experiment id="e"><run id="r"><react id="1"><sample id="ctrl"/><data><tar id="GAPDH"/><cq>18.2</cq>'
           '</data></react><react id="2"><sample id="ctrl"/><data><tar id="GAPDH"/><cq>18.4</cq></data></react>'
           '<react id="3"><sample id="ctrl"/><data><tar id="IL6"/><cq></cq></data></react></run></experiment></rdml>')
    path = tmp_path / "plate.rdml"
    with zipfile.ZipFile(path, "w") as handle:
        handle.writestr("rdml_data.xml", xml)
    report = fieldfiles.read_rdml(path)
    assert len(report.rows) == 3 and "1 without Cq" in report.text()
    assert "GAPDH / ctrl: mean Cq 18.300, SD 0.141 (n = 2)" in report.text()


def test_food_table(tmp_path):
    table = tmp_path / "foods.csv"
    table.write_text("Alimento;Energia (kcal);Proteine (g);Sodio (mg)\nPasta di semola, cruda;353;13,0;3\n"
                     "Olio extravergine di oliva;899;0;tr\nPomodori maturi;19;1,2;<5\n", encoding="utf-8")
    # The Biology agent reads the Cooking agent's food table (engine/domains/everyday/cooking/foodtable.py, the food_nutrition tool)
    from engine.domains.everyday.cooking import foodtable

    loaded = foodtable.load(table)
    results = foodtable.nutrition(loaded, [{"food": "pasta di semola", "grams": 80}, {"food": "olio", "grams": 10},
                                           {"food": "pomodori", "grams": 100}, {"food": "caviale", "grams": 5}])
    total = foodtable.totals(results)
    assert total["energy_kcal"] == pytest.approx(391.3) and total["protein_g"] == pytest.approx(11.6)
    text = foodtable.report(loaded, results)
    assert "caviale" in text and "trace" in text and "<" in text, text


def test_offline_taxonomy(tmp_path):
    dump = tmp_path / "taxdump"
    dump.mkdir()
    (dump / "nodes.dmp").write_text("1\t|\t1\t|\tno rank\t|\n2759\t|\t1\t|\tsuperkingdom\t|\n"
                                    "9604\t|\t2759\t|\tfamily\t|\n9605\t|\t9604\t|\tgenus\t|\n"
                                    "9606\t|\t9605\t|\tspecies\t|\n")
    (dump / "names.dmp").write_text("1\t|\troot\t|\t\t|\tscientific name\t|\n2759\t|\tEukaryota\t|\t\t|\tscientific name\t|\n"
                                    "9604\t|\tHominidae\t|\t\t|\tscientific name\t|\n"
                                    "9605\t|\tHomo\t|\t\t|\tscientific name\t|\n"
                                    "9606\t|\tHomo sapiens\t|\t\t|\tscientific name\t|\n"
                                    "9606\t|\thuman\t|\t\t|\tgenbank common name\t|\n")
    index = tmp_path / "data" / "taxonomy.sqlite"
    found = taxonomy.lookup(dump, index, "human")
    assert found[0]["taxid"] == 9606 and found[0]["name"] == "Homo sapiens"
    assert taxonomy.lineage_text(found[0]) == "superkingdom: Eukaryota > family: Hominidae > genus: Homo > species: Homo sapiens"
    assert taxonomy.lookup(dump, index, "9605")[0]["children"] == 1
    assert sorted(p.name for p in dump.iterdir()) == ["names.dmp", "nodes.dmp"]   # the user's folder only read


def test_svg_chart_escapes_labels():
    from engine.domains.science.biology.numeric import Report, Series

    report = Report(series=[Series("<script>", [0, 1, 2], [1, 2, 3], points=True), Series("fit", [0, 2], [1, 3])],
                    title="a & b", x_label="t", y_label="y")
    svg = charts.svg_chart(report)
    assert svg.startswith("<svg") and "<script>" not in svg and "&lt;script&gt;" in svg and "a &amp; b" in svg


# --------------------------------------------------------------------------- #
# The image helper (agent's Python)
# --------------------------------------------------------------------------- #

AGENT_PYTHON = Path(os.path.expanduser("~/miniforge3/envs/chatbot_agent/bin/python"))
HELPER = Path(__file__).resolve().parents[5] / "engine" / "sandbox" / "helpers" / "biology_engine.py"


def _agent_python_with(*modules) -> bool:
    if not AGENT_PYTHON.exists():
        return False
    probe = subprocess.run([str(AGENT_PYTHON), "-c", "import " + ", ".join(modules)], capture_output=True)
    return probe.returncode == 0


@pytest.mark.skipif(not _agent_python_with("skimage", "tifffile", "PIL"), reason="agent environment not available")
def test_helper_counts_cells_and_colonies(tmp_path):
    from PIL import Image

    image = np.full((120, 120), 20, dtype=np.uint8)
    yy, xx = np.mgrid[:120, :120]
    for y, x in ((25, 25), (25, 90), (80, 50), (95, 100)):
        image[(yy - y) ** 2 + (xx - x) ** 2 < 100] = 220
    Image.fromarray(image).save(tmp_path / "nuclei.png")
    outputs = tmp_path / "out"
    for operation, expected in (("count_cells", ("count", 4)), ("count_colonies", ("colonies", 4))):
        request = {"operation": operation, "path": str(tmp_path / "nuclei.png"), "outputs": str(outputs),
                   "args": {"min_size_px": 20, "dish_fraction": 1.4}}
        run = subprocess.run([str(AGENT_PYTHON), "-I", str(HELPER), json.dumps(request)], capture_output=True,
                             text=True, timeout=120)
        answer = json.loads(run.stdout.strip().splitlines()[-1].split(" ", 1)[1])
        assert answer["ok"], answer
        assert answer["result"][expected[0]] == expected[1]
        assert all(Path(f).is_file() for f in answer["files"])
    request = {"operation": "ephys", "path": str(tmp_path / "x.abf"), "outputs": str(outputs), "args": {}}
    run = subprocess.run([str(AGENT_PYTHON), "-I", str(HELPER), json.dumps(request)], capture_output=True, text=True,
                         timeout=120)
    answer = json.loads(run.stdout.strip().splitlines()[-1].split(" ", 1)[1])
    assert answer["ok"] or answer["missing"] == "pyabf"

