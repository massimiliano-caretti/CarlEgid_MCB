"""The architecture tools' schemas are their real contract under strict validation (catalogues: tool_specs.py)."""

from __future__ import annotations

from engine.domains.engineering.architecture.tools import ArchComputeTool, ArchExportTool, ArchPlotTool, ArchReadTool
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.operations import operation_specs


def violations(tool, arguments):
    return tool_argument_check(tool, arguments, True).violations


def test_every_operation_has_a_catalogue_entry():
    for tool, key in ((ArchComputeTool(), "operation"), (ArchPlotTool(), "operation"), (ArchReadTool(), "action"),
                      (ArchExportTool(), "action")):
        assert set(operation_specs(tool)) == set(tool.input_schema["properties"][key]["enum"]), tool.name


def test_flat_actions_name_their_required_arguments():
    read = ArchReadTool()
    assert violations(read, {"action": "seismic_site", "lat": 41.9, "lon": 12.5, "return_period": 475}) == []
    assert violations(read, {"action": "seismic_site", "lat": 41.9})          # lon and return_period missing
    assert violations(read, {"action": "gsi"})                                # path missing
    assert violations(read, {"action": "price_list", "path": "prices.xlsx", "search": "intonaco"}) == []
    export = ArchExportTool()
    assert violations(export, {"action": "dwg_to_dxf", "path": "a.dwg", "version": "ACAD2013"}) == []
    assert violations(export, {"action": "dxf_to_dwg", "path": "a.dxf", "version": "ACAD99"})   # not a version
    assert violations(ArchPlotTool(), {"operation": "spectrum", "args": {"periods": [0.1]}})   # set by the chart
