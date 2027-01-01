"""The astronautics tools' schemas are their real contract under strict validation (catalogues: tool_specs.py)."""

from __future__ import annotations

from engine.domains.engineering.astronautics.tools import (
    SpaceComputeTool, SpaceGmatTool, SpaceOnlineTool, SpacePlotTool, SpaceReadTool, SpaceWriteTool)
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.operations import operation_specs


def violations(tool, arguments):
    return tool_argument_check(tool, arguments, True).violations


def test_every_operation_has_a_catalogue_entry():
    for tool, key in ((SpaceComputeTool(), "operation"), (SpacePlotTool(), "operation"), (SpaceWriteTool(), "format")):
        assert set(operation_specs(tool)) == set(tool.input_schema["properties"][key]["enum"]), tool.name


def test_calls_that_work_pass_and_wrong_ones_are_refused():
    compute = SpaceComputeTool()
    assert violations(compute, {"operation": "hohmann", "args": {"altitude_1": "400 km",
                                                                 "altitude_2": "35786 km"}}) == []
    assert violations(compute, {"operation": "hohmann", "args": {"r1": "7000 km", "r2": "42164 km"}})   # not keywords
    # orbit functions take **elements: any orbital element is accepted
    assert violations(compute, {"operation": "propagate", "args": {"altitude": "400 km", "i": 51.6,
                                                                   "duration": "90 min"}}) == []
    assert violations(SpacePlotTool(), {"operation": "ground_track", "args": {"tle": "1 ...\n2 ..."}}) == []
    assert violations(SpaceWriteTool(), {"format": "sysml", "args": {"package": "P"}}) == []
    assert violations(SpaceWriteTool(), {"format": "eng", "args": {"designation": "X"}})     # missing fields
    assert violations(SpaceOnlineTool(), {"action": "tle", "satellite": 25544}) == []
    assert violations(SpaceOnlineTool(), {"action": "orbit"})                                # not an action
    assert violations(SpaceReadTool(), {"path": "a.tle"}) == []
    assert violations(SpaceGmatTool(), {"path": "m.script"}) == []
