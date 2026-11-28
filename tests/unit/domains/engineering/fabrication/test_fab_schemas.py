"""The fabrication tools' schemas are their real contract under strict validation (catalogues per action)."""

from __future__ import annotations

from engine.domains.engineering.fabrication.tools import (
    FabCamTool,
    FabComputeTool,
    FabGcodeEditTool,
    FabGcodeTool,
    FabMachineControlTool,
    FabMachineTool,
    FabModelTool,
    FabSliceTool,
    FabWorkshopTool,
)
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.operations import operation_help, operation_keys, operation_specs


def violations(tool, arguments):
    return tool_argument_check(tool, arguments, True).violations


def test_every_operation_has_a_catalogue_entry():
    for tool in (FabComputeTool(), FabCamTool(), FabGcodeEditTool(), FabModelTool(), FabWorkshopTool(),
                 FabMachineTool(), FabMachineControlTool()):
        key, _ = operation_keys(tool)
        assert set(operation_specs(tool)) == set(tool.input_schema["properties"][key]["enum"]), tool.name


def test_compute_actions_name_their_required_arguments():
    tool = FabComputeTool()
    assert violations(tool, {"action": "feeds_speeds", "material": "MDF", "tool_diameter": 3.175, "flutes": 2}) == []
    assert violations(tool, {"action": "feeds_speeds"})                                  # material missing
    assert violations(tool, {"action": "esteps", "current": 93, "measured_mm": 97}) == []   # requested_mm 100
    assert violations(tool, {"action": "esteps", "current": 93})                          # measured_mm missing
    assert violations(tool, {"action": "print_cost", "length_mm": 12000, "hours": 2.5, "price_per_kg": 20}) == []
    assert violations(tool, {"action": "tower", "start": 230, "step": -5, "count": 6, "band_height_mm": 5}) == []
    assert violations(tool, {"action": "tower", "start": 230, "step": -5, "count": 0, "band_height_mm": 5})
    assert violations(tool, {"action": "split_plan", "size_mm": [400, 300]})               # x, y, z needed
    assert violations(tool, {"action": "fit", "diameter_mm": 8, "fit": "slide"}) == []
    assert violations(tool, {"action": "materials"}) == []
    help_text = operation_help(tool, "esteps")
    assert '"requested_mm"' in help_text and '"default":100.0' in help_text


def test_defaulted_discriminators_are_optional():
    assert violations(FabWorkshopTool(), {}) == []                                       # action list
    assert violations(FabModelTool(), {"path": "part.stl"}) == []                        # action check
    assert violations(FabMachineTool(), {"machine": "Voron"}) == []                      # action status


def test_workshop_shapes():
    tool = FabWorkshopTool()
    machine = {"name": "Ender 3", "kind": "fdm", "size_mm": [220, 220, 250], "controller": "octoprint",
               "address": "http://192.168.1.20"}
    assert violations(tool, {"action": "set_machine", "machine": machine}) == []
    assert violations(tool, {"action": "set_machine", "machine": {"name": "Ender 3"}})     # kind missing
    assert violations(tool, {"action": "set_machine"})                                    # machine missing
    assert violations(tool, {"action": "due", "machine_hours": {"Ender 3": 812}}) == []
    assert violations(tool, {"action": "add_tool", "tool": {"number": 3, "diameter_mm": 6}}) == []
    assert violations(tool, {"action": "add_tool", "tool": {"number": 3}})                 # diameter missing
    assert violations(tool, {"action": "remove_tool", "name": 3}) == []
    assert violations(tool, {"action": "use_stock", "name": "black PLA"})                 # amount missing


def test_cam_gcode_edit_and_machine_control_contracts():
    cam = FabCamTool()
    assert violations(cam, {"path": "a.dxf", "operation": "pocket", "material": "MDF", "tool_diameter": 3}) == []
    assert violations(cam, {"path": "a.svg", "operation": "laser", "laser_power": 0.6, "passes": 2}) == []
    assert violations(cam, {"path": "a.svg", "operation": "laser", "laser_power": 80}) == []   # clamped to 1
    edit = FabGcodeEditTool()
    tower = {"path": "a.gcode", "start": 230, "step": -5, "count": 6, "band_height_mm": 5}
    assert violations(edit, {**tower, "tower": "temperature"}) == []
    assert violations(edit, {**tower, "tower": "custom"})                                 # template missing
    assert violations(edit, {**tower, "tower": "custom", "template": "M104 S{value}"}) == []
    control = FabMachineControlTool()
    assert violations(control, {"machine": "Voron", "action": "pause", "user_asked": True}) == []
    assert violations(control, {"machine": "Voron", "action": "print_file", "user_asked": True})   # path missing
    assert violations(FabGcodeTool(), {"path": "a.gcode", "price_per_kg": 20, "price_kwh": 0.3}) == []
    assert violations(FabSliceTool(), {"path": "a.stl", "infill": 20, "supports": True}) == []


def test_annotations_state_what_the_code_does():
    def hints(tool):
        return tool.definition().to_mcp()["annotations"]

    assert hints(FabComputeTool())["readOnlyHint"] is True
    assert hints(FabMachineControlTool())["destructiveHint"] is True
    assert hints(FabMachineControlTool())["openWorldHint"] is True
    assert hints(FabMachineTool())["openWorldHint"] is True
    assert hints(FabGcodeTool())["readOnlyHint"] is False                                 # writes a picture


def test_values_the_code_clamps_or_replaces_pass():
    """Clamped / fallback values are accepted (the code handles them); real refusals stay refused."""
    cam = FabCamTool()
    assert violations(cam, {"path": "a.dxf", "operation": "pocket", "material": "MDF", "post": "klipper"}) == []
    assert violations(cam, {"path": "a.dxf", "operation": "pocket", "material": "MDF", "side": "left"}) == []
    assert violations(cam, {"path": "a.dxf", "operation": "profile", "material": "MDF", "side": "left"})
    compute = FabComputeTool()
    assert violations(compute, {"action": "feeds_speeds", "material": "MDF", "flutes": 0}) == []      # 0 -> 2
    assert violations(compute, {"action": "laser_settings", "material": "MDF", "power_w": 10,
                                "operation": "mark"}) == []                                           # -> cut
    assert violations(compute, {"action": "print_cost", "kind": "sla", "volume_ml": 20}) == []        # -> fdm
    assert violations(compute, {"action": "split_plan", "size_mm": [400, 300, 200, 1]}) == []
    assert violations(compute, {"action": "split_plan", "size_mm": [400, 300], "technology": "sla"})
    assert violations(compute, {"action": "split_plan", "size_mm": [400, 300, 200], "technology": "sla"}) == []
    assert violations(compute, {"action": "fit", "diameter_mm": 8, "technology": "sla"})               # KeyError
    assert violations(FabGcodeTool(), {"path": "a.nc", "machine_size_mm": [300, 300, 80, 0]}) == []
    assert violations(FabModelTool(), {"path": "a.stl", "action": "orient", "technology": "sla"}) == []
