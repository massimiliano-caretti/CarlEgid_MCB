"""The electronics tools' schemas are their real contract under strict validation (catalogues: tools/tool_specs.py)."""

from __future__ import annotations

from engine.domains.engineering.electronics import calc
from engine.domains.engineering.electronics.tools import (
    AGENT_TOOLS,
    VALUE_ACTIONS,
    ElecBenchTool,
    ElecBuildTool,
    ElecComputeTool,
    ElecInspectTool,
    ElecInstrumentTool,
    ElecPackagesTool,
    ElecPcbTool,
    ElecReviewTool,
    ElecSerialTool,
    ElecUploadTool,
)
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.operations import operation_keys, operation_specs


def violations(tool, arguments):
    return tool_argument_check(tool, arguments, True).violations


def test_every_action_has_a_catalogue_entry():
    for cls in AGENT_TOOLS:
        tool = cls()
        specs = operation_specs(tool)
        if not specs:
            continue
        key, _ = operation_keys(tool)
        assert set(specs) == set(tool.input_schema["properties"][key]["enum"]), tool.name
    assert set(operation_specs(ElecComputeTool())) == {*calc.ACTIONS, *VALUE_ACTIONS}


def test_compute_inputs_follow_the_action():
    tool = ElecComputeTool()
    assert violations(tool, {"action": "led_resistor", "inputs": {"supply": 5, "vf": "2.1", "current_ma": 15}}) == []
    assert violations(tool, {"action": "divider", "inputs": {"vin": "12V", "r1": "10k", "r2": "4k7"}}) == []
    assert violations(tool, {"action": "nearest", "inputs": {"value": 4600, "series": "e12", "mode": "up"}}) == []
    assert violations(tool, {"action": "color_code", "inputs": {"bands": "brown black red gold"}}) == []
    assert violations(tool, {"action": "capacitor_code", "inputs": {"code": 104}}) == []
    assert violations(tool, {"action": "ohm", "voltage": 5, "current": 0.02}) == []     # top-level inputs
    assert violations(tool, {"action": "led_resistor", "inputs": {"vf": 2}})          # supply missing
    assert violations(tool, {"action": "nearest", "inputs": {"value": 1, "series": "E3"}})
    assert violations(tool, {"action": "resistor", "inputs": {}})                        # not an action


def test_flat_actions_name_their_required_arguments():
    assert violations(ElecSerialTool(), {"action": "ports"}) == []
    assert violations(ElecSerialTool(), {"action": "read", "port": "/dev/ttyACM0", "seconds": 3}) == []
    assert violations(ElecSerialTool(), {"action": "send", "port": "/dev/ttyACM0", "text": "LED ON"})  # user_asked
    assert violations(ElecPackagesTool(), {"action": "list", "what": "lib"}) == []
    assert violations(ElecPackagesTool(), {"action": "install", "what": "core", "user_asked": True})    # spec
    assert violations(ElecUploadTool(), {"action": "esp_flash", "port": "COM3", "user_asked": True,
                                         "path": "fw.bin", "address": "0x1000", "chip": "ESP32"}) == []
    assert violations(ElecUploadTool(), {"action": "esp_flash", "port": "COM3", "user_asked": True,
                                         "path": "fw.bin", "chip": "esp99"})
    assert violations(ElecUploadTool(), {"action": "bootloader", "port": "COM3", "user_asked": True})  # programmer
    assert violations(ElecInstrumentTool(), {"action": "scpi", "resource": "USB0::1::INSTR",
                                             "commands": ["identify"], "user_asked": True}) == []
    assert violations(ElecInstrumentTool(), {"action": "capture", "user_asked": True})                  # driver
    assert violations(ElecBuildTool(), {"action": "simulate", "path": "b.hex", "board": "uno", "seconds": 120}) == []
    assert violations(ElecPcbTool(), {"action": "enclosure", "width_mm": 60, "depth_mm": 40}) == []
    assert violations(ElecPcbTool(), {"action": "drc"})                                                  # path
    assert violations(ElecPcbTool(), {"action": "render", "path": "b.kicad_pcb", "side": "under"})


def test_object_arguments_are_declared():
    assert violations(ElecBenchTool(), {"action": "missing", "bom": [{"part": "resistor", "value": "4k7",
                                                                       "quantity": 2}]}) == []
    assert violations(ElecBenchTool(), {"action": "add_entry", "project": "clock", "kind": "measurement",
                                        "value": 3.28, "unit": "V"}) == []
    assert violations(ElecBenchTool(), {"action": "add_entry", "project": "clock", "kind": "diary"})
    assert violations(ElecReviewTool(), {"path": "a.kicad_sch", "loads_ma": {"U1": 45, "D1": "10"},
                                         "supplies_ma": {"+5V": 500}}) == []
    assert violations(ElecInspectTool(), {"path": "c.vcd", "decode": "spi", "channels": {"sck": "D0", "mosi": "D1"},
                                          "mode": 3}) == []
    assert violations(ElecInspectTool(), {"path": "c.vcd", "decode": "can"})


def test_hardware_hints():
    upload = ElecUploadTool().definition().annotations
    assert upload.destructive_hint is True and upload.open_world_hint is True
    assert ElecComputeTool().definition().annotations.open_world_hint is False
    assert ElecInspectTool().definition().annotations.read_only_hint is False      # writes the capture chart


def test_values_the_code_falls_back_on_pass():
    compute = ElecComputeTool()
    assert violations(compute, {"action": "nearest", "inputs": {"value": 4600, "series": "", "mode": "closest"}}) == []
    assert violations(compute, {"action": "opamp", "inputs": {"kind": "", "rf": "10k", "rin": "1k"}}) == []
    assert violations(compute, {"action": "transistor_switch", "inputs": {"kind": "bjt", "load_current": 0.1,
                                                                          "drive_voltage": 5}}) == []
    assert violations(compute, {"action": "series_parallel", "inputs": {"component": "led", "values": [1, 2]}}) == []
    assert violations(compute, {"action": "color_code", "inputs": {"ohms": 470, "band_count": 0}}) == []
    assert violations(compute, {"action": "opamp", "inputs": {"kind": "comparator"}})          # refused by the code
    assert violations(compute, {"action": "series_parallel", "inputs": {"values": [1]}})       # refused by the code
    assert violations(ElecUploadTool(), {"action": "esp_flash", "port": "COM3", "user_asked": True, "path": "fw.bin",
                                         "address": "", "chip": ""}) == []
    assert violations(ElecUploadTool(), {"action": "esp_flash", "port": "COM3", "user_asked": True, "path": "fw.bin",
                                         "address": "4096"})                                    # refused by the code
    assert violations(ElecInstrumentTool(), {"action": "capture", "driver": "fx2lafw", "user_asked": True,
                                             "samplerate": "", "samples": 0}) == []
    assert violations(ElecPcbTool(), {"action": "render", "path": "b.kicad_pcb", "side": ""}) == []
    assert violations(ElecInspectTool(), {"path": "c.vcd", "decode": ""}) == []
    assert violations(ElecBenchTool(), {"action": "add_entry", "project": "clock", "kind": ""}) == []
