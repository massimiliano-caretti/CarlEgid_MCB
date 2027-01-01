"""The robotics tools' schemas are their real contract under strict validation (catalogues: tool_specs.py)."""

from __future__ import annotations

from engine.domains.engineering.robotics.tools import (
    RobotComputeTool, RobotFilesTool, RobotPlotTool, RobotProgramTool, RobotRosTool)
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.operations import operation_specs


def violations(tool, arguments):
    return tool_argument_check(tool, arguments, True).violations


def test_every_operation_has_a_catalogue_entry():
    for tool, key in ((RobotComputeTool(), "operation"), (RobotPlotTool(), "operation"), (RobotProgramTool(), "kind")):
        assert set(operation_specs(tool)) == set(tool.input_schema["properties"][key]["enum"]), tool.name


def test_calls_that_work_pass_and_wrong_ones_are_refused():
    compute = RobotComputeTool()
    assert violations(compute, {"operation": "astar", "args": {"map": "maps/room.yaml", "start": [0, 0],
                                                               "goal": [3, 4]}}) == []      # map stands in for grid
    assert violations(compute, {"operation": "astar", "args": {"grid": ["..", ".."], "start": [0, 0],
                                                               "goal": [1, 1]}}) == []
    assert violations(compute, {"operation": "astar", "args": {"grid": ["..", ".."], "start": [0, 0]}})   # goal
    assert violations(compute, {"operation": "catalogue", "args": {"operation": "lqr"}}) == []
    program = RobotProgramTool()
    assert violations(program, {"kind": "urscript", "args": {"waypoints": [{"position": [0.3, 0, 0.2]}]}}) == []
    assert violations(program, {"kind": "urscript", "args": {"waypoints": [], "speed_limit": 9}})   # set by CarlEgid
    assert violations(RobotRosTool(), {"args": ["topic", "list"]}) == []
    assert violations(RobotFilesTool(), {"path": "robot.urdf", "joints": {"shoulder": 0.5}}) == []
