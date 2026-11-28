"""The naval tools' schemas are their real contract under strict validation (operation catalogues: tool_specs.py)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.domains.engineering.naval.tools import (
    NavalComputeTool, NavalFilesTool, NavalHullSpeedTool, NavalPlotTool, NavalTrialTool)
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.operations import operation_specs

BOX = {"type": "box", "length": "10 m", "beam": "3 m", "depth": "1.5 m"}


def violations(tool, arguments):
    return tool_argument_check(tool, arguments, True).violations


def test_every_operation_has_a_catalogue_entry():
    compute = operation_specs(NavalComputeTool())
    assert set(NavalComputeTool.input_schema["properties"]["operation"]["enum"]) == set(compute)
    assert set(operation_specs(NavalPlotTool())) == set(NavalPlotTool.input_schema["properties"]["operation"]["enum"])
    assert set(operation_specs(NavalFilesTool())) == {"lines", "offsets", "plates"}


def test_calls_that_work_pass_and_wrong_ones_are_refused():
    tool = NavalComputeTool()
    assert violations(tool, {"operation": "hydrostatics", "args": {"hull": BOX, "draft": "0.6 m"}}) == []
    assert violations(tool, {"operation": "hydrostatics", "args": {"hull": BOX}})          # draft required
    assert violations(tool, {"operation": "gz", "args": {"hull": BOX, "displacement": "12 t", "lcg": 5,
                                                         "kg": "1 m", "max_angle": 60}}) == []
    assert violations(tool, {"operation": "crouch", "args": {"displacement": "2 t", "power": "150 kW"}}) == []
    assert violations(tool, {"operation": "crouch", "args": {"displacement": "2 t", "hp": 200}})   # not a keyword
    assert violations(tool, {"operation": "holtrop", "args": {"length": "100 m", "beam": "15 m", "draft": "5 m",
                                                              "volume": "4000 m3", "speed": ["10 kn", "12 kn"]}}) == []
    assert violations(NavalFilesTool(), {"operation": "plates", "args": {
        "parts": [{"name": "p", "outline": [[0, 0], [1, 0], [1, 1]]}], "sheet_width": "2.44 m",
        "sheet_height": "1.22 m"}}) == []
    assert violations(NavalPlotTool(), {"operation": "xy", "args": {"series": [{"x": [1, 2], "y": [3, 4]}]}}) == []
    assert violations(NavalHullSpeedTool(), {"lwl": 8.5}) == []
    assert violations(NavalTrialTool(), {"path": "trial.nmea"}) == []


def test_catalogue_operation_answers_with_the_arguments():
    tool = NavalComputeTool()
    context = SimpleNamespace()
    answer = asyncio.run(tool.run({"operation": "catalogue", "args": {"operation": "hydrostatics"}}, context))
    assert answer.ok and '"draft"' in answer.output and "hydrostatics" in answer.output
    listing = asyncio.run(tool.run({"operation": "catalogue"}, context))
    assert "- holtrop: Resistance of a displacement ship" in listing.output
