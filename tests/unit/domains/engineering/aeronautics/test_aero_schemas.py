"""The aeronautics tools' schemas are their real contract under strict validation (catalogues: tool_specs.py)."""

from __future__ import annotations

from engine.domains.engineering.aeronautics.tools import (
    AeroComputeTool, AeroFileTool, AeroMetarTool, AeroPlotTool, AeroRunTool, AeroWriteTool)
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.operations import operation_specs


def violations(tool, arguments):
    return tool_argument_check(tool, arguments, True).violations


def test_every_operation_has_a_catalogue_entry():
    for tool, key in ((AeroComputeTool(), "operation"), (AeroPlotTool(), "kind"), (AeroWriteTool(), "kind"),
                      (AeroRunTool(), "program")):
        assert set(operation_specs(tool)) == set(tool.input_schema["properties"][key]["enum"]), tool.name


def test_calls_that_work_pass_and_wrong_ones_are_refused():
    compute = AeroComputeTool()
    assert violations(compute, {"operation": "isa", "args": {"altitude": "3000 ft"}}) == []
    assert violations(compute, {"operation": "isa", "args": {"height": "3000 ft"}})          # not a keyword
    assert violations(AeroWriteTool(), {"kind": "airfoil_dat", "args": {"naca": "2412", "filename": "a"}}) == []
    assert violations(AeroWriteTool(), {"kind": "csv", "path": "f.ulg", "args": {}})          # topic required
    assert violations(AeroPlotTool(), {"kind": "lift_distribution", "args": {"method": "vlm", "span": "10 m",
                                                                            "chordwise": 6}}) == []
    assert violations(AeroRunTool(), {"program": "xfoil", "args": {"naca": "0012", "reynolds": 500000}}) == []
    assert violations(AeroFileTool(), {"path": "a.ulg", "args": {"topic": "vehicle_gps_position"}}) == []
    assert violations(AeroMetarTool(), {"stations": ["LIRF"], "kind": "TAF"}) == []
    assert violations(AeroMetarTool(), {"stations": ["LIRF"] * 21})                          # at most 20 stations
