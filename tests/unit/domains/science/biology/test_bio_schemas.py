"""The Biology tools' schemas are their real contract under strict validation (catalogues: tool_specs.py)."""

from __future__ import annotations

from engine.domains.science.biology.tools import (
    BioAntibiogramTool, BioAssayTool, BioBufferTool, BioDiversityTool, BioFlowTool, BioGeneticsTool, BioGrowthTool,
    BioIdentifyTool, BioKineticsTool, BioMicroscopyTool, BioModelTool, BioSbmlTool, BioTaxonomyTool, _numbers)
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.operations import operation_keys, operation_specs


def violations(tool, arguments):
    return tool_argument_check(tool, arguments, True).violations


def test_every_operation_has_a_catalogue_entry():
    for tool in (BioKineticsTool(), BioAssayTool(), BioGrowthTool(), BioAntibiogramTool(), BioGeneticsTool(),
                 BioModelTool(), BioFlowTool(), BioSbmlTool(), BioTaxonomyTool(), BioMicroscopyTool(),
                 BioIdentifyTool()):
        key, _ = operation_keys(tool)
        assert set(operation_specs(tool)) == set(tool.input_schema["properties"][key]["enum"]), tool.name


def test_calls_that_work_pass():
    assert violations(BioKineticsTool(), {"substrate": [0.5, 1, 2, 4], "rate": "1.6, 2.8, 4.4, 6.1"}) == []
    assert violations(BioBufferTool(), {"buffer": "HEPES", "ph": 7.55, "concentration_mm": 20,
                                        "volume_ml": 1000}) == []
    assert violations(BioAssayTool(), {"concentrations": [0, 1, 2], "signals": [0.1, 0.5, 0.9],
                                       "model": "4PL"}) == []                       # mode defaults, enum case
    assert violations(BioGrowthTool(), {"mode": "cfu", "plates": [{"colonies": "TNTC", "dilution": "10^-4",
                                                                   "volume_ml": 0.1}]}) == []
    assert violations(BioAntibiogramTool(), {"mode": "interpret", "organism": "E. coli",
                                             "results": [{"antibiotic": "ampicillin", "mic": 4},
                                                         {"antibiotic": "cefotaxime", "mic": "<=0.25"}]}) == []
    assert violations(BioGeneticsTool(), {"mode": "chi_square", "observed": [315, 108, 101, 32],
                                          "ratio": "9:3:3:1"}) == []
    assert violations(BioModelTool(), {"model": "sir", "params": {"S0": 990, "I0": 10, "R0": 0, "beta": 0.3,
                                                                  "gamma": 0.1}, "t_end": 160}) == []
    assert violations(BioModelTool(), {"model": "epi_measures", "params": {"r0": 3}}) == []
    assert violations(BioDiversityTool(), {"samples": {"site A": {"oak": 3, "ash": 1}}}) == []
    assert violations(BioSbmlTool(), {"action": "write", "model_id": "decay", "species": {"A": 1},
                                      "parameters": {"k": 0.2}, "reactions": [{"reactants": {"A": 1}, "k": "k"}]}) == []
    assert violations(BioTaxonomyTool(), {"query": "Homo sapiens"}) == []           # source defaults to ncbi
    assert violations(BioMicroscopyTool(), {"path": "a.tif", "action": "count_cells", "min_size_px": 30}) == []


def test_wrong_calls_are_refused():
    assert violations(BioKineticsTool(), {"mode": "inhibition", "substrate": [1, 2], "rate": [1, 2]})  # inhibitor
    assert violations(BioGrowthTool(), {"mode": "generation", "n0": 10})                               # n, elapsed
    assert violations(BioGeneticsTool(), {"mode": "drift", "p0": 0.5})                                 # N, generations
    assert violations(BioModelTool(), {"model": "logistic", "params": {"N0": 10, "r": 0.5}, "t_end": 10})  # K
    assert violations(BioModelTool(), {"model": "sir", "params": {"S0": 1, "I0": 1, "R0": 0, "beta": 1,
                                                                  "gamma": 1}})                        # t_end
    assert violations(BioSbmlTool(), {"action": "simulate", "path": "m.sbml"})                         # t_end
    assert violations(BioAssayTool(), {"mode": "standard_curve", "concentrations": [1, 2]})            # signals


def test_values_the_code_falls_back_on_pass():
    """Values run() maps to a default (unknown curve model, dominance, segmentation method) are not refused."""
    assert violations(BioAssayTool(), {"concentrations": [1, 2], "signals": [1, 2], "model": "cubic"}) == []
    assert violations(BioGeneticsTool(), {"mode": "cross", "parent1": "Aa", "parent2": "Aa",
                                          "dominance": "partial"}) == []
    assert violations(BioMicroscopyTool(), {"path": "a.tif", "action": "count_cells", "method": "Otsu"}) == []
    assert violations(BioTaxonomyTool(), {"query": "Quercus", "limit": 0, "occurrences": 500}) == []
    assert violations(BioDiversityTool(), {"path": "a.csv", "rarefy_to": 0}) == []


def test_number_lists_as_text():
    assert _numbers("1, 2; 3") == ["1", "2", "3"]
    assert _numbers("[1, 2, 3]") == ["1", "2", "3"]
