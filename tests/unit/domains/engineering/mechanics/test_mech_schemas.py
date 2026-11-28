"""The mechanics tools' schemas are their real contract under strict validation."""

from __future__ import annotations

from engine.domains.engineering.mechanics.tools import MechComputeTool, MechDrawingTool, MechFitTool, MechPlotTool
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.operations import operation_specs


def violations(tool, arguments):
    return tool_argument_check(tool, arguments, True).violations


def test_every_chart_has_a_catalogue_entry():
    assert set(operation_specs(MechPlotTool())) == set(MechPlotTool.input_schema["properties"]["operation"]["enum"])
    assert set(operation_specs(MechComputeTool())) == set(MechComputeTool.input_schema["properties"]["operation"]
                                                          ["enum"])


def test_calls_that_work_pass_and_wrong_ones_are_refused():
    assert violations(MechFitTool(), {"fit": "H7/g6", "size": 25}) == []
    assert violations(MechFitTool(), {"fit": "H7/g6", "size": "25 mm"}) == []         # the code reads a unit too
    assert violations(MechPlotTool(), {"operation": "weibull", "args": {"times": [10, 20, 30]}}) == []
    drawing = {"views": [{"name": "front", "origin": [100, 100], "scale": "1:2",
                          "entities": [{"type": "rectangle", "corner": [0, 0], "size": [80, 40]}]}],
               "dimensions": [{"view": "front", "type": "linear", "from": [0, 0], "to": [80, 0], "offset": -8}],
               "title": {"title": "Plate", "material": "S235JR"}}
    assert violations(MechDrawingTool(), drawing) == []
    assert violations(MechDrawingTool(), {"views": [], "dimensions": [{"type": "angular"}]})   # not a kind
