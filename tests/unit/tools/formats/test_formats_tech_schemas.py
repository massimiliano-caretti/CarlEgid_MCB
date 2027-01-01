"""
Input schemas of the technical file-format tools (geodata, CAD / electronics, medical imaging, whole-slide images:
engine/tools/formats) as the real contract under strict validation: the calls the descriptions teach pass, values
run() clamps, maps or ignores pass (TM-5), what run() refuses is refused naming the field, and the description lint
is clean. Two writers run on the shapes the trimmed schemas no longer pin down (temporary folders, offline).
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from engine.tools.formats.cad import CreateDxfTool, CreateKicadSchematicTool, EditKicadTool
from engine.tools.formats.fritzing import CreateFritzingTool, EditFritzingTool
from engine.tools.formats.geodata import ConvertGeoFileTool, CreateGeoFileTool
from engine.tools.formats.medical_imaging import AnonymizeDicomTool, MedicalImageTool
from engine.tools.formats.scientific_files import ReadSlideTool
from engine.tools.framework.arguments import check_arguments
from tests.unit.tools.framework.test_tool_descriptions import _catalogue_args, findings_of

TOOLS = (CreateGeoFileTool, ConvertGeoFileTool, EditKicadTool, CreateKicadSchematicTool, CreateDxfTool,
         EditFritzingTool, CreateFritzingTool, MedicalImageTool, AnonymizeDicomTool, ReadSlideTool)


def violations(tool, arguments) -> list[str]:
    return check_arguments(arguments, tool.definition().input_schema, strict=True, tool=tool).violations


DXF_ENTITIES = [
    {"type": "line", "start": [0, 0], "end": [10, 0], "layer": "CUT"},
    {"type": "polyline", "points": [[0, 0], [10, 0], [10, 10]], "closed": True, "bulges": [0, 0.4, 0]},
    {"type": "rectangle", "corner": [0, 0], "size": [20, 10]},
    {"type": "rectangle", "corner": [0, 0], "to": [5, 5]},
    {"type": "circle", "center": [5, 5], "radius": 2},
    {"type": "arc", "center": [5, 5], "radius": 3, "start_angle": 0, "end_angle": 90},
    {"type": "text", "at": [1, 1], "height": 3, "text": "Part A", "rotation": 90, "layer": "ENGRAVE"},
]


# ---------------------------------------------------------------------------
# Calls the descriptions teach (and the code accepts) pass
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("tool_class, arguments", [
    (CreateGeoFileTool, {"data": {"name": "Loop", "tracks": [{"name": "Loop", "points": [[45, 9, 100], [45.01, 9]]}],
                                  "waypoints": [{"name": "Bar", "lat": 45.01, "lon": 9.001}]},
                         "formats": ["gpx", "geojson", "shp"], "filename": "loop"}),
    (CreateGeoFileTool, {"data": {"tracks": [{"kind": "route", "points": [{"lat": 45, "lon": 9, "time":
                                                                            "2026-10-01T10:00:00Z"}, [45.1, 9.1]]}],
                                  "lines": [[[45, 9], [45.1, 9.2]]],
                                  "polygons": [{"name": "Field", "points": [[45, 9], [45.1, 9], [45.1, 9.1]]}]}}),
    (CreateGeoFileTool, {"data": {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [9, 45]}, "properties": {}}]},
        "formats": "kml, kmz"}),
    (ConvertGeoFileTool, {"path": "ride.fit", "formats": "geojson, gpx"}),
    (ConvertGeoFileTool, {"path": "places.kml"}),
    (EditKicadTool, {"path": "board.kicad_sch", "operations": [
        {"op": "set_property", "ref": "R1", "name": "Value", "value": "1k"},
        {"op": "set_value", "ref": "R2", "value": "10k"},
        {"op": "rename", "ref": "R1", "to": "R10"},
        {"op": "move", "ref": "R10", "by": [2.54, 0]},
        {"op": "move", "ref": "C1", "to": [100, 50]},
        {"op": "remove", "ref": "TP1"}], "export": ["bom_csv"], "filename": "fixed"}),
    (EditKicadTool, {"path": "board.kicad_pcb", "export": "netlist_txt, netlist_json"}),
    (CreateKicadSchematicTool, {"components": [
        {"ref": "R1", "symbol": "Device:R", "value": "330", "footprint": "Resistor_SMD:R_0603_1608Metric"},
        {"ref": "D1", "symbol": "Device:LED", "unit": 1, "at": [50, 20], "properties": {"MPN": "LTST-C191"}}],
        "nets": {"VCC": ["R1.1"], "GND": ["D1.2"]}, "connections": [["R1.2", "D1.1"]], "title": "LED",
        "symbol_libraries": ["lib/my.kicad_sym"], "export": "bom_csv"}),
    (CreateKicadSchematicTool, {"components": [{"ref": "R1", "symbol": "Device:R"}],
                                "nets": [{"name": "VCC", "pins": ["R1.1"]}], "template": "base.kicad_sch"}),
    (CreateDxfTool, {"entities": DXF_ENTITIES, "layers": {"CUT": {"color": 1}, "ENGRAVE": 5}, "units": "mm",
                     "version": "R2000", "check_layers": ["CUT"], "require_closed": True, "tolerance": 0.01,
                     "filename": "panel"}),
    (EditFritzingTool, {"path": "led.fzz", "operations": [
        {"op": "set_property", "part": "R1", "name": "resistance", "value": "1kΩ"},
        {"op": "set_title", "part": "R1", "title": "R_led"},
        {"op": "connect", "from": "R1.connector1", "to": "LED1.anode", "view": "breadboard"},
        {"op": "connect", "from": {"part": "R1", "connector": "connector0"}, "to": "GND.pin", "direct": True},
        {"op": "disconnect", "from": "R1.connector1", "to": "LED1.anode", "view": "schematic"},
        {"op": "remove_wire", "wire": "Wire3"},
        {"type": "add_note", "text": "check polarity"}], "export": ["netlist_json"]}),
    (CreateFritzingTool, {"parts": [{"ref": "R1", "from": "R1", "properties": {"resistance": "330Ω"}},
                                    {"title": "LED1", "module": "5mmColorLEDModuleID"}],
                          "connections": [["R1.connector1", "LED1.anode"], {"from": "R1.connector0", "to": "LED1.cathode"}],
                          "notes": ["first try"], "template": "base.fzz", "part_files": ["my.fzpz"], "title": "Blink"}),
    (MedicalImageTool, {"path": "ct_series"}),
    (MedicalImageTool, {"path": "ct_series", "action": "slices", "plane": "all", "slices": [1, 40], "window": "lung"}),
    (MedicalImageTool, {"path": "ct.nii.gz", "action": "slices", "center": 40, "width": 400, "series": "2"}),
    (MedicalImageTool, {"path": "echo.dcm", "action": "cine", "formats": ["gif"], "show_identifiers": False}),
    (AnonymizeDicomTool, {"path": "exam", "keep_dates": True, "keep_patient_characteristics": True,
                          "mask_regions": [{"x": 0, "y": 0, "width": 300, "height": 40}, [10, 10, 50, 20]],
                          "dicomdir": True, "name": "shared"}),
    (ReadSlideTool, {"path": "case.svs"}),
    (ReadSlideTool, {"path": "case.svs", "associated_images": ["label", "macro"], "show_identifiers": True}),
])
def test_calls_the_tools_accept_pass_the_strict_check(tool_class, arguments):
    assert violations(tool_class(), arguments) == []


# ---------------------------------------------------------------------------
# TM-5: values run() clamps, maps or ignores are not refused by the schema
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("tool_class, arguments", [
    (CreateGeoFileTool, {"data": {"waypoints": [[45, 9]]}, "formats": "GPX, .geojson, Shapefile, google earth"}),
    (ConvertGeoFileTool, {"path": "a.gpx", "formats": ["json", "esri"]}),
    (CreateDxfTool, {"entities": [{"type": "LINE", "start": [0, 0], "end": [1, 1]}], "units": "millimetres",
                     "version": "r12", "layers": {"CUT": {"color": 999}, "X": 0}, "tolerance": -1}),
    (CreateDxfTool, {"entities": [{"type": "circle", "center": [0, 0], "radius": 1}], "units": "microns"}),
    (EditKicadTool, {"path": "a.kicad_sch", "export": "BOM_CSV"}),
    (MedicalImageTool, {"path": "ct", "action": "slices", "plane": "Coronal", "count": 0}),
    (MedicalImageTool, {"path": "ct", "action": "slices", "count": 99}),
    (MedicalImageTool, {"path": "echo.dcm", "action": "cine", "formats": ["gif", "webm"]}),
    (MedicalImageTool, {"path": "ct", "window": "no_such_preset"}),
    (ReadSlideTool, {"path": "case.svs", "associated_images": "label, macro, thumbnail, a, b"}),
])
def test_values_the_code_clamps_maps_or_ignores_pass(tool_class, arguments):
    assert violations(tool_class(), arguments) == []


# ---------------------------------------------------------------------------
# What the code cannot run is refused, naming the field
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("tool_class, arguments, field", [
    (CreateGeoFileTool, {"formats": ["gpx"]}, "data"),
    (CreateGeoFileTool, {"data": 5}, "data"),
    (ConvertGeoFileTool, {"formats": ["gpx"]}, "path"),
    (EditKicadTool, {"operations": [{"op": "remove", "ref": "R1"}]}, "path"),
    (EditKicadTool, {"path": "a.kicad_sch", "operations": [{"op": "swap", "ref": "R1"}]}, "op"),
    (EditKicadTool, {"path": "a.kicad_sch", "operations": [{"ref": "R1"}]}, "op"),
    (EditKicadTool, {"path": "a.kicad_sch", "operations": "remove R1"}, "operations"),
    (CreateKicadSchematicTool, {"nets": {"VCC": ["R1.1"]}}, "components"),
    (CreateKicadSchematicTool, {"components": [{"symbol": "Device:R"}]}, "ref"),
    (CreateDxfTool, {"layers": {"CUT": 1}}, "entities"),
    (CreateDxfTool, {"entities": [{"type": "spline", "points": [[0, 0], [1, 1]]}]}, "type"),
    (CreateDxfTool, {"entities": [{"start": [0, 0], "end": [1, 1]}]}, "type"),
    (CreateDxfTool, {"entities": [{"type": "line"}], "version": "R14"}, "version"),
    (EditFritzingTool, {"path": "a.fzz", "operations": [{"op": "rotate", "part": "R1"}]}, "op"),
    (EditFritzingTool, {"operations": []}, "path"),
    (CreateFritzingTool, {"connections": [["R1.connector0", "LED1.anode"]]}, "parts"),
    (MedicalImageTool, {"path": "ct", "action": "rotate"}, "action"),
    (MedicalImageTool, {"path": "ct", "action": "slices", "plane": "oblique"}, "plane"),
    (MedicalImageTool, {"action": "describe"}, "path"),
    (AnonymizeDicomTool, {"keep_dates": True}, "path"),
    (AnonymizeDicomTool, {"path": "exam", "mask_regions": "top banner"}, "mask_regions"),
    (ReadSlideTool, {"show_identifiers": True}, "path"),
])
def test_calls_the_tools_cannot_run_are_refused(tool_class, arguments, field):
    found = violations(tool_class(), arguments)
    assert found and any(field in line for line in found), found


@pytest.mark.parametrize("tool_class", TOOLS)
def test_the_descriptions_and_schemas_are_lint_clean(tool_class):
    tool = tool_class()
    assert findings_of(tool.definition(), _catalogue_args(tool)) == set()


def test_medical_image_catalogue_keeps_the_detail_the_prompt_leaves_out():
    from engine.tools.formats.medical_imaging_schemas import CT_PRESETS, IMAGE_OPERATIONS

    window = IMAGE_OPERATIONS["slices"].args["properties"]["window"]["description"]
    assert all(preset in window for preset in CT_PRESETS)
    assert set(IMAGE_OPERATIONS["cine"].args["properties"]) >= {"formats", "path"}
    assert "plane" not in IMAGE_OPERATIONS["cine"].args["properties"]


# ---------------------------------------------------------------------------
# The writers run on the shapes the schemas now leave to the code (temporary folders, offline)
# ---------------------------------------------------------------------------

def make_context(services, conversation_id="tech-formats"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


def test_create_geo_file_maps_format_aliases_and_reports_an_unknown_one(services):
    pytest.importorskip("PIL")
    context = make_context(services)
    arguments = {"data": {"name": "Walk", "tracks": [{"points": [[45, 9, 100], [45.01, 9, 120], [45.02, 9.01]]}]},
                 "formats": "GPX, .geojson, nonsense", "filename": "walk"}
    assert violations(CreateGeoFileTool(), arguments) == []
    result = asyncio.run(CreateGeoFileTool().run(arguments, context))
    assert result.ok, result.output
    names = [Path(f).name for f in result.files]
    assert names[:2] == ["walk.gpx", "walk.geojson"]
    assert "Not written: nonsense" in result.output
    assert all(Path(f).parent == context.workspace / "outputs" for f in result.files)


def test_create_dxf_accepts_unit_aliases_and_clamps_layer_colours(services):
    pytest.importorskip("PIL")
    context = make_context(services)
    arguments = {"entities": [{"type": "rectangle", "corner": [0, 0], "size": [20, 10], "layer": "CUT"}],
                 "layers": {"CUT": {"color": 999}}, "units": "millimetres", "version": "r2000", "tolerance": 0,
                 "filename": "plate"}
    check = check_arguments(arguments, CreateDxfTool().definition().input_schema, strict=True, tool=CreateDxfTool())
    assert check.violations == []
    result = asyncio.run(CreateDxfTool().run(check.arguments, context))
    assert result.ok, result.output
    target = next(Path(f) for f in result.files if Path(f).suffix == ".dxf")
    assert target.parent == context.workspace / "outputs" and target.name == "plate.dxf"
    lines = [line.strip() for line in target.read_text(encoding="ascii").splitlines()]
    pairs = list(zip(lines[0::2], lines[1::2]))                 # (group code, value)
    assert ("1", "AC1015") in pairs                             # R2000
    layer = pairs.index(("2", "CUT"))
    assert next(value for code, value in pairs[layer:] if code == "62") == "255"     # 999 clamped to 1-255
