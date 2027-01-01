"""The chemistry tools' schemas are their real contract under strict validation (catalogues: tool_specs.py)."""

from __future__ import annotations

import asyncio

from engine.domains.science.chemistry.tools import (
    ChemAnalyzeTool, ChemComputeTool, ChemMolarMassTool, ChemMoleculeTool, ChemPlotTool, ChemPubChemTool,
    ChemStructureFileTool)
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.operations import operation_specs


def violations(tool, arguments):
    return tool_argument_check(tool, arguments, True).violations


def test_every_operation_has_a_catalogue_entry():
    for tool in (ChemComputeTool(), ChemAnalyzeTool(), ChemPlotTool(), ChemMoleculeTool(), ChemStructureFileTool(),
                 ChemPubChemTool()):
        assert set(operation_specs(tool)) == set(tool.input_schema["properties"]["operation"]["enum"]), tool.name


def test_compute_catalogue_follows_the_signatures():
    tool = ChemComputeTool()
    assert violations(tool, {"operation": "molar_mass", "args": {"text": "CuSO4·5H2O"}}) == []
    assert violations(tool, {"operation": "ideal_gas", "args": {"pressure": "1 atm", "amount": 1,
                                                                "temperature": "25 °C"}}) == []
    assert violations(tool, {"operation": "molar_mass", "args": {"formula": "H2O"}})        # _call refuses it too
    answer = asyncio.run(tool.run({"operation": "catalogue", "args": {"operation": "ph"}}, None))
    assert answer.ok and "systems" in answer.output


def test_plot_titrations_take_only_the_function_arguments_and_the_labels():
    tool = ChemPlotTool()
    call = {"analyte": [{"system": "acetic", "conc": 0.1}], "v0": 25, "titrant": {"strong_base": 0.1}, "v_max": 50}
    assert violations(tool, {"operation": "titration_acid_base", "args": {**call, "title": "HAc"}}) == []
    assert violations(tool, {"operation": "titration_acid_base", "args": {**call, "xlabel": "V"}})   # not read
    assert violations(tool, {"operation": "xy", "args": {"title": "t"}})                             # series
    assert violations(tool, {"operation": "calibration", "args": {"x": [0, 1, 2], "y": [0.1, 1.0, 2.1],
                                                                  "xlabel": "c (mg/L)"}}) == []


def test_flat_tools_and_defaults():
    assert violations(ChemPubChemTool(), {"identifier": "aspirin"}) == []           # operation defaults to properties
    assert violations(ChemMolarMassTool(), {"formulas": "H2O"}) == []                # one formula as text
    assert violations(ChemMoleculeTool(), {"operation": "properties", "smiles": "CCO"}) == []
    assert violations(ChemMoleculeTool(), {"operation": "search", "query": "c1ccccc1"})          # file
    assert violations(ChemStructureFileTool(), {"operation": "convert", "smiles": "CCO", "to": "xyz",
                                                "via": "RDKit"}) == []
    assert violations(ChemAnalyzeTool(), {"operation": "chromatogram", "path": "run.csv",
                                          "args": {"baseline": "Linear", "x_column": "time"}}) == []
    assert violations(ChemAnalyzeTool(), {"operation": "chromatogram", "path": "run.csv",
                                          "args": {"baseline": "spline"}})                  # signals.py raises


def test_values_the_code_falls_back_on_pass():
    assert violations(ChemAnalyzeTool(), {"operation": "end_point", "path": "t.csv", "args": {"gran": "yes"}}) == []
    assert violations(ChemAnalyzeTool(), {"operation": "library_match", "path": "q.jdx",
                                          "args": {"preprocessing": "raw"}}) == []
    assert violations(ChemPlotTool(), {"operation": "xy", "args": {"series": [{"x": [1, 2], "y": [3, 4],
                                                                               "style": "dashed"}]}}) == []
    assert violations(ChemMoleculeTool(), {"operation": "search", "file": "a.sdf", "query": "CCO",
                                           "mode": "tanimoto", "threshold": 1.5}) == []
    assert violations(ChemStructureFileTool(), {"operation": "draw", "smiles": "CCO", "format": "jpeg",
                                                "via": "obabel"}) == []
    assert violations(ChemPubChemTool(), {"identifier": "x", "namespace": "sid"})       # pubchem.py raises
