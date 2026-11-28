"""The vehicles tools' schemas are their real contract under strict validation (catalogues: tool_specs.py)."""

from __future__ import annotations

from engine.domains.engineering.vehicles.tools import VehicleCalcTool, VehicleGarageTool, VehicleObdTool
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.operations import operation_specs


def violations(tool, arguments):
    return tool_argument_check(tool, arguments, True).violations


def test_every_action_has_a_catalogue_entry():
    for tool, key in ((VehicleObdTool(), "action"), (VehicleGarageTool(), "action"), (VehicleCalcTool(), "operation")):
        assert set(operation_specs(tool)) == set(tool.input_schema["properties"][key]["enum"]), tool.name


def test_flat_actions_name_their_required_arguments():
    obd = VehicleObdTool()
    assert violations(obd, {"action": "ports"}) == []
    assert violations(obd, {"action": "scan"})                                   # the port is needed
    assert violations(obd, {"action": "clear", "port": "COM5"})                  # user_asked is needed
    assert violations(obd, {"action": "live", "port": "/dev/rfcomm0", "pids": ["rpm"], "seconds": 20}) == []
    garage = VehicleGarageTool()
    assert violations(garage, {"action": "add_vehicle", "info": {"name": "Panda", "fuel": "lpg", "km": 81000}}) == []
    assert violations(garage, {"action": "add_fuel", "vehicle": "Panda", "km": 81500})     # amount missing
    assert violations(garage, {"action": "list"}) == []
    calc = VehicleCalcTool()
    assert violations(calc, {"operation": "trip_cost", "args": {"distance_km": 300, "consumption_per_100": 6,
                                                                 "price": 1.8}}) == []
    assert violations(calc, {"operation": "tyre_compare", "args": {"reference": "205/55 R16"}})   # other missing
