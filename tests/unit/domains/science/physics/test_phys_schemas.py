"""The physics tools' schemas are their real contract under strict validation (catalogues: tool_specs.py)."""

from __future__ import annotations

from engine.domains.science.physics.tools import (
    PhysAnalyzeTool, PhysCheckTool, PhysConstantTool, PhysExtractTool, PhysPlotTool)
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.operations import operation_specs


def violations(tool, arguments):
    return tool_argument_check(tool, arguments, True).violations


def test_every_operation_has_a_catalogue_entry():
    for tool, key in ((PhysAnalyzeTool(), "operation"), (PhysExtractTool(), "operation"),
                      (PhysPlotTool(), "operation"), (PhysCheckTool(), "kind")):
        assert set(operation_specs(tool)) == set(tool.input_schema["properties"][key]["enum"]), tool.name


def test_calls_that_work_pass_and_wrong_ones_are_refused():
    assert violations(PhysAnalyzeTool(), {"operation": "fit_file", "path": "d.csv",
                                          "args": {"x": "t", "y": 2, "model": "Exponential"}}) == []
    assert violations(PhysAnalyzeTool(), {"operation": "fit_file", "path": "d.csv", "args": {"model": "cubic"}})
    assert violations(PhysPlotTool(), {"operation": "diffraction", "args": {"wavelength_nm": 632.8}})  # slit width
    assert violations(PhysPlotTool(), {"operation": "function", "args": {"expression": "sin(x)", "x_max": 6}}) == []
    assert violations(PhysExtractTool(), {"operation": "datasets", "path": "a.h5", "args": {}})        # datasets
    assert violations(PhysCheckTool(), {"kind": "units", "args": {"value": 1, "from_unit": "eV",
                                                                  "to_unit": "J"}}) == []
    assert violations(PhysConstantTool(), {"names": "h"}) == []                    # one name becomes a list
