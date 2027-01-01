"""Values the engineering / physics tools clamp, default or ignore must pass strict validation (coordinator rule:
the schema states the clamp / fallback, it never refuses what run() accepts)."""

from __future__ import annotations

import pytest

from engine.tools.framework.arguments import tool_argument_check

SERIES = [{"x": [1, 2], "y": [3, 4], "style": "dashed"}]          # unknown style: drawn as a line


def _tool(module: str, name: str):
    import importlib

    return getattr(importlib.import_module(module), name)()


CASES = [
    ("engine.domains.engineering.aeronautics.tools", "AeroMetarTool", {"stations": ["LIRF"], "hours": 100,
                                                                       "kind": "speci"}),
    ("engine.domains.engineering.aeronautics.tools", "AeroMetarTool", {"stations": ["LIRF"], "hours": 0}),
    ("engine.domains.engineering.aeronautics.tools", "AeroPlotTool", {"kind": "lift_distribution",
                                                                      "args": {"method": "panel"}}),
    ("engine.domains.engineering.aeronautics.tools", "AeroPlotTool", {"kind": "xy", "args": {"series": SERIES}}),
    ("engine.domains.engineering.aeronautics.tools", "AeroWriteTool", {"kind": "airfoil_dat",
                                                                       "args": {"naca": "2412", "format": "x"}}),
    ("engine.domains.engineering.aeronautics.tools", "AeroWriteTool", {"kind": "mission", "args": {
        "waypoints": [[45, 9]], "format": "qgc"}}),
    ("engine.domains.engineering.aeronautics.tools", "AeroFileTool", {"path": "a.csv", "args": {"kind": "table"}}),
    ("engine.domains.engineering.astronautics.tools", "SpaceOnlineTool", {"action": "launches", "limit": 500}),
    ("engine.domains.engineering.astronautics.tools", "SpaceReadTool", {"path": "a.tle", "kind": "3le"}),
    ("engine.domains.engineering.astronautics.tools", "SpacePlotTool", {"operation": "xy", "args": {"series": SERIES}}),
    ("engine.domains.engineering.naval.tools", "NavalPlotTool", {"operation": "resistance", "args": {"method": "x"}}),
    ("engine.domains.engineering.naval.tools", "NavalFilesTool", {"operation": "plates", "args": {
        "panels": [{"edge_a": [[0, 0, 0], [1, 0, 0]], "edge_b": [[0, 1, 0], [1, 1, 0]], "pairing": "x"}],
        "sheet_width": 2, "sheet_height": 1}}),
    ("engine.domains.engineering.mechanics.tools", "MechDrawingTool", {"orientation": "upright", "views": [
        {"origin": [10, 10, 0]}], "dimensions": [{"type": "linear", "from": [0, 0], "to": [1, 0],
                                                  "orientation": "slanted"}]}),
    ("engine.domains.engineering.electrical.tools", "ElecFileTool", {"operation": "meter", "path": "m.csv",
                                                                     "args": {"timestamps": "middle"}}),
    ("engine.domains.engineering.vehicles.tools", "VehicleCalcTool", {"operation": "consumption", "args": {
        "distance_km": 100, "fuel": 6, "unit": "gal"}}),
    ("engine.domains.engineering.vehicles.tools", "VehicleGarageTool", {"action": "add_fuel", "vehicle": "Panda",
                                                                        "km": 1, "amount": 2, "unit": "gal"}),
    ("engine.domains.science.physics.tools", "PhysPlotTool", {"operation": "function", "args": {
        "expression": "x", "points": 5}}),
    ("engine.domains.science.physics.tools", "PhysAnalyzeTool", {"operation": "fringes", "path": "f.png",
                                                                 "args": {"direction": "diagonal"}}),
    ("engine.domains.science.physics.tools", "PhysExtractTool", {"operation": "video_track", "path": "v.mp4",
                                                                 "args": {"method": "edge"}}),
]


@pytest.mark.parametrize("module,name,arguments", CASES)
def test_clamped_or_defaulted_values_pass(module, name, arguments):
    assert tool_argument_check(_tool(module, name), arguments, True).violations == []
